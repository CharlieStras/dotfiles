"""Offline macOS tests. Run with /usr/bin/python3 -B tests/test_bootstrap.py.

Each test runs a copy of the repo with a temporary HOME and mock commands. A
sandbox blocks the network, the real Homebrew and writes outside the temporary
directory, so a hole in the mocks cannot change this Mac.
"""
import os
from pathlib import Path
import pty
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import unittest

# DOTFILES_TEST_SOURCE lets the same tests run against another checkout.
REPO = Path(os.environ.get("DOTFILES_TEST_SOURCE") or Path(__file__).resolve().parents[1])
MODERN_BASH = next((p for p in ("/opt/homebrew/bin/bash", "/usr/local/bin/bash") if os.path.exists(p)), None)
BREW_PATHS = "/opt/homebrew/bin/brew /usr/local/bin/brew"
SUCCESS = "Setup complete!"

# curl reads $MOCK/<name>.mode: fail, empty, html, partial, noop,
# or flaky<N> to fail the first N times.
CURL = r"""#!/bin/bash
out= url=
while (( $# )); do
  case "$1" in
    -o) out="$2"; shift ;;
    --connect-timeout|--max-time) shift ;;
    http*) url="$1" ;;
  esac
  shift
done
case "$url" in
  *Homebrew/install*) name=homebrew ;;
  *ohmyzsh*) name=omz ;;
  *nvm-sh*) name=nvm ;;
  *get.sdkman.io*) name=sdkman ;;
  *dotfiles/main/bootstrap.sh) name=quickstart ;;
  *) echo "unexpected URL: $url" >&2; exit 99 ;;
esac
echo "curl $name" >> "$MOCK/calls"
mode="$(cat "$MOCK/$name.mode" 2>/dev/null)"
[[ -z "$out" ]] || exec > "$out"
case "$mode" in
  fail) echo "curl: (56) The requested URL returned error: 503" >&2; exit 56 ;;
  empty) exit 0 ;;
  html) echo "<html>Sign in to this network</html>" ;;
  partial) printf '#!/bin/bash\ntouch "$MOCK/partial-ran"\n'; exit 18 ;;
  flaky*)
    if (( $(grep -cx "curl $name" "$MOCK/calls") <= ${mode#flaky} )); then exit 56; fi
    cat "$MOCK/$name.sh" ;;
  noop) printf '#!/bin/bash\nexit 0\n' ;;
  # get.sdkman.io leaves the profile edits out of the script on request.
  "") if [[ "$url" == *"?rcupdate=false" ]]; then printf '#!/bin/bash\nrcupdate=false\n'; fi
    cat "$MOCK/$name.sh" ;;
  broken) printf '#!/bin/bash\nexit 7\n' ;;
  *) cat "$MOCK/$name.sh" ;;
esac
"""

BREW = r"""#!/bin/bash
echo "brew $*" >> "$MOCK/calls"
if [[ -e "$MOCK/brew$1-fails" ]]; then exit 7; fi
if [[ -e "$MOCK/brew$1-empty" ]]; then exit 0; fi
case "$1" in
  shellenv) echo "export PATH=\"$MOCK/homebrew/bin:\$PATH\"" ;;
  --prefix) echo "$MOCK/homebrew" ;;
  bundle)
    if [[ "$2" == check ]]; then echo "→ Cask broken-app needs to be installed or updated."; exit 1; fi
    echo "MAS_SKIP=$HOMEBREW_BUNDLE_MAS_SKIP" >> "$MOCK/calls"
    # An App Store entry that was not skipped fails, as it does without sign-in.
    [[ " $HOMEBREW_BUNDLE_MAS_SKIP " == *" 999999999 "* ]] || exit 1
    [[ ! -e "$MOCK/bundle-fails" ]] ;;
esac
"""

OMZ = """#!/bin/sh
[ "$*" = "--unattended --keep-zshrc" ] || exit 2
mkdir "$HOME/.oh-my-zsh"
echo 'omz() { :; }' > "$HOME/.oh-my-zsh/oh-my-zsh.sh"
"""

# The profile edits below copy the upstream installers, including their greps
# that also match commented-out lines. Like upstream, each script finds its own
# directory if the variable is unset, and NVM completion needs nvm first.
NVM = r"""#!/bin/bash
mkdir -p "$NVM_DIR"
cat > "$NVM_DIR/bash_completion" <<'INNER'
if ! command -v nvm >/dev/null; then return; fi
__nvm() { :; }
INNER
cat > "$NVM_DIR/nvm.sh" <<'INNER'
export NVM_DIR="${NVM_DIR:-$HOME/.nvm}"
nvm() {
  case "$1" in
    --version) echo 0.40.4 ;;
    install)
      [ ! -e "$MOCK/node-fails" ] || return 3
      mkdir -p "$NVM_DIR/node/bin"
      for tool in node npm; do
        printf '#!/bin/sh\necho v24.0.0\n' > "$NVM_DIR/node/bin/$tool"
        chmod +x "$NVM_DIR/node/bin/$tool"
      done
      PATH="$NVM_DIR/node/bin:$PATH" ;;
  esac
}
if [ -d "$NVM_DIR/node/bin" ]; then PATH="$NVM_DIR/node/bin:$PATH"; fi
INNER
if ! grep -qc '/nvm.sh' "$PROFILE"; then
  printf '\nexport NVM_DIR="$HOME/.nvm"\n[ -s "$NVM_DIR/nvm.sh" ] && \\. "$NVM_DIR/nvm.sh"  # This loads nvm\n' >> "$PROFILE"
fi
if ! grep -qc '$NVM_DIR/bash_completion' "$PROFILE"; then
  printf '[ -s "$NVM_DIR/bash_completion" ] && \\. "$NVM_DIR/bash_completion"  # This loads nvm bash_completion\n' >> "$PROFILE"
fi
"""

