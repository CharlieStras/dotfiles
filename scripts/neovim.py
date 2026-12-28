#!/usr/bin/python3
"""Install and switch matching Neovim, lazy.nvim and parser snapshots on macOS."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time

SCRIPT = Path(__file__).resolve()
CONFIG = SCRIPT.parents[1] / "config/.config/nvim"
LOCK = CONFIG / "lazy-lock.json"
LOCAL = Path.home() / ".local"
BIN = LOCAL / "bin"
DATA = Path(os.environ.get("XDG_DATA_HOME") or LOCAL / "share") / "nvim"
ROOT = LOCAL / "opt/neovim"
CURRENT = ROOT / "current"
PREVIOUS = ROOT / "previous"
EXE = Path("bin/nvim")
ASSET = f"nvim-macos-{platform.machine()}.tar.gz"
RELEASE = "https://github.com/neovim/neovim/releases"
COMMANDS = ("check", "update", "rollback")


def fetch(url, output=None, quiet=False):
    args = ["curl", "-q", "-fsSL", "--proto", "=https", "--connect-timeout", "8",
            "--max-time", "180" if output else "15", url]
    if output:
        subprocess.run(args + ["-o", str(output)], check=True)
    else:
        return subprocess.check_output(args, text=True, stderr=subprocess.PIPE if quiet else None)


def nightly_digest():
    if platform.system() != "Darwin" or platform.machine() not in ("arm64", "x86_64"):
        raise RuntimeError("Only macOS arm64 and x86_64 are supported")
    try:
        release = json.loads(fetch("https://api.github.com/repos/neovim/neovim/releases/tags/nightly", quiet=True))
        for asset in release["assets"]:
            if asset["name"] == ASSET and re.fullmatch(r"sha256:[a-f0-9]{64}", asset.get("digest") or ""):
                return asset["digest"][7:]
    except (subprocess.CalledProcessError, ValueError, KeyError):
        pass
    # The public API rate limit can be exhausted on a shared network.
    html = fetch(f"{RELEASE}/expanded_assets/nightly")
    match = re.search(r'clipboard-button-sha256:([a-f0-9]{64})" aria-label="Copy to clipboard digest for '
                      + re.escape(ASSET) + '"', html)
    if not match:
        raise RuntimeError(f"No official SHA-256 found for {ASSET}")
    return match[1]


def digest(folder):
    file = folder / "sha256"
    return file.read_text().strip() if file.exists() else None


def link(target, dest):
    # Replace the link itself, even if it currently points to a directory.
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        path = Path(tmp) / "link"
        path.symlink_to(target)
        path.replace(dest)


def write_lock(content):
    with tempfile.TemporaryDirectory(dir=CONFIG) as tmp:
        path = Path(tmp) / LOCK.name
        path.write_bytes(content)
        path.replace(LOCK)


def copy_tree(src, dst):
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.exists():
        # Copy-on-write on APFS, including the plugin Git directories.
        subprocess.run(["cp", "-cR", src, dst], check=True)
    else:
        dst.mkdir()


def copy_plugins(stage):
    data = stage / "data/nvim"
    for name in ("lazy", "site"):
        copy_tree((DATA / name).resolve(), data / name)
    # Tree-sitter creates absolute links. Keep queries paired with the plugin
    # even after an older release is pruned.
    for query in (data / "site/queries").glob("*"):
        if query.is_symlink():
            _, marker, suffix = os.readlink(query).partition("/lazy/nvim-treesitter/runtime/queries/")
            if marker and suffix == query.name:
                link(data / "lazy/nvim-treesitter/runtime/queries" / suffix, query)


def prepare_app(stage, sha, work):
    if sha == digest(CURRENT):
        for name in ("bin", "lib", "share"):
            copy_tree(CURRENT / name, stage / name)
    else:
        archive = work / ASSET
        print(f"Downloading {ASSET}...", flush=True)
        fetch(f"{RELEASE}/download/nightly/{ASSET}", archive)
        if hashlib.sha256(archive.read_bytes()).hexdigest() != sha:
            raise RuntimeError("Nightly checksum mismatch. Retry after the release finishes publishing.")
        subprocess.run(["tar", "-xzf", archive, "-C", stage, "--strip-components=1"], check=True)
    (stage / "sha256").write_text(sha)
    subprocess.run([stage / EXE, "--clean", "--headless", "+qa"], check=True, timeout=30)


def editor_env():
    """Return the environment of an interactive Neovim. Also used by test-neovim.py."""
    env = dict(os.environ)
    # Apple's /usr/bin/python3 launcher exports this default SDKROOT even
    # when the calling shell left it unset. Match an interactive Neovim.
    if env.get("SDKROOT") == "/Library/Developer/CommandLineTools/SDKs/MacOSX.sdk":
        env.pop("SDKROOT")
    for key in ("VIM", "VIMRUNTIME", "NVIM_APPNAME", "VIMINIT", "EXINIT"):
        env.pop(key, None)
    return env


def head(repo):
    return subprocess.check_output(["git", "-C", repo, "rev-parse", "HEAD"], text=True).strip()


def blink_library(plugin, commit):
    """Return where blink.cmp keeps the native matcher built for this commit."""
    return plugin / "lib" / f"libblink_cmp_fuzzy.dylib.{commit[:7]}"


def plugins(app, action, work, update_parsers=False):
    # Isolate the lockfile, plugins, parsers and caches until the candidate boots.
    env = dict(editor_env(), XDG_CONFIG_HOME=str(work / "config"), XDG_CACHE_HOME=str(work / "cache"),
               XDG_STATE_HOME=str(work / "state"), NVIM_MAINTENANCE=action,
               NVIM_MAINTENANCE_SCRIPT=str(SCRIPT.with_name("neovim-plugins.lua")),
               GIT_TERMINAL_PROMPT="0")
    if action != "check":
        env["XDG_DATA_HOME"] = str(app / "data")
    if update_parsers:
        env["NVIM_UPDATE_PARSERS"] = "1"
    blink = DATA / "lazy/blink.cmp"
    if action == "verify" and (blink / ".git").is_dir() and blink_library(blink, head(blink)).exists():
        env["NVIM_REQUIRE_BLINK"] = "1"
    subprocess.run([app / EXE, "--headless", "-i", "NONE", "-c",
                    "lua dofile(vim.env.NVIM_MAINTENANCE_SCRIPT)"], cwd=work, env=env,
                   check=True, timeout=900, stdin=subprocess.DEVNULL)


def activate(target):
    version = subprocess.check_output([target / EXE, "--version"], text=True, timeout=15).splitlines()[0]
    old = CURRENT.resolve(strict=True)
    before = LOCK.read_bytes()
    (old / LOCK.name).write_bytes(before)
    try:
        new_lock = (target / LOCK.name).read_bytes()
        if not json.loads(new_lock):
            raise RuntimeError("Cannot activate an empty plugin lock")
        if new_lock != before:
            write_lock(new_lock)
        link(target, CURRENT)
        link(old, PREVIOUS)
    except BaseException:
        link(old, CURRENT)
        if LOCK.read_bytes() != before:
            write_lock(before)
        raise
    print(version)


def install_links():
    BIN.mkdir(parents=True, exist_ok=True)
    for action in COMMANDS:
        dest = BIN / ("nvim-" + action)
        if dest.exists() and dest.resolve() != SCRIPT:
            raise RuntimeError(f"Refusing to replace unrelated command {dest}")
        link(SCRIPT, dest)


def check_layout():
    # Never exchange or prune snapshots if a user moved their data elsewhere.
    for path, target in [(BIN / "nvim", CURRENT / EXE),
                         (DATA / "lazy", CURRENT / "data/nvim/lazy"),
                         (DATA / "site", CURRENT / "data/nvim/site")]:
        if not path.is_symlink() or Path(os.readlink(path)) != target:
            raise RuntimeError(f"Expected {path} to point to {target}. Check the local installation.")


def migrate(stage):
    # Preserve the source install, including its own runtime. Leave the source
    # checkout, unrelated data and the original shared runtime alone.
    legacy = ROOT / "legacy"
    old_binary = BIN / "nvim"
    if old_binary.exists():
        (legacy / "bin").mkdir(parents=True, exist_ok=True)
        shutil.copy2(old_binary, legacy / EXE)
        for name in ("share/nvim/runtime", "lib/nvim"):
            if not (legacy / name).exists():
                copy_tree(LOCAL / name, legacy / name)
        (legacy / LOCK.name).write_bytes(LOCK.read_bytes())
        subprocess.run([legacy / EXE, "--clean", "--headless", "+qa"], check=True, timeout=30)
    DATA.mkdir(parents=True, exist_ok=True)
    moved = []
    try:
        link(stage, CURRENT)
        for name in ("lazy", "site"):
            src = DATA / name
            backup = legacy / "data/nvim" / name
            if src.exists():
                backup.parent.mkdir(parents=True, exist_ok=True)
                src.rename(backup)
            elif old_binary.exists():
                backup.mkdir(parents=True, exist_ok=True)
            moved.append((src, backup))
            link(CURRENT / "data/nvim" / name, src)
        if old_binary.exists():
            link(legacy, PREVIOUS)
        link(CURRENT / EXE, old_binary)
    except BaseException:
        for src, backup in reversed(moved):
            if src.is_symlink():
                src.unlink()
            if backup.exists():
                backup.rename(src)
        CURRENT.unlink(missing_ok=True)
        PREVIOUS.unlink(missing_ok=True)
        raise


def install(update):
    install_links()
    first = not CURRENT.exists()
    if not first and not (BIN / "nvim").exists():
        link(CURRENT / EXE, BIN / "nvim")
    if not first:
        check_layout()
    if not first and not update:
        print("Neovim already managed. Run nvim-update to upgrade.")
        return
    if first and (CURRENT.is_symlink() or PREVIOUS.is_symlink() or
                  any((DATA / name).is_symlink() for name in ("lazy", "site"))):
        raise RuntimeError("Check existing Neovim symlinks before migration")
    sha = nightly_digest()
    before = LOCK.read_bytes()
    stage = Path(tempfile.mkdtemp(prefix="release-", dir=ROOT))
    retired = PREVIOUS.resolve() if PREVIOUS.exists() else None
    try:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            work = Path(tmp)
            prepare_app(stage, sha, work)
            copy_plugins(stage)
            config = work / "config/nvim"
            copy_tree(CONFIG, config)
            if update:
                print("Updating plugins in a separate snapshot...", flush=True)
                plugins(stage, "update", work)
            if update or (stage / "data/nvim/lazy/lazy.nvim").exists():
                print("Checking Neovim startup and plugin builds...", flush=True)
                plugins(stage, "verify", work, update_parsers=update)
            lock = (config / LOCK.name).read_bytes()
            if not json.loads(lock):
                raise RuntimeError("Candidate plugin lock is empty")
            if before != LOCK.read_bytes():
                raise RuntimeError("Lockfile changed during update. Retry after closing Neovim.")
            if sha == digest(CURRENT) and json.loads(lock) == json.loads(before):
                print("Neovim and plugins are up to date.")
                return
            (stage / LOCK.name).write_bytes(lock)
        if first:
            migrate(stage)
            print(subprocess.check_output([stage / EXE, "--version"], text=True).splitlines()[0])
        else:
            activate(stage)
        if retired and retired.parent == ROOT and retired.name.startswith("release-") and retired != PREVIOUS.resolve():
            shutil.rmtree(retired)
    finally:
        if CURRENT.resolve() != stage:
            shutil.rmtree(stage)


def check(daily):
    stamp = ROOT / "last-check"
    if daily and stamp.exists() and time.time() - stamp.stat().st_mtime < 86400:
        return
    if daily:
        stamp.touch()
    changed = nightly_digest() != digest(CURRENT)
    if not daily:
        stamp.touch()
    if changed:
        print("New Neovim nightly available. Run nvim-update.", flush=True)
    elif not daily:
        print("Neovim nightly is current.", flush=True)
    if not daily:
        if not (DATA / "lazy/lazy.nvim").is_dir():
            print("Start Neovim to install locked plugins first.")
            return
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            work = Path(tmp)
            copy_tree(CONFIG, work / "config/nvim")
            plugins(CURRENT, "check", work)


def main():
    command = Path(sys.argv[0]).name
    action = command[5:] if command.startswith("nvim-") else (sys.argv[1:] or [""])[0]
    ROOT.mkdir(parents=True, exist_ok=True)
    with (ROOT / ".lock").open("a") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if action == "install":
            install(False)
        elif action == "check":
            check("--daily" in sys.argv[1:])
        elif action == "update":
            install(True)
        elif action == "rollback":
            if not (PREVIOUS / EXE).is_file():
                raise RuntimeError("No previous Neovim installation available")
            check_layout()
            activate(PREVIOUS.resolve())
        else:
            raise RuntimeError("Usage: neovim.py install|check|update|rollback")


if __name__ == "__main__":
    try:
        main()
    except BlockingIOError:
        sys.exit("Another Neovim maintenance command is running.")
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"Neovim: {exc}")
