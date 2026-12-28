"""Offline macOS tests for scripts/test-neovim.py. Run with /usr/bin/python3 -B tests/test_verify_neovim.py."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / "scripts/test-neovim.py"

# Stands in for Neovim. Runs the Python code in $FAKE_NVIM.
FAKE_NVIM = f"""#!{sys.executable} -B
import json, os, subprocess, sys, time
if "--version" in sys.argv:
    sys.exit(print("NVIM v0.14.0-dev-1"))
mode = os.environ["NVIM_TEST_MODE"]
def report(**facts):
    with open(os.environ["NVIM_TEST_REPORT"], "w") as file:
        json.dump(facts, file)
exec(os.environ["FAKE_NVIM"])
"""


def kinds(failures):
    return [kind for kind, _ in failures]


class VerifyNeovim(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        spec = importlib.util.spec_from_file_location("test_neovim_script", SOURCE)
        self.t = importlib.util.module_from_spec(spec)
        with patch.dict(os.environ, HOME=str(self.tmp / "home"), XDG_DATA_HOME=""):
            spec.loader.exec_module(self.t)
            self.manager = self.t.load_manager()
        self.manager.CONFIG = self.tmp / "config"
        self.manager.CONFIG.mkdir()
        self.manager.LOCK = self.manager.CONFIG / "lazy-lock.json"
        self.data = self.tmp / "data"
        self.lock = {}

    @staticmethod
    def commit(folder):
        for args in (["init", "-q"], ["add", "."],
                     ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false",
                      "-c", "core.hooksPath=/dev/null", "commit", "-qm", "test"]):
            subprocess.run(["git", "-C", folder, *args], check=True)

    def plugin(self, name, installed=True, **facts):
        """Create a plugin at its locked commit and return what Neovim reports about it."""
        folder = self.data / "lazy" / name
        if installed:
            folder.mkdir(parents=True)
            (folder / "init.lua").write_text(name)
            self.commit(folder)
        self.lock[name] = {"branch": "main", "commit": self.t.git(folder, "rev-parse", "HEAD").stdout.strip()
                           if installed else "a" * 40}
        return dict({"name": name, "dir": str(folder), "installed": installed, "loaded": True, "is_local": False,
                     "build": False, "tasks": []}, **facts)

    def session(self, code, **timeouts):
        """Return a session that runs `code` instead of Neovim."""
        nvim = self.tmp / "nvim"
        nvim.write_text(FAKE_NVIM)
        nvim.chmod(0o755)
        work, logs = self.tmp / "work", self.tmp / "logs"
        work.mkdir()
        logs.mkdir()
        self.t.TIMEOUTS.update(timeouts)
        env = dict(os.environ, HOME=str(self.tmp), FAKE_NVIM=code)
        return self.t.Session(self.manager, nvim, env, work, logs, self.data)

    # ── Plugins and lockfile ──

    def test_installed_plugins_do_not_need_to_be_loaded(self):
        facts = {"plugins": [self.plugin("one"), self.plugin("lazy", loaded=False)]}
        self.assertEqual(self.t.check_installed(facts, ""), ([], "2/2"))
        self.assertEqual(self.t.check_revisions(facts, self.lock), ([], "2/2"))

    def test_missing_plugin(self):
        facts = {"plugins": [self.plugin("one"), self.plugin("gone", installed=False)]}
        failures, count = self.t.check_installed(facts, "")
        self.assertEqual((kinds(failures), count), (["config"], "1/2"))
        log = "[one] clone | fine\nno newline[gone] clone | fatal: unable to access 'https://x/': Failed to connect to x"
        failures, _ = self.t.check_installed(facts, log)
        self.assertEqual(kinds(failures), ["network"])
        self.assertIn("unable to access", failures[0][1])
        # The report says that the plugin exists, but its directory does not
        facts["plugins"][1]["installed"] = True
        self.assertEqual(self.t.check_installed(facts, "")[1], "1/2")

    def test_failed_task(self):
        task = {"name": "build", "failed": True, "output": "cc: error"}
        failures, count = self.t.check_installed({"plugins": [self.plugin("one", tasks=[task])]}, "")
        self.assertEqual((kinds(failures), count), (["build"], "0/1"))

    def test_revision_mismatch_names_both_commits(self):
        facts = {"plugins": [self.plugin("one"), self.plugin("two")]}
        actual, self.lock["two"]["commit"] = self.lock["two"]["commit"], "b" * 40
        failures, count = self.t.check_revisions(facts, self.lock)
        self.assertEqual((kinds(failures), count), (["revision"], "1/2"))
        self.assertIn(f"two: expected {'b' * 40}, installed {actual}", failures[0][1])

    def test_unlocked_and_local_plugins(self):
        facts = {"plugins": [self.plugin("one"), self.plugin("mine", is_local=True)]}
        self.assertEqual(self.t.check_revisions(facts, {"one": self.lock["one"]}), ([], "1/1"))
        failures, _ = self.t.check_revisions(facts, {})
        self.assertIn("one: missing in lazy-lock.json", failures[0][1])

    def test_broken_repository(self):
        # A repository around it must not answer for the broken plugin
        (self.tmp / "file").touch()
        self.commit(self.tmp)
        facts = {"plugins": [self.plugin("one"), self.plugin("two")]}
        (self.data / "lazy/one/.git/HEAD").unlink()
        (self.data / "lazy/two/init.lua").unlink()
        failures, count = self.t.check_revisions(facts, self.lock)
        self.assertEqual(count, "0/2")
        self.assertIn("no valid Git repository", failures[0][1])
        self.assertIn("incomplete or changed checkout: init.lua", failures[1][1])

    def test_lockfile_change(self):
        before = b'{"a": {"commit": "1"}, "b": {"commit": "2"}}'
        self.assertEqual(self.t.check_lock(before, before), [])
        failures = self.t.check_lock(before, b'{"a": {"commit": "3"}}')
        self.assertIn("a: 1 -> 3\nb: 2 -> removed", failures[0][1])
        self.assertEqual(kinds(self.t.check_lock(before, before + b"\n")), ["revision"])
        self.assertEqual(kinds(self.t.check_lock(before, b"")), ["revision"])

    # ── Native modules and parsers ──

    def test_missing_native_module(self):
        facts = {"plugins": [self.plugin("blink.cmp"), self.plugin("telescope-fzf-native.nvim")]}
        libraries = self.t.native_libraries(self.manager, facts["plugins"])
        self.assertTrue(str(libraries["blink.cmp"]).endswith(".dylib." + self.lock["blink.cmp"]["commit"][:7]))
        # A library that another plugin version left behind does not count
        libraries["blink.cmp"].parent.mkdir()
        libraries["blink.cmp"].with_name("libblink_cmp_fuzzy.dylib.0000000").touch()
        failures = self.t.check_library(libraries["blink.cmp"])
        self.assertEqual(kinds(failures), ["build"])
        self.assertIn("libblink_cmp_fuzzy.dylib.0000000", failures[0][1])

    def test_native_module_for_another_cpu(self):
        library = self.tmp / "lib.so"
        library.write_text("not a library")
        self.assertIn("unknown format", self.t.check_library(library)[0][1])
        with patch.object(self.t, "architectures", return_value=["x86_64"]):
            self.assertIn("expected arm64, built for x86_64", self.t.check_library(library, "arm64")[0][1])
            self.assertEqual(self.t.check_library(library, "x86_64"), [])

    def test_parser_failures(self):
        failures = self.t.check_parsers_installed({"parsers": {
            "lua": {"state": "installed"},
            "java": {"state": "failed", "error": "Error during download: curl: (56) reset"},
            "scala": {"state": "failed", "error": 'Error during "tree-sitter build": cc failed'},
            "tsx": {"state": "pending"}}})
        self.assertEqual(kinds(failures), ["network", "parser", "timeout"])

    def test_failed_probe_and_empty_group(self):
        facts = {"checks": [{"group": "server", "name": "a", "ok": True, "detail": ""},
                            {"group": "server", "name": "b", "ok": False, "detail": "did not start"}]}
        failures, count = self.t.probes(facts, "server", "lsp")
        self.assertEqual((failures, count), ([("lsp", "b: did not start")], "1/2"))
        self.assertEqual(kinds(self.t.probes(facts, "parser", "parser")[0]), ["test"])

    # ── Startup errors ──

    def result(self, code=0, log="", timeout=False, hung=False, **facts):
        facts = dict({"complete": True, "step": "exit", "messages": ""}, **facts)
        return {"facts": facts, "code": code, "log": log, "timeout": timeout, "hung": hung, "seconds": 1}

    def test_startup_errors_with_exit_status_zero(self):
        check = self.t.check_startup
        self.assertEqual(check(self.result()), [])
        self.assertEqual(check(self.result(notifications=[{"level": 3, "message": "warning"}])), [])
        for facts in ({"notifications": [{"level": 4, "message": "Failed to run `config` for mini.nvim"}]},
                      {"messages": "fine\nError in /config/init.lua:\nE5113: Lua chunk: boom"}):
            self.assertEqual(kinds(check(self.result(**facts))), ["config"], facts)
        message = '[nvim-treesitter/install/lua] error: Error during "tree-sitter build": cc failed'
        self.assertEqual(kinds(check(self.result(messages=message))), ["parser"])
        self.assertEqual(kinds(check(self.result(code=1))), ["config"])
        self.assertEqual(kinds(check(self.result(script_error="nil value"))), ["test"])
        self.assertEqual(kinds(check(self.result(maintenance=True))), ["test"])

    def test_slow_test_terminal_does_not_hide_other_errors(self):
        slow = "E1568: Terminal did not respond\n"
        self.assertEqual(self.t.check_startup(self.result(messages=slow)), [])
        failures = self.t.check_startup(self.result(messages=slow + "E5108: Lua: boom"))
        self.assertEqual(failures, [("config", "E5108: Lua: boom")])

    def test_error_that_a_plugin_suppressed(self):
        result = self.result(errmsg="E31: No such mapping")
        self.assertEqual(self.t.check_startup(result), [])
        self.assertEqual(self.t.hidden_error(result["facts"]), "E31: No such mapping")

    def test_crash_without_report(self):
        result = self.session("print('E999: broken'); sys.exit(3)").run("start")
        failures = self.t.check_startup(result)
        self.assertEqual(kinds(failures), ["config"])
        self.assertIn("exit status 3", failures[0][1])
        self.assertIn("E999: broken", failures[0][1])

    def test_timeout_names_the_step_and_stops_children(self):
        pid_file = self.tmp / "pid"
        session = self.session(f"""
