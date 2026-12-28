"""Offline macOS tests. Run with /usr/bin/python3 -B tests/test_neovim.py."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch


class Snapshots(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        source = Path(__file__).resolve().parents[1] / "scripts/neovim.py"
        spec = importlib.util.spec_from_file_location("neovim", source)
        self.m = m = importlib.util.module_from_spec(spec)
        with patch.dict(os.environ, HOME=str(home), XDG_DATA_HOME=""):
            spec.loader.exec_module(m)
        m.CONFIG = home / "config"
        m.CONFIG.mkdir()
        m.LOCK = m.CONFIG / "lazy-lock.json"
        m.LOCK.write_text('{"test": "old"}')
        m.ROOT.mkdir(parents=True)
        self.release_digest = m.nightly_digest
        m.nightly_digest = lambda: "one"

    @staticmethod
    def fake_app(stage, sha, work):
        (stage / "bin").mkdir()
        binary = stage / "bin/nvim"
        binary.write_text(f"#!/bin/sh\necho {sha}\n")
        binary.chmod(0o755)
        (stage / "sha256").write_text(sha)

    def test_checksum_mismatch(self):
        m = self.m
        m.fetch = lambda url, dest: dest.write_bytes(b"incomplete")
        with self.assertRaisesRegex(RuntimeError, "checksum"):
            m.install(False)
        self.assertFalse(m.CURRENT.exists())
        self.assertFalse((m.BIN / "nvim").exists())

    def test_release_digest_and_rate_limit(self):
        m = self.m
        sha = "a" * 64
        release = {"assets": [{"name": m.ASSET, "digest": "sha256:" + sha}]}
        with patch.object(m, "fetch", return_value=json.dumps(release)):
            self.assertEqual(self.release_digest(), sha)
        html = f'clipboard-button-sha256:{sha}" aria-label="Copy to clipboard digest for {m.ASSET}"'
        with patch.object(m, "fetch", side_effect=[subprocess.CalledProcessError(22, "curl"), html]):
            self.assertEqual(self.release_digest(), sha)

    def test_failed_migration_restores_original_directories(self):
        m = self.m
        self.fake_app(m.LOCAL, "source", None)
        m.prepare_app = self.fake_app
        for name in ("site", "lazy"):
            (m.DATA / name).mkdir(parents=True)
            (m.DATA / name / "original").touch()
        real_link = m.link

        def fail_at_site(target, dest):
            if dest == m.DATA / "site":
                raise OSError("no space")
            real_link(target, dest)

        with patch.object(m, "link", side_effect=fail_at_site):
            with self.assertRaisesRegex(OSError, "no space"):
                m.install(False)
        self.assertFalse(m.CURRENT.exists())
        self.assertFalse((m.BIN / "nvim").is_symlink())
        for name in ("site", "lazy"):
            self.assertTrue((m.DATA / name / "original").exists())

    def test_update_and_rollback(self):
        m = self.m
        m.prepare_app = self.fake_app
        m.install(False)
        first = m.CURRENT.resolve()
        m.install(False)
        self.assertEqual(first, m.CURRENT.resolve())
        self.assertFalse(m.PREVIOUS.exists())

        def update(app, action, work, update_parsers=False):
            if action == "update":
                (work / "config/nvim/lazy-lock.json").write_text('{"test":"new"}')
                (app / "data/nvim/lazy/example").write_text("updated")

        m.plugins = update
        m.install(True)
        second = m.CURRENT.resolve()
        self.assertNotEqual(first, second)
        self.assertEqual(m.PREVIOUS.resolve(), first)
        self.assertEqual(json.loads(m.LOCK.read_text())["test"], "new")
        self.assertTrue((m.DATA / "lazy/example").exists())
        m.install(True)
        self.assertEqual(m.PREVIOUS.resolve(), first)
        m.activate(m.PREVIOUS.resolve())
        self.assertFalse((m.DATA / "lazy/example").exists())
        self.assertEqual(json.loads(m.LOCK.read_text())["test"], "old")
        self.assertEqual(m.PREVIOUS.resolve(), second)
        m.nightly_digest = lambda: "two"
        with patch.object(m, "plugins", side_effect=RuntimeError("failed build")):
            with self.assertRaisesRegex(RuntimeError, "failed build"):
                m.install(True)
        self.assertEqual(m.CURRENT.resolve(), first)
        self.assertEqual(m.PREVIOUS.resolve(), second)
        self.assertEqual(json.loads(m.LOCK.read_text())["test"], "old")

    def test_migration_and_daily_limit(self):
        m = self.m
        self.fake_app(m.LOCAL, "source", None)
        (m.DATA / "lazy").mkdir(parents=True)
        (m.DATA / "lazy/original").touch()
        m.prepare_app = self.fake_app
        m.install(False)
        self.assertTrue((m.PREVIOUS / "data/nvim/lazy/original").exists())
        self.assertEqual(subprocess.check_output([m.BIN / "nvim"], text=True).strip(), "one")
        with patch.object(m, "nightly_digest", return_value="one") as fetch:
            m.check(True)
            m.check(True)
            fetch.assert_called_once()
        m.activate(m.PREVIOUS.resolve())
        self.assertEqual(subprocess.check_output([m.BIN / "nvim"], text=True).strip(), "source")


# Acts like lazy.nvim's installation at startup: failed plugins leave the lockfile,
# and the next round installs plugins without an entry at their latest commit.
FAKE_LAZY = """
local M, plugins = {}, {}
local lock = { lock = {}, _loaded = false }
package.loaded["lazy.manage.lock"] = lock
local file = vim.fn.stdpath("config") .. "/lazy-lock.json"
function M.plugins()
  return plugins
