"""Offline macOS tests. Run with /usr/bin/python3 -B tests/test_bootstrap.py.

Each test runs a copy of the repo with a temporary HOME and mock commands. A
sandbox blocks the network, the real Homebrew and writes outside the temporary
directory, so a hole in the mocks cannot change this Mac.
"""
import os
from pathlib import Path
import pty
import shutil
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

# curl reads $MOCK/<name>.mode: fail, empty, html, partial, flaky or noop.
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
  flaky)
    if [[ ! -e "$MOCK/$name.tried" ]]; then touch "$MOCK/$name.tried"; exit 56; fi
    cat "$MOCK/$name.sh" ;;
  noop) printf '#!/bin/bash\nexit 0\n' ;;
  broken) printf '#!/bin/bash\nexit 7\n' ;;
  *) cat "$MOCK/$name.sh" ;;
esac
"""

BREW = r"""#!/bin/bash
echo "brew $*" >> "$MOCK/calls"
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
# that also match commented-out lines.
NVM = r"""#!/bin/bash
mkdir -p "$NVM_DIR"
cat > "$NVM_DIR/nvm.sh" <<'INNER'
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
if [[ -z $(grep 'sdkman-init.sh' "$HOME/.zshrc") ]]; then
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
        for name in ("xcode-select", "sleep"):
            self.script(self.mock / "bin" / name, "#!/bin/bash\n")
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
                              text=True, timeout=120)

    def bootstrap(self, succeeds=True, **kwargs):
        calls = self.mock / "calls"
        calls.write_text("")
        result = self.sandboxed("/bin/bash", str(self.repo / "bootstrap.sh"),
                                PATH=f"{self.mock}/bin:/usr/bin:/bin:/usr/sbin:/sbin", **kwargs)
        self.calls = calls.read_text().splitlines()
        if succeeds:
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertIn(SUCCESS, result.stdout)
        else:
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

    # Remote installers

    def test_failed_downloads_are_reported_together(self):
        for name in ("omz", "nvm", "sdkman"):
            self.mode(name, "fail")
        output = self.bootstrap(succeeds=False)
        for name in ("omz", "nvm", "sdkman"):
            self.assertEqual(self.calls.count(f"curl {name}"), 3)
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
                self.assertEqual(output.count(reason), 9, output)
                self.assertFalse((self.mock / "partial-ran").exists())
                self.assertFalse((self.home / ".oh-my-zsh").exists())

    def test_transient_download_failure_is_retried(self):
        for name in ("omz", "nvm", "sdkman"):
            self.mode(name, "flaky")
        self.bootstrap()
        self.assertEqual(self.calls.count("curl omz"), 2)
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
        self.assertIn("is outdated", result.stdout)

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

    def test_missing_loaders_are_restored(self):
        self.bootstrap()
        original = self.zshrc.read_text()
        nvm_part, _, sdkman_part = original.partition("#THIS MUST")
        nvm_only, sdkman_only = nvm_part, self.source_line() + "#" + sdkman_part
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
                self.bootstrap()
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
        original = self.zshrc.read_text()
        for name, zshrc, local in (("upstream", original, ""), ("custom", self.source_line() + loaders, ""),
                                   (".zshrc.local", self.source_line(), loaders)):
            self.zshrc.write_text(zshrc)
            (self.home / ".zshrc.local").write_text(local)
            with self.subTest(name):
                self.bootstrap()
                self.assertEqual(self.zshrc.read_text(), zshrc)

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
        self.zshrc.write_text("sleep 60 &\n")
        start = time.monotonic()
        self.symlink()
        self.assertIn(self.source_line(), self.zshrc.read_text())
        script = f'source "{self.repo}/scripts/install-helpers.sh"; missing_in_new_zsh nvm'
        result = self.sandboxed("/bin/bash", "-c", script, PATH="/usr/bin:/bin")
        self.assertEqual(result.stdout, "nvm\n")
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
        managed = self.home / "managed"
        (nvim / "lua").mkdir(parents=True)
        (config / "nvim.bak").mkdir()
        managed.mkdir()
        (managed / "zshrc").write_text("alias mine=true\n")
        git.parent.mkdir()
        git.write_text("mine")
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
        for path in (nvim, tmux, git):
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