child = subprocess.Popen(["sleep", "60"])
open({str(pid_file)!r}, "w").write(str(child.pid))
report(step="parser installation", complete=False)
time.sleep(60)
""", install=2)
        failures = self.t.check_startup(session.run("install"))
        self.assertEqual(kinds(failures), ["timeout"])
        self.assertIn("parser installation", failures[0][1])
        for _ in range(50):
            state = subprocess.run(["ps", "-o", "stat=", "-p", pid_file.read_text()], text=True,
                                   stdout=subprocess.PIPE).stdout.strip()
            if not state or state.startswith("Z"):
                break
            time.sleep(0.1)
        self.assertTrue(not state or state.startswith("Z"), state)

    def test_failed_lazy_clone_does_not_wait_for_the_timeout(self):
        session = self.session("print('fatal: unable to access\\nPress any key to exit...', flush=True); time.sleep(60)")
        started = time.monotonic()
        failures = self.t.check_startup(session.run("install"))
        self.assertLess(time.monotonic() - started, 20)
        self.assertEqual(kinds(failures), ["network"])

    def test_terminal_answers_prompts(self):
        session = self.session("""
import termios, tty
tty.setraw(0)
print("Press ENTER or type command to continue", flush=True)
report(step="exit", complete=sys.stdin.read(1) == "\\r")
""", ui=20)
        self.assertEqual(self.t.check_startup(session.run("ui")), [])

    def test_terminal_answers_a_prompt_split_between_reads(self):
        session = self.session("""