SDKMAN = r"""#!/bin/bash
(( BASH_VERSINFO[0] >= 4 )) || exit 1
mkdir -p "$SDKMAN_DIR/bin" "$SDKMAN_DIR/candidates"
cat > "$SDKMAN_DIR/bin/sdkman-init.sh" <<'INNER'
export SDKMAN_DIR="${SDKMAN_DIR:-$HOME/.sdkman}"
SDKMAN_CANDIDATES_DIR="$SDKMAN_DIR/candidates"
sdk() {
  local name="$2" bin="$SDKMAN_CANDIDATES_DIR/$2/current/bin"
  [ "$name" != maven ] || name=mvn
  mkdir -p "$bin"
  printf '#!/bin/sh\n' > "$bin/$name"
  chmod +x "$bin/$name"
}
for candidate in java maven sbt; do
  PATH="$SDKMAN_CANDIDATES_DIR/$candidate/current/bin:$PATH"
done
INNER
if [[ "$rcupdate" != false && -z $(grep 'sdkman-init.sh' "$HOME/.zshrc") ]]; then
  echo -e "\n#THIS MUST BE AT THE END OF THE FILE FOR SDKMAN TO WORK!!!
export SDKMAN_DIR=\"$SDKMAN_DIR\"
[[ -s \"$SDKMAN_DIR/bin/sdkman-init.sh\" ]] && source \"$SDKMAN_DIR/bin/sdkman-init.sh\"" >> "$HOME/.zshrc"
fi
"""


