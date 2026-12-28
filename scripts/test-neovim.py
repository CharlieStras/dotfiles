#!/usr/bin/python3
"""Verify the first start of Neovim, its plugins and its development tools.

  test-neovim.py              First install in temporary directories. Safe on any Mac.
  test-neovim.py --in-place   The same with the real home directory. Only in a macOS VM,
                              after bootstrap.sh and before the first start of Neovim.
  test-neovim.py --recheck STAGE
                              After --in-place: confirm that a later bootstrap.sh run left
                              Neovim alone. Downloads and builds nothing.

--logs DIR sets the log directory. Exit status: 0 passed, 1 a check failed,
2 the test itself failed. tests/verify-neovim.lua runs inside Neovim.
"""
import argparse
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import pty
import re
import select
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import time
import traceback

SCRIPTS = Path(__file__).resolve().parent
REPO = SCRIPTS.parent
VERIFY = REPO / "tests/verify-neovim.lua"
DEFAULT_LOGS = Path.home() / ".cache/dotfiles-neovim-test"

# Seconds for each Neovim process. Waits inside Neovim are shorter, so that they
# can report what they waited for.
TIMEOUTS = {"install": 1800, "start": 120, "features": 900, "ui": 420}
PARSER_TIMEOUT = 900
# Only for the temporary project that the ESLint language server checks
ESLINT = "eslint@9.39.5"

# Kinds of failure, in the order of the report's advice
KINDS = {
    "network": "Network download failed. Retry, or set DOTFILES_TEST_PROXY for the VM test.",
    "revision": "A plugin does not match lazy-lock.json.",
    "build": "A native module did not compile or load. See the build output in the log.",
    "parser": "A Tree-sitter parser did not compile, install or load.",
    "lsp": "A language server did not start or answer. See lsp.log.",
    "formatter": "A formatter is missing or returned other text.",
    "config": "The Neovim configuration raised an error.",
    "timeout": "Neovim did not finish in time. The step above was still running.",
    "state": "A later start or bootstrap run changed the installed environment.",
    "test": "The test itself failed. This says nothing about Neovim.",
}

NETWORK = re.compile(
    r"could not resolve|failed to connect|connection (?:refused|reset|timed out)|unable to access|"
    r"requested URL returned error|RPC failed|early EOF|unexpected disconnect|SSL_|SSL connect|"
    r"curl: \(\d+\)|Error during download|failed to download|spurious network error|"
    r"ETIMEDOUT|ECONNRESET|ECONNREFUSED|ENOTFOUND|EAI_AGAIN|Operation timed out", re.I)
ANSI = re.compile(r"\x1b(?:\[[0-9;?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_=>])")
# Uncaught errors in :messages. nvim-treesitter reports its own as "error: ...".
# E1568 warns that the terminal took over 100 ms to answer. Here that terminal is
# run_terminal(), so it says nothing about Neovim.
SLOW_TERMINAL = "E1568:"
MESSAGE_ERROR = re.compile(
    rf"^(?:(?!{SLOW_TERMINAL})E\d+:|Error (?:in|detected|executing)|stack traceback:|\[nvim-treesitter[^\]]*\] error: )", re.M)