import tty
tty.setraw(0)
print("Press EN", end="", flush=True)
time.sleep(0.5)
print("TER", flush=True)
report(step="exit", complete=sys.stdin.read(1) == "\\r")
""", ui=10)
        self.assertEqual(self.t.check_startup(session.run("ui")), [])

    # ── Later starts ──

    def test_later_start_that_installs_again(self):
        plugin = self.plugin("one", tasks=[{"name": "clone", "failed": False}])
        facts = {"plugins": [plugin], "messages": "[nvim-treesitter/install/lua]: Compiling parser"}
        self.assertEqual(kinds(self.t.check_no_work(facts)), ["state", "state"])
        plugin["tasks"], facts["messages"] = [{"name": "fetch", "failed": False}], ""
        self.assertEqual(self.t.check_no_work(facts, self.t.UPDATE_CHECK), [])
        plugin["tasks"].append({"name": "checkout", "failed": False})
        self.assertEqual(kinds(self.t.check_no_work(facts, self.t.UPDATE_CHECK)), ["state"])

    def test_rebuilt_files_change_the_fingerprint(self):
        self.manager.LOCK.write_text("{}")
        plugins = [self.plugin("telescope-fzf-native.nvim")]
        library = Path(plugins[0]["dir"]) / "build/libfzf.so"
        parser = self.data / "site/parser/lua.so"
        for file in (library, parser):
            file.parent.mkdir(parents=True)
            file.write_text("same")
        before = json.loads(json.dumps(self.t.fingerprint(self.manager, self.data, plugins)))
        self.assertEqual(self.t.compare(before, self.t.fingerprint(self.manager, self.data, plugins)), [])
        for file in (library, parser):
            new = file.with_suffix(".new")
            new.write_text("same")
            new.replace(file)
        text = self.t.compare(before, self.t.fingerprint(self.manager, self.data, plugins))[0][1]
        self.assertIn(str(library), text)
        self.assertIn(str(parser), text)

    # ── Report and safety ──

    def test_exit_status(self):
        report = self.t.Report()
        self.assertEqual(report.exit_code(), 2)  # no check ran
        report.add("a")
        self.assertEqual(report.exit_code(), 0)
        report.add("b", status="SKIP")
        self.assertEqual(report.exit_code(), 1)
        report.add("b", [("lsp", "did not start")])
        self.assertEqual(report.exit_code(), 1)
        self.assertIn("Hint: [lsp]", report.text())
        report.add("c", [("test", "bug")])
        self.assertEqual(report.exit_code(), 2)
        self.assertIn("ERROR c", report.text())

    def test_removal_waits_for_a_process_that_still_writes(self):
        folder = self.tmp / "busy"
        folder.mkdir()
        writer = subprocess.Popen([sys.executable, "-c", """