class Bootstrap(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(MODERN_BASH, "Install Homebrew Bash first: brew install bash")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = root = Path(tmp.name).resolve()
        self.repo, self.home, self.mock = root / "repo", root / "home", root / "mock"
        self.zshrc = self.home / ".zshrc"
        self.brew = self.mock / "homebrew/bin/brew"
        for path in (self.repo, self.home, self.mock / "bin", self.brew.parent, root / "tmp"):
            path.mkdir(parents=True)
        shutil.copy(REPO / "bootstrap.sh", self.repo)
        for name in ("config", "scripts"):
            shutil.copytree(REPO / name, self.repo / name, symlinks=True)
        (self.repo / "Brewfile").write_text('brew "bash"\nmas "Mock Store App", id: 999999999\n')

        # Point the hardcoded Homebrew paths at the mock.
        self.replace(self.repo / "bootstrap.sh", BREW_PATHS, str(self.brew))
        self.replace(self.repo / "config/.zshrc", "/opt/homebrew/bin/brew", str(self.brew))
        for name in ("neovim.py", "install-node-tools.sh", "macos-defaults.sh"):
            self.script(self.repo / "scripts" / name, f'#!/bin/bash\necho "{name} $*" >> "$MOCK/calls"\n'
                                                      f'[[ ! -e "$MOCK/{name}-fails" ]]\n')
        self.script(self.brew, BREW)
        self.script(self.mock / "bin/curl", CURL)
        self.script(self.mock / "bin/xcode-select", "#!/bin/bash\n")
        self.script(self.mock / "bin/sleep", '#!/bin/bash\necho "sleep $*" >> "$MOCK/calls"\n')
        (self.mock / "bin/bash").symlink_to(MODERN_BASH)
        for name, text in (("omz", OMZ), ("nvm", NVM), ("sdkman", SDKMAN)):
            (self.mock / f"{name}.sh").write_text(text)

    def replace(self, path, old, new):
        text = path.read_text()
        self.assertIn(old, text)
        path.write_text(text.replace(old, new))

    @staticmethod
    def script(path, text):
        path.write_text(text)
        path.chmod(0o755)

    def mode(self, name, mode):
        (self.mock / f"{name}.mode").write_text(mode)

    def sandboxed(self, *command, stdin=subprocess.DEVNULL, **env):
        profile = ('(version 1)(allow default)(deny network*)(deny file-write*)'
                   f'(allow file-write* (subpath "{self.root}") (subpath "/dev"))'
                   '(deny process-exec (regex #"^/(opt/homebrew|usr/local)/.*bin/brew$"))')
        env = {"HOME": str(self.home), "TMPDIR": str(self.root / "tmp"), "MOCK": str(self.mock),
               "USER": "tester", "TERM": "dumb", **env}
        return subprocess.run(["/usr/bin/sandbox-exec", "-p", profile, *command], env=env, cwd=self.home,
                              stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, timeout=120,
                              # A background shell starts its children with SIGINT ignored.
                              preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL))

    def bootstrap(self, succeeds=True, **kwargs):
        calls = self.mock / "calls"
        calls.write_text("")
        result = self.sandboxed("/bin/bash", str(self.repo / "bootstrap.sh"),
                                PATH=f"{self.mock}/bin:/usr/bin:/bin:/usr/sbin:/sbin", **kwargs)
        self.calls = calls.read_text().splitlines()
        if succeeds:
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertIn(SUCCESS, result.stdout)
            self.assertNotIn("Setup incomplete", result.stdout)
        else:
            self.assertEqual(result.stdout.count("Failed steps:"), 1, result.stdout)
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertNotIn(SUCCESS, result.stdout)
            self.assertIn("then retry: bash", result.stdout)
        self.assertEqual(list((self.root / "tmp").iterdir()), [], "temporary installer left behind")
        return result.stdout

    def assert_shell_works(self):
        script = 'for c in nvm node sdk java mvn sbt; do whence $c >/dev/null || print "missing $c"; done; ' \
                 'print "java=$commands[java]"'
        output = self.sandboxed("/bin/zsh", "-lic", script, PATH="/usr/bin:/bin").stdout
        self.assertNotIn("missing", output)
        self.assertIn(f"java={self.home}/.sdkman/candidates/java/current/bin/java", output)

    @staticmethod
    def drain(fd):
        with open(fd, "rb", buffering=0) as terminal:
            try:
                while terminal.read(1024):
                    pass
            except OSError:
                pass  # the other end closed

    def source_line(self):
        return f'source "{self.repo}/config/.zshrc"\n'

    # Homebrew packages

    def test_fresh_install_skips_app_store(self):
        output = self.bootstrap()
        self.assertIn("Skipping App Store apps", output)
        self.assertIn("MAS_SKIP=999999999", self.calls)
        self.assertNotIn("macos-defaults.sh ", self.calls)
        self.assert_shell_works()

    def test_interactive_choices(self):
        # Menu choice 3 skips App Store apps; the last key answers the macOS prompt.
        for keys, succeeds, skipped in ((b"3\nn\n", True, "999999999"), (b"1\nn\n", False, "")):
            master, slave = pty.openpty()
            # Read the echo as a terminal does. Bash waits for it to drain.
            threading.Thread(target=self.drain, args=(master,), daemon=True).start()
            try:
                os.write(master, keys)
                with self.subTest(keys):
                    self.bootstrap(succeeds, stdin=slave)
                    self.assertIn(f"MAS_SKIP={skipped}", self.calls)
                    self.assertNotIn("macos-defaults.sh ", self.calls)
                    self.assert_shell_works()
            finally:
                os.close(slave)

    def test_bundle_failure_continues_and_exits_nonzero(self):
        (self.mock / "bundle-fails").touch()
        output = self.bootstrap(succeeds=False)
        self.assertIn("brew bundle could not install every Brewfile entry", output)
        self.assertIn("Cask broken-app", output)
        self.assertIn("neovim.py install", self.calls)
        self.assert_shell_works()

    def test_brew_prefix_failure_only_skips_rust(self):
        for flag in ("brew--prefix-fails", "brew--prefix-empty"):
            (self.mock / flag).touch()
            with self.subTest(flag):
                output = self.bootstrap(succeeds=False)
                self.assertIn("Rust:", output.split("Failed steps:")[1])
                self.assertIn("neovim.py install", self.calls)
                self.assert_shell_works()
            (self.mock / flag).unlink()

    def test_every_failure_is_in_the_summary(self):
        for flag in ("bundle-fails", "brew--prefix-fails", "neovim.py-fails", "node-fails"):
            (self.mock / flag).touch()
        self.mode("omz", "fail")
        self.mode("sdkman", "noop")
        summary = self.bootstrap(succeeds=False).split("Failed steps:")[1]
        for label in ("Homebrew packages:", "Rust:", "Neovim:", "Oh My Zsh:", "Node.js:", "SDKMAN:"):
            self.assertEqual(summary.count("• " + label), 1, summary)

    def test_broken_brew_stops_with_a_summary(self):
        (self.mock / "brewshellenv-fails").touch()
        output = self.bootstrap(succeeds=False)
        self.assertIn("'brew shellenv' failed", output.split("Failed steps:")[1])
        self.assertEqual(self.calls, ["brew shellenv"])

    def test_empty_shellenv_is_fine_if_brew_is_on_path(self):
        # Real brew prints nothing if its directories are already on PATH.
        (self.mock / "brewshellenv-empty").touch()
        self.assertIn("'brew shellenv' failed", self.bootstrap(succeeds=False))
        (self.mock / "bin/brew").symlink_to(self.brew)
        self.bootstrap()

    def test_unexpected_exit_keeps_recorded_failures(self):
        (self.mock / "bundle-fails").touch()
        script = self.repo / "bootstrap.sh"
        original = script.read_text()
        for command, status in (("false", 1), ("kill -TERM $$", 143), ("exit 0", 0)):
            script.write_text(original.replace('echo "→ Syncing config files..."', command))
            with self.subTest(command):
                summary = self.bootstrap(succeeds=False).split("Failed steps:")[1]
                self.assertIn("Homebrew packages:", summary)
                self.assertIn(f"stopped before it finished (exit status {status})", summary)

    # Quick start command

    def quick_start(self, shell, script, mode="", **kwargs):
        self.mode("quickstart", mode)
        (self.mock / "quickstart.sh").write_text("#!/usr/bin/env bash\n" + script)
        (self.mock / "calls").write_text("")
        readme = (REPO / "README.md").read_text()
        block = readme.split("## Quick Start")[1].split("```bash\n")[1].split("```")[0]
        result = self.sandboxed(shell, "-c", block, PATH=f"{self.mock}/bin:/usr/bin:/bin", **kwargs)
        self.assertEqual(list((self.root / "tmp").iterdir()), [], "temporary file left behind")
        return result

    def test_quick_start(self):
        ran = 'touch "$MOCK/ran"\n'
        for shell in ("/bin/bash", "/bin/zsh"):
            for mode, status in (("fail", 56), ("empty", 0), ("html", 2), ("partial", 18)):
                with self.subTest(shell=shell, mode=mode):
                    self.assertEqual(self.quick_start(shell, ran, mode).returncode, status)
                    self.assertFalse((self.mock / "ran").exists())
                    self.assertFalse((self.mock / "partial-ran").exists())
            for script, status in (("exit 7", 7), ("kill -INT $$", 130), ("true", 0)):
                with self.subTest(shell=shell, script=script):
                    code = self.quick_start(shell, ran + script).returncode
                    # Zsh replaces itself with the last command, so the signal reaches Python.
                    self.assertEqual(128 - code if code < 0 else code, status)
                    (self.mock / "ran").unlink()

    def test_quick_start_keeps_standard_input(self):
        for shell in ("/bin/bash", "/bin/zsh"):
            with self.subTest(shell), tempfile.TemporaryFile() as stdin:
                stdin.write(b"hello\n")
                stdin.seek(0)
                output = self.quick_start(shell, 'read -r answer; echo "answer=$answer"\n', stdin=stdin).stdout
                self.assertEqual(output, "answer=hello\n")

    def test_quick_start_runs_the_real_script(self):
        # Without a file, the script must still find the checkout in ~/dotfiles.
        script = (self.repo / "bootstrap.sh").read_text()
        self.repo.rename(self.home / "dotfiles")
        self.repo = self.home / "dotfiles"
        for shell in ("/bin/bash", "/bin/zsh"):
            with self.subTest(shell):
                result = self.quick_start(shell, script)
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assertIn(SUCCESS, result.stdout)
                self.assertIn(self.source_line(), self.zshrc.read_text())
                self.assert_shell_works()

    def test_quick_start_is_the_same_in_both_places(self):
        block = (REPO / "README.md").read_text().split("## Quick Start")[1].split("```bash\n")[1].split("```")[0]
        comment = "".join(f"#   {line}\n" for line in block.splitlines())
        self.assertIn(comment, (REPO / "bootstrap.sh").read_text())

    # Remote installers

    def test_failed_downloads_are_reported_together(self):
        for name in ("omz", "nvm", "sdkman"):
            self.mode(name, "fail")
        output = self.bootstrap(succeeds=False)
        for name in ("omz", "nvm", "sdkman"):
            self.assertEqual(self.calls.count(f"curl {name}"), 5)
        for label in ("Oh My Zsh", "NVM", "SDKMAN"):
            self.assertIn(f"Could not download the {label} installer", output)
        summary = output.split("Failed steps:")[1]
        for label in ("Oh My Zsh:", "Node.js:", "SDKMAN:"):
            self.assertIn(label, summary)

    def test_bad_responses_are_never_run(self):
        for mode, reason in (("empty", "empty response"), ("html", "not a shell script"),
                             ("partial", "curl exit status 18")):
            for name, label in (("omz", "Oh My Zsh"), ("nvm", "NVM"), ("sdkman", "SDKMAN")):
                self.mode(name, mode)
            with self.subTest(mode):
                output = self.bootstrap(succeeds=False)
                self.assertEqual(output.count(reason), 15, output)
                self.assertFalse((self.mock / "partial-ran").exists())
                self.assertFalse((self.home / ".oh-my-zsh").exists())

    def test_transient_download_failure_is_retried(self):
        for name, failures in (("omz", 1), ("nvm", 4), ("sdkman", 0)):
            self.mode(name, f"flaky{failures}")
        self.bootstrap()
        downloads = [call for call in self.calls if call.startswith(("curl", "sleep"))]
        self.assertEqual(downloads, ["curl omz", "sleep 4", "curl omz", "curl nvm", "sleep 4", "curl nvm", "sleep 8",
                                     "curl nvm", "sleep 16", "curl nvm", "sleep 32", "curl nvm", "curl sdkman"])
        self.assert_shell_works()

    def test_installer_failure_is_not_a_download_failure(self):
        for name in ("omz", "nvm", "sdkman"):
            self.mode(name, "broken")
        output = self.bootstrap(succeeds=False)
        self.assertEqual(output.count("installer exited with status 7"), 3, output)
        self.assertNotIn("Could not download", output)

    def test_missing_files_after_successful_installers(self):
        for name in ("omz", "nvm", "sdkman"):
            self.mode(name, "noop")
        output = self.bootstrap(succeeds=False)
        self.assertIn("oh-my-zsh.sh is missing", output)
        self.assertIn("NVM v0.40.4 is not in", output)
        self.assertIn("sdkman-init.sh is missing", output)

    def test_homebrew_failures_stop_the_setup(self):
        self.brew.unlink()
        for mode, reason in (("fail", "Could not download the Homebrew installer"),
                             ("empty", "Could not download the Homebrew installer"),
                             ("broken", "installer exited with status 7"),
                             ("noop", "brew was not found")):
            self.mode("homebrew", mode)
            with self.subTest(mode):
                self.assertIn(reason, self.bootstrap(succeeds=False))
                self.assertFalse(self.zshrc.exists())

    def test_homebrew_is_installed_when_missing(self):
        self.brew.rename(self.mock / "brew")
        (self.mock / "homebrew.sh").write_text(f'#!/bin/bash\ncp "$MOCK/brew" "{self.brew}"\n')
        self.bootstrap()
        self.assertIn("curl homebrew", self.calls)

    def test_downloaded_script_uses_the_existing_checkout(self):
        self.repo.rename(self.home / "dotfiles")
        self.repo = self.home
        shutil.move(str(self.home / "dotfiles/bootstrap.sh"), self.home)
        self.bootstrap()
        (self.home / "dotfiles/scripts/install-helpers.sh").unlink()
        result = self.sandboxed("/bin/bash", str(self.home / "bootstrap.sh"), PATH=f"{self.mock}/bin:/usr/bin:/bin")
        self.assertEqual(result.returncode, 1)
        self.assertIn("incompatible versions", result.stdout)

    def test_checkout_with_other_scripts_is_not_used(self):
        self.repo.rename(self.home / "dotfiles")
        self.repo = self.home
        shutil.move(str(self.home / "dotfiles/bootstrap.sh"), self.home)
        helpers = self.home / "dotfiles/scripts/install-helpers.sh"
        text = helpers.read_text()
        (self.home / ".nvm").mkdir()
        (self.home / ".nvm/nvm.sh").write_text("nvm() { echo 0.40.4; }\n")
        self.zshrc.write_text("# mine\n")
        for name, old in (("older", "HELPERS_VERSION=1"), ("newer", "HELPERS_VERSION=3"), ("without a version", "")):
            helpers.write_text(text.replace("HELPERS_VERSION=2", old))
            with self.subTest(name):
                # A value from the environment must not count.
                result = self.sandboxed("/bin/bash", str(self.home / "bootstrap.sh"), HELPERS_VERSION="2",
                                        PATH=f"{self.mock}/bin:/usr/bin:/bin")
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn("incompatible versions", result.stdout)
                self.assertEqual(self.zshrc.read_text(), "# mine\n")
                self.assertFalse((self.mock / "calls").exists(), "ran a setup step")

    def test_incomplete_oh_my_zsh_is_reported(self):
        (self.home / ".oh-my-zsh").mkdir()
        self.assertIn("is incomplete", self.bootstrap(succeeds=False))

    def test_other_step_failures(self):
        for flag, reason in (("neovim.py-fails", "Neovim:"), ("node-fails", "Node.js:"),
                             ("install-node-tools.sh-fails", "Node.js:")):
            (self.mock / flag).touch()
            with self.subTest(flag):
                self.assertIn(reason, self.bootstrap(succeeds=False).split("Failed steps:")[1])
                self.assertIn("sdk", self.zshrc.read_text())
            (self.mock / flag).unlink()
        self.bootstrap()

    # Loaders in ~/.zshrc

    # What the installers write if they may edit ~/.zshrc
    UPSTREAM_NVM = """
export NVM_DIR="$HOME/.nvm"
[ -s "$NVM_DIR/nvm.sh" ] && \\. "$NVM_DIR/nvm.sh"  # This loads nvm
[ -s "$NVM_DIR/bash_completion" ] && \\. "$NVM_DIR/bash_completion"  # This loads nvm bash_completion
"""
    UPSTREAM_SDKMAN = """
#THIS MUST BE AT THE END OF THE FILE FOR SDKMAN TO WORK!!!
export SDKMAN_DIR="$HOME/.sdkman"
[[ -s "$SDKMAN_DIR/bin/sdkman-init.sh" ]] && source "$SDKMAN_DIR/bin/sdkman-init.sh"
"""

    def test_missing_loaders_are_restored(self):
        self.bootstrap()
        nvm_only, sdkman_only = self.source_line() + self.UPSTREAM_NVM, self.source_line() + self.UPSTREAM_SDKMAN
        custom = "alias mine='echo kept'\nexport CUSTOM=1"  # no trailing newline
        for name, before in (("sdkman", nvm_only), ("nvm", sdkman_only), ("both", self.source_line())):
            before += custom
            self.zshrc.write_text(before)
            with self.subTest(name):
                self.bootstrap()
                after = self.zshrc.read_text()
                self.assertTrue(after.startswith(before + "\n"), after)
                self.assertEqual(after.count('&& \\. "$HOME/.nvm/nvm.sh"'), 0 if name == "sdkman" else 1)
                self.assertEqual(after.count('&& source "$HOME/.sdkman/bin/sdkman-init.sh"'), 0 if name == "nvm" else 1)
                self.assertFalse([c for c in self.calls if c.startswith("curl")], "reinstalled a component")
                self.assert_shell_works()
                self.assertNotIn("Adding", self.bootstrap())
                self.assertEqual(self.zshrc.read_text(), after)
                self.assertFalse((self.home / ".zshrc.bak").exists())

    def test_deleted_zshrc_is_restored(self):
        self.bootstrap()
        self.zshrc.unlink()
        self.bootstrap()
        self.assertFalse([c for c in self.calls if c.startswith("curl")])
        self.assert_shell_works()

    def test_commented_loaders_do_not_count(self):
        self.bootstrap()
        lines = self.zshrc.read_text().splitlines(keepends=True)
        commented = "".join("# " + line if "nvm" in line.lower() or "sdkman" in line.lower() else line
                            for line in lines)
        for installed in (True, False):
            if not installed:
                shutil.rmtree(self.home / ".nvm")
                shutil.rmtree(self.home / ".sdkman")
            self.zshrc.write_text(commented)
            with self.subTest(installed=installed):
                self.bootstrap()
                self.assertTrue(self.zshrc.read_text().startswith(commented))
                self.assert_shell_works()

    def test_loader_without_its_directory_variable_is_repaired(self):
        self.bootstrap()
        self.zshrc.write_text(self.source_line() + '[ -s "$NVM_DIR/nvm.sh" ] && \\. "$NVM_DIR/nvm.sh"\n'
                              '[[ -s "$SDKMAN_DIR/bin/sdkman-init.sh" ]] && source "$SDKMAN_DIR/bin/sdkman-init.sh"\n')
        self.bootstrap()
        self.assert_shell_works()

    def test_working_loaders_are_left_alone(self):
        self.bootstrap()
        loaders = ('export NVM_DIR=~/.nvm\n. ~/.nvm/nvm.sh\n'
                   'export SDKMAN_DIR=~/.sdkman; source $SDKMAN_DIR/bin/sdkman-init.sh\n')
        upstream = self.source_line() + self.UPSTREAM_NVM + self.UPSTREAM_SDKMAN
        for name, zshrc, local in (("own", self.zshrc.read_text(), ""), ("upstream", upstream, ""), ("custom", self.source_line() + loaders, ""),
                                   (".zshrc.local", self.source_line(), loaders)):
            self.zshrc.write_text(zshrc)
            (self.home / ".zshrc.local").write_text(local)
            with self.subTest(name):
                self.bootstrap()
                self.assertEqual(self.zshrc.read_text(), zshrc)

    # Partly missing loaders. Expected results list every line, so a duplicate fails.

    NVM_EXPORT = 'export NVM_DIR="$HOME/.nvm"'
    NVM_SOURCE = '[ -s "$NVM_DIR/nvm.sh" ] && \\. "$NVM_DIR/nvm.sh"  # This loads nvm'
    NVM_COMPLETION = '[ -s "$NVM_DIR/bash_completion" ] && \\. "$NVM_DIR/bash_completion"'
    NVM_ADDED = '[ -s "$HOME/.nvm/nvm.sh" ] && \\. "$HOME/.nvm/nvm.sh"'
    SDK_EXPORT = 'export SDKMAN_DIR="$HOME/.sdkman"'
    SDK_SOURCE = '[[ -s "$SDKMAN_DIR/bin/sdkman-init.sh" ]] && source "$SDKMAN_DIR/bin/sdkman-init.sh"'
    SDK_ADDED = '[[ -s "$HOME/.sdkman/bin/sdkman-init.sh" ]] && source "$HOME/.sdkman/bin/sdkman-init.sh"'

    def check_repair(self, before, expected, completion=True, installed=True):
        """Write the lines below the repo reference, then compare every non-blank line."""
        if not installed:
            for name in (".nvm", ".sdkman"):
                shutil.rmtree(self.home / name, ignore_errors=True)
        self.zshrc.write_text(self.source_line() + "\n".join(before))  # no trailing newline
        self.bootstrap()
        after = self.zshrc.read_text()
        self.assertEqual([line for line in after.splitlines()[1:] if line], expected)
        self.assertEqual([c for c in self.calls if c.startswith("curl")],
                         [] if installed else ["curl nvm", "curl sdkman"])
        self.assert_shell_works()
        if not installed:
            errors = self.sandboxed("/bin/zsh", "-lic", ":", PATH="/usr/bin:/bin").stdout
            self.assertNotIn(".zshrc:", errors)
        output = self.sandboxed("/bin/zsh", "-lic", 'print "completion=$+functions[__nvm]"', PATH="/usr/bin:/bin")
        self.assertIn(f"completion={int(completion)}", output.stdout)
        self.bootstrap()
        self.assertEqual(self.zshrc.read_text(), after)

    def test_partly_missing_nvm_loader(self):
        self.bootstrap()
        sdk, mine = [self.SDK_EXPORT, self.SDK_SOURCE], ["alias mine='echo kept'"]
        export, source, completion, added = self.NVM_EXPORT, self.NVM_SOURCE, self.NVM_COMPLETION, self.NVM_ADDED
        for name, before, after in (
                ("source", [export, completion], [export, added, completion]),
                ("commented source", [export, "# " + source, completion], [export, "# " + source, added, completion]),
                ("directory", [source, completion], [export, source, completion]),
                ("directory after use", [source, completion, export], [source, added, completion, export]),
                ("only completion", [completion], [export, added, completion])):
            with self.subTest(name):
                self.check_repair(mine + before + sdk, mine + after + sdk)
        for name, before in (("completion", [export, source]),
                             ("commented completion", [export, source, "# " + completion])):
            with self.subTest(name):
                self.check_repair(before + sdk + mine, before + sdk + mine + [completion])
        with self.subTest("only directory"):
            self.check_repair([export] + sdk + mine, [export] + sdk + mine + [added, completion])

    def test_new_install_with_a_partial_loader(self):
        # The installers would repeat the directory, or join their line to the last one.
        self.bootstrap()
        nvm = [self.NVM_EXPORT, self.NVM_ADDED, self.NVM_COMPLETION]
        sdk = [self.SDK_EXPORT, self.SDK_ADDED]
        for name, before, after in (
                ("nothing", [], nvm + sdk),
                ("NVM without completion", [self.NVM_EXPORT, self.NVM_SOURCE],
                 [self.NVM_EXPORT, self.NVM_SOURCE, self.NVM_COMPLETION] + sdk),
                ("only NVM_DIR", [self.NVM_EXPORT], nvm + sdk),
                ("only SDKMAN_DIR", [self.SDK_EXPORT], [self.SDK_EXPORT] + nvm + [self.SDK_ADDED]),
                ("complete", nvm + sdk, nvm + sdk)):
            with self.subTest(name):
                self.check_repair(before, after, installed=False)

    def test_completion_of_another_tool_does_not_count(self):
        self.bootstrap()
        sdk, nvm = [self.SDK_EXPORT, self.SDK_SOURCE], [self.NVM_EXPORT, self.NVM_SOURCE]
        other = '[[ -r "/opt/homebrew/etc/profile.d/bash_completion.sh" ]] && : bash_completion'
        self.check_repair(sdk + nvm + [other], sdk + nvm + [other, self.NVM_COMPLETION])
        for line in ('[ -s "${NVM_DIR}/bash_completion" ] && . "${NVM_DIR}/bash_completion"',
                     '. "$NVM_DIR"/bash_completion', ". ~/.nvm/bash_completion"):
            with self.subTest(line):
                self.check_repair(sdk + nvm + [other, line], sdk + nvm + [other, line])

    def test_loader_is_not_added_to_the_block_of_another_tool(self):
        self.bootstrap()
        sdk = [self.SDK_EXPORT, self.SDK_SOURCE]
        block = ["if false; then", '  [ -s "/other/bash_completion" ] && . "/other/bash_completion"', "fi"]
        plain = ['[ -s "/other/bash_completion" ] && . "/other/bash_completion"']
        for name, other in (("block", block), ("plain", plain)):
            with self.subTest(name):
                before = sdk + [self.NVM_EXPORT] + other
                self.check_repair(before, before + [self.NVM_ADDED, self.NVM_COMPLETION])

    def test_ineffective_completion_fails_without_growing(self):
        self.bootstrap()
        for name, rest in (("missing", ""), ("own line", self.NVM_COMPLETION + "\n"),
                           ("upstream line", self.NVM_COMPLETION + "  # This loads nvm bash_completion\n")):
            self.zshrc.write_text(self.source_line() + "\n".join(
                [self.SDK_EXPORT, self.SDK_SOURCE, self.NVM_EXPORT, self.NVM_SOURCE, "return", rest]))
            with self.subTest(name):
                output = self.bootstrap(succeeds=False)
                self.assertIn("completion line, but it has no effect", output)
                self.assertIn("could not add its completion", output)
                once = self.zshrc.read_text()
                self.assertEqual(once.count("&& \\. \"$NVM_DIR/bash_completion"), 1)
                self.bootstrap(succeeds=False)
                self.assertEqual(self.zshrc.read_text(), once)
        with self.subTest("a custom condition is the user's choice"):
            self.zshrc.write_text(self.source_line() + "\n".join(
                [self.SDK_EXPORT, self.SDK_SOURCE, self.NVM_EXPORT, self.NVM_SOURCE,
                 '[[ -n "$WANT_COMPLETION" ]] && . "$NVM_DIR/bash_completion"', ""]))
            before = self.zshrc.read_text()
            self.bootstrap()
            self.assertEqual(self.zshrc.read_text(), before)

    def test_partly_missing_sdkman_loader(self):
        self.bootstrap()
        nvm = [self.NVM_EXPORT, self.NVM_SOURCE, self.NVM_COMPLETION]
        export, source, added = self.SDK_EXPORT, self.SDK_SOURCE, self.SDK_ADDED
        for name, before, after in (("source", [export], [export, added]),
                                    ("directory", [source], [export, source]),
                                    ("directory not needed", [added], [added]),
                                    ("directory after use", [source, export], [source, export, added])):
            with self.subTest(name):
                self.check_repair(nvm + before, nvm + after)

    def test_repair_does_not_split_a_command(self):
        self.bootstrap()
        sdk = [self.SDK_EXPORT, self.SDK_SOURCE]
        split = ['[[ -n "$HOME" ]] &&', '  source "$NVM_DIR/nvm.sh"']
        self.check_repair(split + sdk, split + sdk + [self.NVM_EXPORT, self.NVM_ADDED, self.NVM_COMPLETION])

    def test_wrong_directory_is_overridden(self):
        self.bootstrap()
        wrong = ['export NVM_DIR="$HOME/old-nvm"', self.NVM_SOURCE, self.SDK_EXPORT, self.SDK_SOURCE]
        self.check_repair(wrong, wrong + [self.NVM_EXPORT, self.NVM_ADDED, self.NVM_COMPLETION])

    def test_custom_loader_without_completion_is_left_alone(self):
        self.bootstrap()
        custom = ['nvm() { unfunction nvm; . ~/.nvm/nvm.sh; nvm "$@"; }', 'path=(~/.nvm/node/bin $path)',
                  ". ~/.sdkman/bin/sdkman-init.sh"]
        self.check_repair(custom, custom, completion=False)
        # The installer's line in a function that runs later does not count either.
        lazy = ["load_nvm() {", "  " + self.NVM_EXPORT, "  " + self.NVM_SOURCE, "}",
                'nvm() { load_nvm; nvm "$@"; }'] + custom[1:]
        self.check_repair(lazy, lazy, completion=False)

    def test_detection_needs_no_temporary_files(self):
        # Bash 3.2 falls back to the working directory, so use one outside the sandbox.
        self.bootstrap()
        script = f'source "{self.repo}/scripts/install-helpers.sh"; cd /; missing_in_new_zsh nvm sdk'
        result = self.sandboxed("/bin/bash", "-c", script, TMPDIR="/nonexistent", PATH="/usr/bin:/bin")
        self.assertEqual(result.stdout, "")

    def test_ineffective_loader_fails_without_growing(self):
        self.bootstrap()
        self.zshrc.write_text(self.source_line() + "return\n")
        output = self.bootstrap(succeeds=False)
        self.assertIn("missing in a new Zsh", output)
        once = self.zshrc.read_text()
        self.bootstrap(succeeds=False)
        self.assertEqual(self.zshrc.read_text(), once)

    # Existing config files and backups

    def symlink(self, succeeds=True):
        result = self.sandboxed("/bin/bash", str(self.repo / "scripts/symlink.sh"),
                                PATH=f"{self.mock}/bin:/usr/bin:/bin:/usr/sbin:/sbin")
        self.assertEqual(result.returncode == 0, succeeds, result.stdout)
        self.assertFalse(list(self.home.glob(".*.??????")), "temporary file left behind")
        return result.stdout

    def git_value(self, key):
        # Apple's git launcher may first warn that the sandbox blocks its cache.
        output = self.sandboxed("/usr/bin/git", "config", "--global", "--includes", key, PATH="/usr/bin:/bin").stdout
        return output.splitlines()[-1]

    def test_custom_zshrc_and_backups_are_kept(self):
        custom = "export EDITOR=nano\nalias mine='echo kept'"  # no trailing newline
        self.zshrc.write_text(custom)
        self.zshrc.chmod(0o600)
        backups = {".zshrc.bak": "oldest", ".zshrc.bak.1": "older", ".gitconfig.bak": "git"}
        for name, text in backups.items():
            (self.home / name).write_text(text)
        self.bootstrap()
        once = self.zshrc.read_text()
        self.assertIn(self.source_line(), once)
        self.assertIn(custom + "\n", once)
        self.assertLess(once.index(self.source_line()), once.index(custom))
        self.assertFalse(self.zshrc.is_symlink())
        self.assertEqual(self.zshrc.stat().st_mode & 0o777, 0o600)
        shell = self.sandboxed("/bin/zsh", "-lic", 'print "$EDITOR $aliases[mine] $aliases[vim]"', PATH="/usr/bin:/bin")
        self.assertIn("nano echo kept nvim", shell.stdout)
        self.assert_shell_works()
        self.bootstrap()
        self.assertEqual(self.zshrc.read_text(), once)
        self.assertEqual({p.name: p.read_text() for p in self.home.glob(".*.bak*")}, backups)

    def test_custom_gitconfig_overrides_the_repo(self):
        path = self.home / ".gitconfig"
        custom = "[user]\n\temail = work@example.com\n[core]\n\thooksPath = ~/hooks"  # no trailing newline
        path.write_text(custom)
        self.symlink()
        self.assertTrue(path.read_text().endswith("\n" + custom))
        self.assertEqual(self.git_value("user.email"), "work@example.com")
        self.assertEqual(self.git_value("core.hooksPath"), "~/hooks")
        self.assertEqual(self.git_value("alias.st"), "status")
        once = path.read_text()
        self.assertIn("Skipping .gitconfig", self.symlink())
        self.assertEqual(path.read_text(), once)
        self.assertFalse(path.is_symlink())
        self.assertEqual(list(self.home.glob(".*.bak*")), [])

    def test_references_follow_a_moved_checkout(self):
        gitconfig = self.home / ".gitconfig"
        self.symlink()
        first = {path: path.read_text() for path in (self.zshrc, gitconfig)}
        own = {self.zshrc: "alias mine='echo kept'\nsource \"$HOME/mine/config/.zshrc\"\n",
               gitconfig: "[include]\n  path = ~/mine/config/.gitconfig\n[user]\n\temail = work@example.com\n"}
        old_repo = self.repo
        self.repo = self.root / "moved checkout"
        for name, unquoted, above in (("kept", False, ""), ("before quoting", True, ""),
                                      ("lines above", False, "export ABOVE=1\n"), ("removed", False, "")):
            if name == "removed":
                shutil.move(str(old_repo), str(self.root / "gone"))
            elif not self.repo.exists():
                shutil.copytree(old_repo, self.repo, symlinks=True)
            texts = {path: text + own[path] for path, text in first.items()}
            texts[self.zshrc] = above + texts[self.zshrc]
            if unquoted:
                texts[gitconfig] = texts[gitconfig].replace('"', "")
            for path, text in texts.items():
                path.write_text(text)
            with self.subTest(name):
                self.symlink()
                for path, text in texts.items():
                    expected = text.replace(str(old_repo), str(self.repo))
                    if unquoted and path == gitconfig:
                        expected = expected.replace(f"{self.repo}/config/.gitconfig", f'"{self.repo}/config/.gitconfig"')
                    self.assertEqual(path.read_text(), expected)
                self.assertEqual(self.git_value("alias.st"), "status")
                self.assertIn("Skipping .zshrc", self.symlink())

    def test_other_references_are_not_replaced(self):
        # Without this script's comment or position, they belong to the user.
        own = {self.zshrc: f'source "{self.root}/other/config/.zshrc"\n',
               self.home / ".gitconfig": '[user]\n\tname = me\n[include]\n  path = "/other/config/.gitconfig"\n'}
        for path, text in own.items():
            path.write_text(text)
        self.symlink()
        for path, text in own.items():
            self.assertTrue(path.read_text().endswith("\n" + text), path.read_text())

    def test_only_effective_references_count(self):
        git = self.home / ".gitconfig"
        os.symlink(self.repo, self.home / "alias")
        zsh_line, git_path = self.source_line(), f"{self.repo}/config/.gitconfig"
        for name, zshrc, gitconfig, effective in (
                ("commented", "# " + zsh_line, f"[include]\n# path = {git_path}\n", False),
                ("mentioned", f'NOTE="{self.repo}/config/.zshrc"\n', f"[note]\n\tpath = {git_path}\n", False),
                ("unreachable", "return\n" + zsh_line, f'[includeIf "gitdir:/none/"]\n\tpath = {git_path}\n', False),
                ("home variable", "source $HOME/alias/config/.zshrc\n", "[include]\npath = ~/alias/config/.gitconfig\n", True),
                ("nested", "[[ -n $HOME ]] && . ~/nested\n", "[include]\npath = nested.git\n", True)):
            (self.home / "nested").write_text(zsh_line)
            (self.home / "nested.git").write_text(f"[include]\npath = {git_path}\n")
            self.zshrc.write_text(zshrc)
            git.write_text(gitconfig)
            with self.subTest(name):
                self.symlink()
                once = self.zshrc.read_text(), git.read_text()
                self.assertEqual(once == (zshrc, gitconfig), effective)
                self.assertTrue(once[0].endswith(zshrc) and once[1].endswith(gitconfig))
                self.assertEqual(self.git_value("alias.st"), "status")
                shell = self.sandboxed("/bin/zsh", "-lic", 'print "vim=$aliases[vim]"', PATH="/usr/bin:/bin")
                self.assertIn("vim=nvim", shell.stdout)
                self.symlink()
                self.assertEqual((self.zshrc.read_text(), git.read_text()), once)

    def test_background_job_in_zshrc_does_not_block(self):
        # The job inherits the output of the new shell and outlives it.
        self.zshrc.write_text("sleep 60 &\nexport NVM_DIR=/mine\n")
        start = time.monotonic()
        self.symlink()
        self.assertIn(self.source_line(), self.zshrc.read_text())
        script = f'source "{self.repo}/scripts/install-helpers.sh"; missing_in_new_zsh nvm; value_in_new_zsh NVM_DIR'
        result = self.sandboxed("/bin/bash", "-c", script, PATH="/usr/bin:/bin")
        self.assertEqual(result.stdout, "nvm\n/mine\n")
        self.assertLess(time.monotonic() - start, 30)

    def test_copy_of_a_read_only_zshrc_is_writable(self):
        managed = self.home / "managed-zshrc"
        managed.write_text("alias mine=true\n")
        managed.chmod(0o444)
        os.symlink(managed, self.zshrc)
        self.bootstrap()
        self.assertEqual(self.zshrc.stat().st_mode & 0o777, 0o644)
        self.assertEqual(managed.stat().st_mode & 0o777, 0o444)
        self.assert_shell_works()

    def test_zdotdir_does_not_grow_an_unused_zshrc(self):
        (self.home / ".zshenv").write_text('ZDOTDIR="$HOME/zdotdir"\n')
        self.zshrc.write_text("alias mine=true\n")
        self.symlink()
        once = self.zshrc.read_text()
        self.assertIn(self.source_line(), once)
        self.symlink()
        self.assertEqual(self.zshrc.read_text(), once)

    def test_broken_gitconfig_is_reported_and_kept(self):
        path = self.home / ".gitconfig"
        path.write_text("[broken\n")
        self.assertIn("Git cannot read", self.symlink(succeeds=False))
        self.assertEqual(path.read_text(), "[broken\n")

    def test_existing_links_and_directories(self):
        config = self.home / ".config"
        nvim, tmux, git = config / "nvim", config / "tmux", config / "git/ignore"
        ghostty = config / "ghostty"
        managed = self.home / "managed"
        (nvim / "lua").mkdir(parents=True)
        (config / "nvim.bak").mkdir()
        managed.mkdir()
        (managed / "zshrc").write_text("alias mine=true\n")
        git.parent.mkdir()
        git.write_text("mine")
        ghostty.mkdir()
        (ghostty / "config.ghostty").write_text("font-size = 20")
        os.symlink(managed, tmux)
        os.symlink("gone", config / "tmux.bak")  # a broken link is still a backup
        os.symlink("managed/zshrc", self.zshrc)
        os.symlink("gone", self.home / ".gitconfig")
        self.symlink()

        def links():
            return {str(p.relative_to(self.home)): os.readlink(p) if p.is_symlink() else None
                    for p in [*self.home.glob(".*"), *config.glob("*"), git, git.with_name("ignore.bak")]}

        once = links()
        self.assertTrue((config / "nvim.bak.1/lua").is_dir())
        self.assertEqual(list((config / "nvim.bak").iterdir()), [])
        self.assertEqual(once[".config/tmux.bak"], "gone")
        self.assertEqual(once[".config/tmux.bak.1"], str(managed))
        self.assertEqual((git.with_name("ignore.bak")).read_text(), "mine")
        self.assertEqual((config / "ghostty.bak/config.ghostty").read_text(), "font-size = 20")
        for path in (nvim, tmux, git, ghostty):
            self.assertTrue(path.samefile(self.repo / "config" / path.relative_to(self.home)))
        # A linked file keeps working as a local copy; the original is untouched.
        self.assertEqual(once[".zshrc.bak"], "managed/zshrc")
        self.assertEqual(once[".gitconfig.bak"], "gone")
        self.assertIsNone(once[".zshrc"])
        self.assertIsNone(once[".gitconfig"])
        self.assertTrue(self.zshrc.read_text().endswith("alias mine=true\n"))
        self.assertEqual((managed / "zshrc").read_text(), "alias mine=true\n")
        self.assertEqual(list(managed.iterdir()), [managed / "zshrc"])
        self.symlink()
        self.assertEqual(links(), once)

    def test_backup_uses_the_first_free_number(self):
        nvim = self.home / ".config/nvim"
        nvim.mkdir(parents=True)
        (nvim / "current").touch()
        old = [nvim.with_name("nvim.bak"), nvim.with_name("nvim.bak.1")]
        for path in old:
            path.write_text(path.name)
        self.symlink()
        self.assertTrue((nvim.with_name("nvim.bak.2") / "current").exists())
        self.assertEqual([path.read_text() for path in old], ["nvim.bak", "nvim.bak.1"])
        self.symlink()
        self.assertFalse(nvim.with_name("nvim.bak.3").exists())

    def test_hard_link_to_the_repo_is_replaced(self):
        config = self.repo / "config"
        before = [(config / name).read_bytes() for name in (".zshrc", ".gitconfig")]
        for name in (".zshrc", ".gitconfig"):
            os.link(config / name, self.home / name)
        self.bootstrap()
        self.assertEqual([(config / name).read_bytes() for name in (".zshrc", ".gitconfig")], before)
        self.assertEqual((config / ".zshrc").stat().st_nlink, 1)
        self.assertTrue(self.zshrc.read_text().startswith("# Local zshrc"))
        self.assert_shell_works()

    def test_link_from_an_older_version_is_replaced(self):
        for name in (".zshrc", ".gitconfig"):
            os.symlink(self.repo / "config" / name, self.home / name)
        before = (self.repo / "config/.zshrc").read_bytes()
        self.symlink()
        self.assertEqual((self.repo / "config/.zshrc").read_bytes(), before)
        self.assertFalse(self.zshrc.is_symlink())
        self.assertIn(self.source_line(), self.zshrc.read_text())
        self.assertEqual(list(self.home.glob(".*.bak*")), [])

    def test_linked_config_directory_is_left_alone(self):
        os.symlink(self.repo / "config/.config", self.home / ".config")
        self.symlink()
        self.assertTrue((self.repo / "config/.config/nvim/init.lua").is_file())
        self.assertFalse((self.repo / "config/.config/nvim").is_symlink())

    def test_repo_config_has_no_loaders(self):
        before = (self.repo / "config/.zshrc").read_bytes()
        self.bootstrap()
        self.assertEqual((self.repo / "config/.zshrc").read_bytes(), before)
        self.assertNotRegex(before.decode(), r"(?m)^[^#]*(nvm\.sh|sdkman-init\.sh)")


if __name__ == "__main__":
    unittest.main()