end
function M.setup()
  for _, name in ipairs({ "good", "flaky", "new" }) do
    table.insert(plugins, { name = name, _ = { installed = false } })
  end
  for round = 1, tonumber(vim.env.ROUNDS) do
    vim.api.nvim_exec_autocmds("User", { pattern = "LazyInstallPre" })
    if not lock._loaded then
      lock.lock, lock._loaded = vim.json.decode(table.concat(vim.fn.readfile(file))), true
    end
    for _, plugin in ipairs(plugins) do
      if not plugin._.installed and (plugin.name ~= "flaky" or round > tonumber(vim.env.FAILURES)) then
        plugin._.installed, plugin._.cloned = true, true
        local commit = lock.lock[plugin.name] and lock.lock[plugin.name].commit or "latest"
        lock.lock[plugin.name] = { commit = plugin.name == vim.env.BAD_CHECKOUT and "latest" or commit }
      elseif not plugin._.installed then
        lock.lock[plugin.name] = nil
      end
    end
    vim.fn.writefile({ vim.json.encode(lock.lock) }, file)
  end
  vim.api.nvim_exec_autocmds("User", { pattern = "LazyDone" })
end
return M
"""
NVIM = shutil.which("nvim") or str(Path.home() / ".local/bin/nvim")


@unittest.skipUnless(os.access(NVIM, os.X_OK), "needs Neovim")
class FirstInstall(unittest.TestCase):
    def install(self, rounds, failures, bad_checkout=""):
        """Return the lockfile after a start with config/lazy.lua and the fake lazy.nvim."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            config, plugin = tmp / "config/nvim", tmp / "data/nvim/lazy/lazy.nvim/lua/lazy"
            config.mkdir(parents=True)
            plugin.mkdir(parents=True)
            (plugin / "init.lua").write_text(FAKE_LAZY)
            (config / "lazy-lock.json").write_text('{"good": {"commit": "locked"}, "flaky": {"commit": "locked"}}')
            source = Path(__file__).resolve().parents[1] / "config/.config/nvim/lua/config/lazy.lua"
            env = dict(os.environ, HOME=str(tmp), ROUNDS=str(rounds), FAILURES=str(failures),
                       BAD_CHECKOUT=bad_checkout,
                       **{f"XDG_{name.upper()}_HOME": str(tmp / name) for name in ("config", "data", "state", "cache")})
            for key in ("VIMINIT", "NVIM_APPNAME", "NVIM_MAINTENANCE"):
                env.pop(key, None)
            result = subprocess.run([NVIM, "--headless", "-u", source, "+qa"], env=env, cwd=tmp, text=True, timeout=30,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            self.assertEqual((result.returncode, result.stdout), (0, ""))
            lock = json.loads((config / "lazy-lock.json").read_text())
            return {name: entry["commit"] for name, entry in lock.items()}

    def test_new_plugins_are_locked(self):
        self.assertEqual(self.install(1, 0), {"good": "locked", "flaky": "locked", "new": "latest"})

    def test_retry_after_a_failed_download_keeps_the_locked_commit(self):
        self.assertEqual(self.install(2, 1)["flaky"], "locked")

    def test_failed_download_stays_in_the_lockfile(self):
        self.assertEqual(self.install(1, 1), {"good": "locked", "flaky": "locked"})

    def test_failed_checkout_keeps_the_locked_commit(self):
        self.assertEqual(self.install(1, 0, "good"), {"good": "locked", "flaky": "locked"})


if __name__ == "__main__":
    unittest.main()