import os, sys, time
end = time.time() + 1
while time.time() < end:
    os.makedirs(sys.argv[1] + "/cache", exist_ok=True)
""", str(folder)], stderr=subprocess.DEVNULL)
        self.addCleanup(writer.wait)
        self.assertTrue(self.t.remove_tree(folder))
        writer.wait()

    def test_in_place_needs_a_virtual_machine(self):
        mac = subprocess.CompletedProcess([], 0, stdout="Mac16,1\n")
        with patch.object(self.t.subprocess, "run", return_value=mac):
            with self.assertRaisesRegex(self.t.TestError, "only runs in a macOS VM"):
                self.t.in_place_session(self.manager, self.tmp)

    def test_isolated_session_keeps_away_from_the_real_home(self):
        self.manager.LOCK.write_text("{}")
        real_lock = self.manager.LOCK
        self.manager.CURRENT = self.tmp / "current"
        (self.manager.CURRENT / "bin").mkdir(parents=True)
        (self.manager.CURRENT / "bin/nvim").touch()
        root = self.tmp / "root"
        root.mkdir()
        environ = {"PATH": "/usr/bin", "CARGO_HOME": "/real/cargo", "NVIM_MAINTENANCE": "verify",
                   "XDG_STATE_HOME": "/real/state"}
        with patch.dict(os.environ, environ, clear=True), \
                patch.object(self.t.Path, "home", return_value=Path("/real")):
            session = self.t.isolated_session(self.manager, root, self.tmp)
        for key in ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR"):
            self.assertTrue(session.env[key].startswith(str(root)), key)
        self.assertNotIn("CARGO_HOME", session.env)
        self.assertNotIn("NVIM_MAINTENANCE", session.env)
        self.assertNotEqual(self.manager.LOCK, real_lock)
        self.assertEqual(session.env["NVM_DIR"], "/real/.nvm")

    # ── The complete run, with a fake Neovim ──

    def run_full(self, change=""):
        plugins = [self.plugin("lazy.nvim"), self.plugin("one", loaded=False)]
        for plugin in plugins:  # the fake first start puts them in place
            Path(plugin["dir"]).rename(self.tmp / plugin["name"])
        self.manager.LOCK.write_text(json.dumps(self.lock))
        checks = [{"group": group, "name": group, "ok": True, "detail": ""}
                  for group in ("native", "parser", "server", "formatter", "save", "binary")]
        session = self.session(f"""