def load_manager():
    spec = importlib.util.spec_from_file_location("neovim", SCRIPTS / "neovim.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestError(Exception):
    """The test cannot run or has a bug. Not a failure of the environment."""


NOT_REACHED = "not reached"  # count of a group of checks after Neovim ended early


class Report:
    def __init__(self, rows=()):
        self.rows = list(rows)
        self.notes = []
        self.times = {}

    def add(self, name, failures=(), count=None, status=None):
        """Add one row. Each failure is a (kind, text) pair."""
        failures = [list(item) for item in failures]
        status = status or ("FAIL" if failures else "SKIP" if count == NOT_REACHED else "PASS")
        if any(kind == "test" for kind, _ in failures):
            status = "ERROR"
        self.rows = [row for row in self.rows if row["name"] != name]
        self.rows.append({"name": name, "status": status, "count": count, "failures": failures})
        return not failures

    def exit_code(self):
        states = {row["status"] for row in self.rows}
        if "ERROR" in states or not states:
            return 2
        return 0 if states == {"PASS"} else 1

    def text(self):
        lines = ["", "Neovim Environment Verification", ""]
        for row in self.rows:
            lines.append(f"{row['status']:<6}{row['name']:<32}{row['count'] or ''}".rstrip())
            for kind, text in row["failures"]:
                first, *rest = str(text).strip().splitlines() or [""]
                lines.append(f"        [{kind}] {first}")
                limit = 14 if kind in ("build", "network", "timeout", "test") else 5
                lines += [f"          {line}" for line in rest[:limit]]
                if len(rest) > limit:
                    lines.append(f"          ... {len(rest) - limit} more lines in the logs")
        lines += [""] + [f"{name + ':':<16}{seconds:.2f} seconds" for name, seconds in self.times.items()]
        lines += [f"Note: {note}" for note in self.notes]
        kinds = {kind for row in self.rows for kind, _ in row["failures"]}
        lines += [f"Hint: [{kind}] {hint}" for kind, hint in KINDS.items() if kind in kinds]
        return "\n".join(lines)


# ── Judge what Neovim reported ───────────────────────────────────────────────

def kind_of(text, default):
    return "network" if NETWORK.search(text or "") else default


def plugin_log(name, log):
    """Return the last output lines of one plugin's lazy.nvim tasks."""
    # Other output can end without a newline, so a line may start in the middle
    lines = re.findall(rf"\[{re.escape(name)}\] +\w+ +\|.*", log)
    errors = [line for line in lines if re.search(r"fatal|error|\*\*\*", line, re.I)]
    return "\n".join((errors or lines)[-5:])


def check_installed(facts, log):
    """Every configured plugin is present, loaded or not. Returns failures and a count."""
    failures, plugins = [], facts["plugins"]
    for plugin in sorted(plugins, key=lambda item: item["name"]):
        name, output = plugin["name"], plugin_log(plugin["name"], log)
        if not plugin["installed"] or not Path(plugin["dir"]).is_dir():
            failures.append((kind_of(output, "config"), f"{name}: not installed\n{output}"))
            continue
        for task in plugin["tasks"]:
            if task["failed"]:
                text = task.get("output") or output
                failures.append((kind_of(text, "build"), f"{name}: task {task['name']} failed\n{text}"))
    bad = {text.split(":")[0] for _, text in failures}
    return failures, f"{len(plugins) - len(bad)}/{len(plugins)}"


def git(repo, *args):
    # Without this, Git searches the parent directories of a broken repository
    env = dict(os.environ, GIT_CEILING_DIRECTORIES=str(Path(repo).parent))
    return subprocess.run(["git", "-C", str(repo), *args], env=env, text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def check_revisions(facts, lock):
    """Every plugin that lazy.nvim manages is checked out at its locked commit."""
    failures, good, total = [], 0, 0
    for plugin in sorted(facts["plugins"], key=lambda item: item["name"]):
        if plugin["is_local"]:
            continue
        total += 1
        name, expected = plugin["name"], lock.get(plugin["name"], {}).get("commit")
        head = git(plugin["dir"], "rev-parse", "HEAD")
        actual = head.stdout.strip()
        if head.returncode:
            text = head.stderr.strip() or "no such directory"
            failures.append(("revision", f"{name}: expected {expected}, no valid Git repository: {text}"))
        elif expected is None:
            failures.append(("revision", f"{name}: missing in lazy-lock.json, installed {actual}"))
        elif actual != expected:
            failures.append(("revision", f"{name}: expected {expected}, installed {actual}"))
        else:
            changed = git(plugin["dir"], "ls-files", "-d", "-m").stdout.split()
            changed = [file for file in changed if file != "doc/tags"]
            if changed:
                failures.append(("revision", f"{name}: incomplete or changed checkout: {' '.join(changed[:5])}"))
            else:
                good += 1
    return failures, f"{good}/{total}"


def check_lock(before, after):
    if before == after:
        return []
    try:
        old, new = json.loads(before), json.loads(after)
    except ValueError:
        return [("revision", "lazy-lock.json is no longer valid JSON")]
    lines = [f"{name}: {old.get(name, {}).get('commit', 'not locked')} -> {new.get(name, {}).get('commit', 'removed')}"
             for name in sorted(set(old) | set(new)) if old.get(name) != new.get(name)]
    return [("revision", "Starting Neovim changed lazy-lock.json\n" + "\n".join(lines or ["formatting only"]))]


def check_startup(result):
    """Errors that Neovim reports without changing its exit status."""
    facts, failures = result["facts"], []
    if facts.get("script_error"):
        failures.append(("test", f"tests/verify-neovim.lua: {facts['script_error']}"))
    texts = [item["message"] for item in facts.get("notifications", []) if item["level"] >= 4]
    failures += [(kind_of(text, "config"), text) for text in texts]
    messages = ANSI.sub("", facts.get("messages") or "")
    found = MESSAGE_ERROR.search(messages)
    if found:
        text = messages[found.start():found.start() + 1500]
        failures.append((kind_of(text, "parser" if text.startswith("[nvim-treesitter") else "config"), text))
    if facts.get("maintenance"):
        failures.append(("test", "NVIM_MAINTENANCE is set, so this is not a normal start"))
    if result["timeout"]:
        kind = "network" if result["hung"] else "timeout"
        failures.append((kind, f"Stopped after {result['seconds']:.0f} seconds during: {facts.get('step')}\n"
                         + result["log"][-1500:]))
    elif not facts.get("complete") and not facts.get("script_error"):
        failures.append((kind_of(result["log"][-3000:], "config"),
                         f"Neovim ended during: {facts.get('step')} (exit status {result['code']})\n"
                         + result["log"][-1500:]))
    elif result["code"] != 0:
        failures.append(("config", f"Neovim exited with status {result['code']}"))
    return failures


def hidden_error(facts):
    """v:errmsg also keeps errors that a plugin suppressed with `silent!`. Only mention those."""
    error = facts.get("errmsg") or ""
    return error if error and error not in (facts.get("messages") or "") else ""


def check_parsers_installed(facts):
    failures = []
    for lang, state in sorted((facts.get("parsers") or {}).items()):
        if state["state"] == "failed":
            failures.append((kind_of(state["error"], "parser"), f"{lang}: {state['error']}"))
        elif state["state"] != "installed":
            failures.append(("timeout", f"{lang}: not installed after {PARSER_TIMEOUT} seconds"))
    return failures


def architectures(library):
    result = subprocess.run(["/usr/bin/lipo", "-archs", str(library)], text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return result.stdout.split()


def native_libraries(manager, plugins):
    """Return the expected build result of each plugin that compiles one."""
    dirs = {plugin["name"]: Path(plugin["dir"]) for plugin in plugins}
    found = {}
    if "blink.cmp" in dirs:
        commit = git(dirs["blink.cmp"], "rev-parse", "HEAD").stdout.strip()
        found["blink.cmp"] = manager.blink_library(dirs["blink.cmp"], commit)
    if "telescope-fzf-native.nvim" in dirs:
        found["telescope-fzf-native.nvim"] = dirs["telescope-fzf-native.nvim"] / "build/libfzf.so"
    return found


def check_library(library, machine=None):
    machine = machine or os.uname().machine
    if not library.is_file():
        others = ", ".join(sorted(item.name for item in library.parent.glob("lib*"))) or "none"
        return [("build", f"Missing {library}\nLibraries in that directory: {others}")]
    archs = architectures(library)
    if machine not in archs:
        return [("build", f"{library}: expected {machine}, built for {' '.join(archs) or 'an unknown format'}")]
    return []


def probes(facts, group, kind):
    """Return the failures and the count of one group of checks made inside Neovim."""
    items = [item for item in facts.get("checks", []) if item["group"] == group]
    failures = [(kind_of(item["detail"], kind), f"{item['name']}: {item['detail']}")
                for item in items if not item["ok"]]
    if not items and facts.get("complete") is False:
        return [], NOT_REACHED  # check_startup() reports why
    if not items:
        failures.append(("test", f"No check ran in the group '{group}'"))
    return failures, f"{len(items) - len([i for i in items if not i['ok']])}/{len(items)}"


def fingerprint(manager, data, plugins):
    """Identify everything that a later start must neither download nor rebuild."""
    state = {"lazy-lock.json": manager.LOCK.read_text(), "plugins": sorted(plugin["name"] for plugin in plugins)}
    for link in (manager.CURRENT, manager.PREVIOUS, manager.BIN / "nvim", data / "lazy", data / "site"):
        if link.is_symlink():
            state[str(link)] = os.readlink(link)
    files = list((data / "site/parser").glob("*.so")) + list((data / "site/parser-info").glob("*"))
    files += native_libraries(manager, plugins).values()
    for plugin in plugins:
        folder = Path(plugin["dir"])
        state[f"{plugin['name']} revision"] = git(folder, "rev-parse", "HEAD").stdout.strip()
        files.append(folder / ".git/HEAD")
    for file in files:
        # A rebuilt or cloned file gets another inode or time, even with equal content
        stat = file.stat() if file.exists() else None
        state[str(file)] = [stat.st_ino, stat.st_mtime_ns, stat.st_size] if stat else None
    return state


def compare(before, after):
    changed = sorted(key for key in set(before) | set(after) if before.get(key) != after.get(key))
    return [("state", "Changed after the first installation:\n" + "\n".join(changed))] if changed else []


# The daily update check only fetches. It must not check out or build anything.
UPDATE_CHECK = ("origin", "fetch", "status", "log")


def check_no_work(facts, allowed=()):
    """A start with everything installed runs no lazy.nvim task and no parser install."""
    failures = []
    for plugin in facts.get("plugins", []):
        tasks = [task["name"] for task in plugin["tasks"] if task["name"] not in allowed]
        if tasks:
            failures.append(("state", f"{plugin['name']}: lazy.nvim ran {', '.join(tasks)}"))
    if "[nvim-treesitter/install" in (facts.get("messages") or ""):
        failures.append(("state", "nvim-treesitter installed parsers again"))
    return failures


# ── Run Neovim ───────────────────────────────────────────────────────────────

class Session:
    def __init__(self, manager, nvim, env, work, logs, data):
        self.manager, self.nvim, self.env = manager, nvim, env
        self.work, self.logs, self.data = work, logs, data

    def run(self, mode, cwd=None):
        """Start Neovim in one mode of tests/verify-neovim.lua and wait for its report."""
        facts_file, log_file = self.logs / f"{mode}.json", self.logs / f"{mode}.log"
        facts_file.unlink() if facts_file.exists() else None
        env = dict(self.env, NVIM_TEST_MODE=mode, NVIM_TEST_REPORT=str(facts_file),
                   NVIM_TEST_CHECKS=str(SCRIPTS / "neovim-checks.lua"), NVIM_TEST_PROJECT=str(self.work / "project"),
                   NVIM_TEST_PARSER_TIMEOUT=str(PARSER_TIMEOUT), GIT_TERMINAL_PROMPT="0")
        env["NVIM_TEST_VERIFY"] = str(VERIFY)  # spares escaping the path in the command
        command = [str(self.nvim), "--cmd", "lua dofile(vim.env.NVIM_TEST_VERIFY)"]
        started = time.time()
        with log_file.open("wb") as log:
            code, timeout, hung = (run_terminal if mode == "ui" else run_headless)(
                command, env, str(cwd or self.work), log, log_file, TIMEOUTS[mode])
        try:
            facts = json.loads(facts_file.read_text())
        except (OSError, ValueError):
            facts = {"step": "start of Neovim", "complete": False}
        for key in ("plugins", "checks", "notifications"):
            # vim.json encodes an empty Lua table as an object
            facts[key] = facts.get(key) or []
        for plugin in facts["plugins"]:
            plugin["tasks"] = plugin["tasks"] or []
        ready = facts.get("ready_at")
        return {"mode": mode, "facts": facts, "code": code, "timeout": timeout, "hung": hung,
                "seconds": time.time() - started, "log": ANSI.sub("", log_file.read_text(errors="replace")),
                "startup": ready[0] + ready[1] / 1e6 - started if ready else None}


def stop(process):
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(process.pid, sig)
        except (ProcessLookupError, PermissionError):
            # macOS answers EPERM if the group only has ended processes left
            process.wait()
            return
        try:
            process.wait(5)
        except subprocess.TimeoutExpired:
            continue


def wait_for(process, log_file, timeout, pump=None):
    """Return (exit status, timed out, waits for a key)."""
    deadline = time.monotonic() + timeout
    try:
        while True:
            if pump:
                pump()
            try:
                return process.wait(0.01 if pump else 0.1), False, False
            except subprocess.TimeoutExpired:
                pass
            # config/lazy.lua waits for a key after it fails to clone lazy.nvim
            with log_file.open("rb") as log:
                log.seek(max(0, log_file.stat().st_size - 200))
                hung = b"Press any key to exit" in log.read()
            if hung or time.monotonic() > deadline:
                stop(process)
                return process.returncode, True, hung
    except BaseException:  # Ctrl-C, or SIGTERM through main()
        stop(process)
        raise


def run_headless(command, env, cwd, log, log_file, timeout):
    process = subprocess.Popen(command[:1] + ["--headless"] + command[1:], env=env, cwd=cwd, stdin=subprocess.DEVNULL,
                               stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    return wait_for(process, log_file, timeout)


def run_terminal(command, env, cwd, log, log_file, timeout):
    """Run Neovim's terminal UI, which starts the automatic update checks."""
    master, slave = pty.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 200, 0, 0))
    process = subprocess.Popen(command, env=dict(env, TERM="xterm-256color"), cwd=cwd, stdin=slave, stdout=slave,
                               stderr=slave, start_new_session=True)
    os.close(slave)
    os.set_blocking(master, False)
    # What to answer: the background colour query, like a real terminal, and the
    # prompt after a list of plugin updates that is longer than the message area
    answers = {b"\x1b]11;?": b"\x1b]11;rgb:0000/0000/0000\x07", b"\x1b[5n": b"\x1b[0n", b"Press ENTER": b"\r"}
    tails = dict.fromkeys(answers, b"")

    def pump():
        """Read once and answer. Return whether there was output."""
        try:
            # Neovim waits only 100 ms for an answer, so react at once
            data = os.read(master, 65536) if select.select([master], [], [], 0.1)[0] else b""
            log.write(data)
            log.flush()
            for query, answer in answers.items():
                # macOS returns at most 1024 bytes, so a query can span two reads.
                # The tail is shorter than the query: nothing is answered twice.
                seen = tails[query] + data
                tails[query] = seen[-(len(query) - 1):]
                if query in seen:
                    os.write(master, answer)
        except OSError:  # the terminal closed
            return False
        return bool(data)

    try:
        result = wait_for(process, log_file, timeout, pump)
        while pump():
            pass
        return result
    finally:
        os.close(master)


# ── Steps ────────────────────────────────────────────────────────────────────

def write_project(folder):
    """A project for the language servers and formatters, outside any real one."""
    files = {
        "lua/stylua.toml": 'indent_type = "Spaces"\n',
        "lua/main.lua": 'local greeting = "hello"\nprint(greeting)\n',
        "web/package.json": '{ "name": "neovim-test", "version": "1.0.0", "private": true, "type": "module" }\n',
        "web/tsconfig.json": '{ "compilerOptions": { "strict": true, "noEmit": true }, "include": ["*.ts"] }\n',
        "web/main.ts": 'const greeting: string = "hello";\nconsole.log(greeting);\n',
        "web/lint.js": "const unused = 1;\n",
        "web/eslint.config.js": 'export default [{ rules: { "no-unused-vars": "error" } }];\n',
    }
    for name, text in files.items():
        file = folder / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)
    for name in ("syntax", "format"):  # tests/verify-neovim.lua writes these samples
        (folder / name).mkdir()
    return folder


def install_eslint(session):
    log_file = session.logs / "npm.log"
    with log_file.open("w") as log:
        try:
            code = subprocess.run(["npm", "install", "--no-audit", "--no-fund", "--save-dev", "--save-exact", ESLINT],
                                  cwd=session.work / "project/web", env=session.env, stdin=subprocess.DEVNULL,
                                  stdout=log, stderr=subprocess.STDOUT, timeout=300).returncode
        except (OSError, subprocess.TimeoutExpired) as exc:
            log.write(str(exc))
            code = 1
    text = log_file.read_text()
    return [(kind_of(text, "test"), f"Could not install {ESLINT} in the test project\n{text[-800:]}")] if code else []


def full(session, report, in_place):
    manager = session.manager
    lazy_dir = session.data / "lazy"
    if lazy_dir.exists() and any(lazy_dir.iterdir()):
        raise TestError(f"{lazy_dir} already has plugins. This test needs a Neovim that never started.")
    lock_bytes = manager.LOCK.read_bytes()
    lock = json.loads(lock_bytes)

    print("→ First start: installing plugins, native modules and parsers...", flush=True)
    first = session.run("install")
    facts = first["facts"]
    version = subprocess.run([str(session.nvim), "--version"], env=session.env, text=True, timeout=30,
                             stdout=subprocess.PIPE).stdout.partition("\n")[0]
    report.add("Neovim nightly", [] if "-dev" in version else
               [("config", f"Expected a nightly build, got {version or 'no version'}")], version.replace("NVIM ", ""))
    if in_place:
        report.add("Configuration and links", in_place_failures(session, facts))
    report.add("Configuration startup", check_startup(first))
    report.times["First startup"] = first["seconds"]  # with all downloads and builds
    lazy = [plugin for plugin in facts["plugins"] if plugin["name"] == "lazy.nvim"]
    report.add("lazy.nvim bootstrap", [] if lazy and lazy[0]["loaded"] else
               [(kind_of(first["log"], "config"), "lazy.nvim did not load\n" + first["log"][-800:])])
    lock_failures = check_lock(lock_bytes, manager.LOCK.read_bytes())
    if not facts["plugins"]:
        report.add("Lockfile unchanged", lock_failures)
        report.add("Remaining checks", status="SKIP", count="Neovim listed no plugins")
        return
    failures, count = check_installed(facts, first["log"])
    installed = report.add("Plugin installation", failures, count)
    report.add("Plugin revision consistency", *check_revisions(facts, lock))
    report.add("Lockfile unchanged", lock_failures)
    retried = [plugin["name"] for plugin in facts["plugins"]
               if plugin["installed"] and NETWORK.search(plugin_log(plugin["name"], first["log"]))]
    if retried:
        report.notes.append("Installed only after a failed download: " + ", ".join(sorted(retried)))
    if facts.get("disabled"):
        report.notes.append("Disabled plugins, not checked: " + ", ".join(facts["disabled"]))
    local = [plugin["name"] for plugin in facts["plugins"] if plugin["is_local"]]
    if local:
        report.notes.append("Local plugins, revision not checked: " + ", ".join(local))
    waiting = sorted(plugin["name"] for plugin in facts["plugins"] if plugin["installed"] and not plugin["loaded"])
    if waiting:
        report.notes.append("Installed, not loaded until needed: " + ", ".join(waiting))
    parsers = check_parsers_installed(facts)
    if not installed:
        report.add("Tree-sitter parsers", parsers, status=None if parsers else "SKIP")
        report.add("Remaining checks", status="SKIP", count="plugins are missing")
        return
    plugins = facts["plugins"]
    baseline = fingerprint(manager, session.data, plugins)

    print("→ Native modules, parsers, language servers and formatters...", flush=True)
    project = write_project(session.work / "project")
    eslint = install_eslint(session)
    features = session.run("features", project)
    facts = features["facts"]
    failed = check_startup(features)
    if failed:
        report.add("Feature checks", failed)
    if hidden_error(facts):
        report.notes.append("Suppressed by a plugin while files were open: " + hidden_error(facts))
    libraries = native_libraries(manager, facts["plugins"])
    for name, title in (("blink.cmp", "blink.cmp native matcher"), ("telescope-fzf-native.nvim", "Telescope fzf native")):
        if name in libraries:
            problems = check_library(libraries[name])
            if problems:
                problems[0] = (kind_of(plugin_log(name, first["log"]), "build"),
                               problems[0][1] + "\n" + build_log(session, name, first["log"]))
            probe = [item for item in facts["checks"] if item["group"] == "native" and item["name"] == name]
            problems += [("build", item["detail"]) for item in probe if not item["ok"]]
            reached = probe or facts.get("complete")
            report.add(title, problems or ([] if probe or not reached else [("test", "The native module was not used")]),
                       None if reached else NOT_REACHED)
    failures, count = probes(facts, "native", "build")
    report.add("Plugins with a build step", [(kind, text if text.partition(":")[0] not in libraries else
                                              text.partition(":")[0] + ": see above") for kind, text in failures], count)
    failures, count = probes(facts, "parser", "parser")
    known = {text.partition(":")[0] for _, text in parsers}  # explain a failed install only once
    report.add("Tree-sitter parsers", parsers + [item for item in failures if item[1].partition(":")[0] not in known],
               count)
    failures, count = probes(facts, "server", "lsp")
    report.add("Language servers", eslint + failures, count)
    failures, count = probes(facts, "formatter", "formatter")
    report.add("Formatters", failures, count)
    failures, count = probes(facts, "save", "formatter")
    report.add("Format on save", failures, count)
    failures, count = probes(facts, "binary", "lsp")
    report.add("jdtls binary", failures, count if failures or count == NOT_REACHED else "no Neovim configuration")
    for item in facts["checks"]:
        if item["ok"] and item["detail"]:
            print(f"  {item['group']} {item['name']}: {item['detail']}")

    print("→ Second start...", flush=True)
    second = session.run("start")
    report.add("Second startup", check_startup(second) + check_no_work(second["facts"])
               + compare(baseline, fingerprint(manager, session.data, plugins)))
    if second["startup"]:
        report.times["Second startup"] = second["startup"]

    print("→ Start with a terminal UI and the automatic update checks...", flush=True)
    screen = session.run("ui")
    failures = check_startup(screen) + check_no_work(screen["facts"], UPDATE_CHECK)
    if in_place:
        failures += wait_for_manager(manager)
    failures += compare(baseline, fingerprint(manager, session.data, plugins))
    if SLOW_TERMINAL in (screen["facts"].get("messages") or ""):
        report.notes.append("The terminal of this test answered slowly (E1568), which is not a failure")
    checker = screen["facts"].get("checker") or {}
    if screen["facts"].get("complete") and not checker.get("finished"):
        failures.append(("timeout", "lazy.nvim did not finish its update check"))
    if checker.get("failed"):
        # Offline, the check must fail quietly. It must not break a start.
        report.notes.append("The update check failed for: " + ", ".join(checker["failed"]))
    report.add("Start with UI, update checks", failures)
    (session.logs / "baseline.json").write_text(json.dumps({"state": baseline, "plugins": plugins}))


def build_log(session, name, log):
    if name == "blink.cmp":
        file = Path(session.env.get("XDG_STATE_HOME") or Path(session.env["HOME"]) / ".local/state") / "nvim/logs/blink.cmp.log"
        if file.is_file():
            return f"{file}:\n" + "\n".join(file.read_text(errors="replace").splitlines()[-12:])
    return plugin_log(name, log)


def in_place_failures(session, facts):
    manager, failures = session.manager, []
    config = Path.home() / ".config/nvim"
    if not config.is_symlink() or config.resolve() != manager.CONFIG or facts.get("config") != str(manager.CONFIG):
        failures.append(("config", f"Expected {config} to link to {manager.CONFIG}. Neovim used {facts.get('config')}"))
    if facts.get("nvim") != str((manager.CURRENT / manager.EXE).resolve()):
        failures.append(("config", f"Expected the installed nightly, ran {facts.get('nvim')}"))
    try:
        manager.check_layout()
    except (OSError, RuntimeError) as exc:
        failures.append(("config", str(exc)))
    return failures


def wait_for_manager(manager):
    """Neovim starts nvim-check with a UI. Let it end, or it blocks the next bootstrap."""
    stamp, deadline = manager.ROOT / "last-check", time.monotonic() + 60
    while time.monotonic() < deadline:
        with (manager.ROOT / ".lock").open("a") as guard:
            try:
                fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return [] if stamp.exists() else [("config", "Neovim did not run nvim-check --daily")]
            except BlockingIOError:
                pass
        time.sleep(0.5)
    return [("timeout", "nvim-check --daily did not finish within 60 seconds")]


def recheck(session, report, stage):
    manager = session.manager
    try:
        saved = json.loads((session.logs / "baseline.json").read_text())
    except (OSError, ValueError):
        raise TestError("No complete --in-place run in " + str(session.logs))
    result = session.run("start")
    failures = check_startup(result) + in_place_failures(session, result["facts"]) + check_no_work(result["facts"])
    failures += compare(saved["state"], fingerprint(manager, session.data, saved["plugins"]))
    stages = saved.setdefault("stages", {})
    stages[stage] = not failures
    (session.logs / "baseline.json").write_text(json.dumps(saved))
    report.add("Bootstrap idempotency", [(kind, f"{stage}: {text}") for kind, text in failures],
               f"{sum(stages.values())}/{len(stages)}  {' '.join(stages)}")


def in_place_session(manager, logs):
    model = subprocess.run(["/usr/sbin/sysctl", "-n", "hw.model"], text=True, stdout=subprocess.PIPE).stdout
    if not model.startswith("VirtualMac"):
        raise TestError("--in-place changes the real Neovim data, so it only runs in a macOS VM")
    env = manager.editor_env()
    nvim = shutil.which("nvim", path=env.get("PATH"))
    if nvim != str(manager.BIN / "nvim"):
        raise TestError(f"Expected {manager.BIN / 'nvim'} first on PATH, found {nvim}")
    work = logs / "work"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir()
    return Session(manager, nvim, env, work, logs, manager.DATA)


def isolated_session(manager, root, logs):
    """Use the installed Neovim, with every directory that it writes to under root."""
    nvim = (manager.CURRENT / manager.EXE).resolve()
    if not nvim.is_file():
        found = shutil.which("nvim")
        if not found:
            raise TestError("Install Neovim first")
        nvim = Path(found)
    real, home = Path.home(), root / "home"
    env = manager.editor_env()
    # Keep Node.js and Rust, but not their caches. ~/.local/bin/nvim-check is not
    # in this home, so the start with a UI cannot touch the real installation.
    env.setdefault("NVM_DIR", str(real / ".nvm"))
    env.setdefault("RUSTUP_HOME", str(real / ".rustup"))
    for key in ("CARGO_HOME", "CARGO_TARGET_DIR", "XDG_CONFIG_DIRS", "XDG_DATA_DIRS", "NVIM_MAINTENANCE", "NVIM"):
        env.pop(key, None)
    env.update(HOME=str(home), **{f"XDG_{name.upper()}_HOME": str(root / name)
                                  for name in ("config", "data", "state", "cache")},
               XDG_RUNTIME_DIR=str(root / "run"))
    for name in ("home", "config", "data", "state", "cache", "run", "work"):
        (root / name).mkdir(mode=0o700)
    shutil.copytree(manager.CONFIG, root / "config/nvim")
    # Compare the lockfile that this Neovim can write, not the one in the repo
    manager.CONFIG = root / "config/nvim"
    manager.LOCK = manager.CONFIG / "lazy-lock.json"
    return Session(manager, nvim, env, root / "work", logs, root / "data/nvim")


def collect_logs(session):
    """Copy the logs that Neovim and its plugins write on their own."""
    state = Path(session.env.get("XDG_STATE_HOME") or Path(session.env["HOME"]) / ".local/state") / "nvim"
    for file in list(state.glob("*.log")) + list(state.glob("logs/*.log")):
        shutil.copy(file, session.logs / f"state-{file.name}")


def stop_prettierd(session):
    # It stays in the background after its first use
    if shutil.which("prettierd", path=session.env.get("PATH")):
        try:
            subprocess.run(["prettierd", "stop"], env=session.env, cwd=session.work, timeout=30,
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired) as exc:
            print(f"Could not stop prettierd: {exc}", file=sys.stderr)


def remove_tree(folder):
    """Try again: files once appeared in the npm cache of this home during the removal."""
    for _ in range(20):
        shutil.rmtree(folder, ignore_errors=True)
        if not folder.exists():
            return True
        time.sleep(0.5)
    return False


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--in-place", action="store_true")
    parser.add_argument("--recheck", metavar="STAGE")
    parser.add_argument("--logs", type=Path)
    args = parser.parse_args()
    manager, report, session, root = load_manager(), Report(), None, None
    in_place = args.in_place or args.recheck
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    try:
        if in_place:
            logs = (args.logs or DEFAULT_LOGS).resolve()
        else:
            root = Path(tempfile.mkdtemp(prefix="dotfiles-neovim.")).resolve()
            logs = (args.logs or root / "logs").resolve()
        logs.mkdir(parents=True, exist_ok=True)
        print(f"Logs: {logs}", flush=True)
        session = in_place_session(manager, logs) if in_place else isolated_session(manager, root, logs)
        if args.recheck:
            saved = json.loads((logs / "report.json").read_text()) if (logs / "report.json").exists() else {}
            report.rows, report.times = saved.get("rows", []), saved.get("times", {})
            recheck(session, report, args.recheck)
        else:
            full(session, report, in_place)
    except TestError as exc:
        report.add("Test setup", [("test", str(exc))])
    except Exception:  # a bug in this script must not look like a broken environment
        report.add("Test script", [("test", traceback.format_exc())])
    finally:  # also after Ctrl-C or SIGTERM
        if session:
            stop_prettierd(session)
    if session:
        collect_logs(session)
        (logs / "report.json").write_text(json.dumps({"rows": report.rows, "times": report.times}))
    code = report.exit_code()
    print(report.text())
    remove = root and code == 0 and remove_tree(root)
    if remove:
        print("Removed the temporary directories.")
    elif root:
        print(f"Temporary home, plugins and state: {root}")
    if args.logs or not remove:
        print(f"Logs: {logs}")
    return code


if __name__ == "__main__":
    sys.exit(main())