plugins, checks = json.loads({json.dumps(json.dumps(plugins))}), json.loads({json.dumps(json.dumps(checks))})
lock, tmp = {str(self.manager.LOCK)!r}, {str(self.tmp)!r}
if mode == "install":
    for plugin in plugins:
        os.makedirs(os.path.dirname(plugin["dir"]), exist_ok=True)
        os.rename(os.path.join(tmp, plugin["name"]), plugin["dir"])
facts = dict(step="exit", complete=True, plugins=plugins, checks=checks,
             parsers={{"lua": {{"state": "installed"}}}}, checker={{"finished": True}}, messages="",
             ready_at=[int(time.time()), 0])
{change}
report(**facts)
""")
        (self.data / "lazy").mkdir(parents=True, exist_ok=True)
        report = self.t.Report()
        with patch.object(self.t, "install_eslint", return_value=[]), contextlib.redirect_stdout(io.StringIO()):
            self.t.full(session, report, False)
        return session, report

    def test_complete_run(self):
        session, report = self.run_full()
        self.assertEqual(report.exit_code(), 0, report.text())
        self.assertIn("Installed, not loaded until needed: one", report.text())
        for stage in ("repeat", "final"):
            with patch.object(self.t, "in_place_failures", return_value=[]):
                self.t.recheck(session, report, stage)
        self.assertRegex(report.text(), r"PASS +Bootstrap idempotency +2/2 +repeat final")
        # A bootstrap that removed a plugin
        (self.data / "lazy/one/.git/HEAD").unlink()
        with patch.object(self.t, "in_place_failures", return_value=[]):
            self.t.recheck(session, report, "broken")
        self.assertEqual(report.exit_code(), 1)
        self.assertIn("2/3", report.text())

    def test_complete_run_reports_a_failed_clone(self):
        _, report = self.run_full("""
if mode == "install":
    print("[one] clone | fatal: unable to access 'https://x/': Failed to connect")
    os.rename(plugins[1]["dir"], tmp + "/gone")
    plugins[1]["installed"] = False
    data = json.load(open(lock)); del data["one"]; json.dump(data, open(lock, "w"))
""")
        rows = {row["name"]: row for row in report.rows}
        self.assertEqual(report.exit_code(), 1)
        self.assertEqual(rows["Plugin installation"]["failures"][0][0], "network")
        self.assertIn("one:", rows["Lockfile unchanged"]["failures"][0][1])
        self.assertEqual(rows["Remaining checks"]["status"], "SKIP")

    def test_complete_run_reports_an_update_on_the_second_start(self):
        _, report = self.run_full('if mode == "start": open(lock, "a").write(" ")')
        rows = {row["name"]: row["status"] for row in report.rows}
        self.assertEqual((rows["Lockfile unchanged"], rows["Second startup"]), ("PASS", "FAIL"))

    def test_complete_run_with_a_crash_during_the_feature_checks(self):
        _, report = self.run_full('if mode == "features": facts.update(complete=False, checks=[], step="server: x")')
        rows = {row["name"]: row["status"] for row in report.rows}
        self.assertEqual(report.exit_code(), 1, report.text())
        self.assertEqual((rows["Feature checks"], rows["Language servers"], rows["jdtls binary"]),
                         ("FAIL", "SKIP", "SKIP"))

    def test_needs_an_environment_without_plugins(self):
        self.plugin("old")
        with self.assertRaisesRegex(self.t.TestError, "already has plugins"):
            self.t.full(self.session(""), self.t.Report(), False)


if __name__ == "__main__":
    unittest.main()
