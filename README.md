# dotfiles

Personal macOS setup — bootstraps a fresh machine with Homebrew packages, shell/Git configs, and sensible system defaults, all via a single command.

## Features

- **One-command bootstrap** installs Xcode CLT, Homebrew, Oh My Zsh, and packages from the `Brewfile`.
- **Declarative package management** via `Brewfile` (`brew bundle`).
- **Neovim nightly** with daily update checks, locked plugins and local rollback.
- **Node.js via NVM**: installs a pinned NVM release and selects the latest LTS Node.js by default.
- **Safe linking** of config files into `$HOME` — anything replaced is first moved to `*.bak`, `*.bak.1`, and so on, so older backups are never overwritten.
- **Machine-local settings stay local**: `~/.zshrc` and `~/.gitconfig` are local files that load the repo copies instead of symlinks, so installers and `git config --global` never write into the repo.
- **Opt-in macOS defaults** (Dock auto-hide, etc.) applied only after confirmation.
- **Idempotent**: re-running the script skips anything already installed or linked.

## Requirements

- macOS (Apple Silicon supported — Homebrew is sourced from `/opt/homebrew`)
- Internet access
- Admin password (for Xcode CLT / Homebrew)
- An Apple Account if you want to install Mac App Store apps during setup

## Quick Start

Run directly via `curl` on a fresh machine:

```bash
script="$(curl -fsSL https://raw.githubusercontent.com/CharlieStras/dotfiles/main/bootstrap.sh)" && bash -c "$script"
```

Paste the line into Zsh or Bash. It runs the script only after a complete
download, and returns its exit status. If the download fails, nothing runs and
the status is not 0.

Or clone first and run locally:

```bash
git clone https://github.com/CharlieStras/dotfiles.git ~/dotfiles
cd ~/dotfiles
bash bootstrap.sh
```

After the script prints `Setup complete!`, restart your terminal for all changes
to take effect. If a step fails, see [Failures and retries](#failures-and-retries).

Re-running the `curl` command is safe: it reuses an existing `~/dotfiles`
checkout instead of cloning again. It does not `git pull`, and it stops if the
checkout does not fit the downloaded script.

The repo is cloned over HTTPS because a fresh machine has no SSH key yet. Once
your key is added to GitHub, switch the remote so you can push:

```bash
git -C ~/dotfiles remote set-url origin git@github.com:CharlieStras/dotfiles.git
```

## Mac App Store sign-in

The full Xcode app is optional. The bootstrap installs the required Xcode
Command Line Tools separately, even if you skip App Store apps.

Before running `brew bundle`, the script lists missing App Store apps and
offers three choices:

1. **Already signed in** proceeds with installation.
2. **Open the App Store** opens the macOS app. Sign in there, complete any
   verification, then return to Terminal and press Enter. Type `s` and press
   Enter to skip if you cannot sign in. Enter credentials only in macOS.
3. **Skip** installs the other packages. This is the default if you press
   Enter at the menu, run without a terminal, or the App Store cannot open.

`brew bundle` installs `mas` when needed. macOS may ask you to approve a
download. If an App Store download fails, the remaining setup continues and the
script exits with a nonzero status. Skipping App Store apps is not a failure.
Run `bash bootstrap.sh` again from the repo to retry skipped or failed apps.

The script checks installed IDs with `mas list` when available and also
looks for matching app bundles in `/Applications` and `~/Applications`.
Installed apps are skipped for this run, so there is no sign-in menu when
all are present. Use the App Store to update them. Running `brew bundle`
directly bypasses the menu and requires you to sign in first for store apps.

## What `bootstrap.sh` Does

1. Installs **Xcode Command Line Tools** (if missing) — on first run the script exits after the GUI installer launches; re-run it once that finishes.
2. **Clones** this repo into `~/dotfiles` when executed via `curl` (skipped if it is already there).
3. Installs **Homebrew**, offers [App Store sign-in](#mac-app-store-sign-in) when needed, and runs `brew bundle`. On Apple Silicon this includes the Herdr desktop app (`herdr-app`).
4. Sets up **Rust** with the stable toolchain via Homebrew's `rustup`, so blink.cmp can build its native fuzzy matcher (without it, blink.cmp warns and falls back to Lua).
5. Installs the [official Neovim nightly](https://github.com/neovim/neovim/releases/tag/nightly) for Apple Silicon or Intel under `~/.local`. The installer uses the Command Line Tools' Python 3 and verifies the archive against GitHub's SHA-256 before extracting it.
6. Symlinks the files in `config/` into `$HOME` and makes local `~/.zshrc` / `~/.gitconfig` files load `config/.zshrc` / `config/.gitconfig`, via `scripts/symlink.sh`. Existing local settings are kept and override the repo.
7. Installs **Oh My Zsh** (unattended mode, keeping the `~/.zshrc` written in the previous step, so its template never replaces it).
8. Installs **NVM**, then installs the latest LTS **Node.js**, sets it as the default, and installs global Node.js editor tools.
9. Installs **SDKMAN** using Bash 4 or newer from the Brewfile, then installs **Java**, **Maven**, and **sbt**.

   On a fresh Mac, `sdk install java` selects SDKMAN's recommended JDK for
   your platform. SDKMAN manages a single JDK on a fresh install, with no
   vendor or version pinned. Homebrew may install its own OpenJDK as a
   dependency of `jdtls`. Check the active JDK in a new terminal with
   `sdk current java` and `java -version`.

   The NVM and SDKMAN installers run with their own shell profile edits turned
   off, because they can repeat lines or damage an unfinished one. The script
   opens a new Zsh to test `nvm` and `sdk` separately, and adds only the loader
   lines that are missing from the local `~/.zshrc`. The rest of the file stays
   as it is. Bash profiles are not changed.
10. Prompts before applying **macOS system preferences** via `scripts/macos-defaults.sh`.
11. Checks that a new Zsh finds `nvm`, `node`, `sdk`, `java`, `mvn` and `sbt`, then prints the result.

### Failures and retries

The script exits with status 0 and prints `Setup complete!` only when every
required step succeeds. Skipping App Store apps or macOS preferences is fine.
On a fresh Mac without the Command Line Tools, the first run also exits with
status 0 after it opens Apple's installer, but it doesn't print that message.

If the Brewfile, Rust, Neovim, Oh My Zsh, Node.js or SDKMAN step fails, the
others still run. The script then lists the failed steps and missing Brewfile
entries, and exits with a nonzero status. A Homebrew or config sync failure
stops the run because later steps depend on it. If the script is interrupted
or stops unexpectedly, it still lists the failures so far. Fix the reported
cause and run `bash bootstrap.sh` again.

The Homebrew, Oh My Zsh, NVM and SDKMAN installers are saved to a temporary
file before they run. Each download gets five attempts of up to 60 seconds,
with waits of 4, 8, 16 and 32 seconds in between. Empty responses, partial
downloads and web pages are never executed. After an installer succeeds, the
script checks that the expected files exist.

If downloads from GitHub keep failing, for example with HTTP 503, wait and run
the script again. If you have a proxy, set it first in the same terminal. curl,
Git, Homebrew, npm and rustup all read these variables:

```bash
export http_proxy=http://<host>:<port> https_proxy=http://<host>:<port>
```

On a new Mac, proxy apps from the `Brewfile` are not installed yet. Use a proxy
on another device or a phone hotspot, or install the proxy app by hand first.
Keep the proxy address out of this repo.

## Neovim updates and rollback

For an existing checkout, close Neovim and run `./scripts/neovim.py install`
from the repo to migrate without rerunning the rest of the bootstrap.
Keep `~/.local/bin` first on your PATH. The installer saves the previous
source build under `~/.local/opt/neovim/legacy` and leaves `~/Projects/neovim`
intact. Open Neovim once on a new Mac to install plugins from the tracked
`config/.config/nvim/lazy-lock.json`.

Interactive Neovim checks for a newer nightly in the background on startup
at most once a day. lazy.nvim checks for plugin updates daily. Both checks
only notify you. Close Neovim before updating or rolling back.

| Command | What it does |
| --- | --- |
| `nvim-check` | Check the official nightly and list available plugin updates now. |
| `nvim-update` | Stage the latest nightly and plugin updates, test startup, then switch versions. |
| `nvim-rollback` | Swap the active and previous installations, including plugins, parsers and lockfile, without a download. Run again to switch back. |

The manager links `~/.local/bin/nvim` and the `lazy` and `site` directories
in Neovim's data directory to the current snapshot. A failed download,
checksum mismatch or failed plugin check leaves the active version in place.
An update with no changes keeps the rollback point. After an upgrade,
test your normal workflow and commit the lockfile if it changed.

```bash
git diff -- config/.config/nvim/lazy-lock.json
git add config/.config/nvim/lazy-lock.json
git commit -m "chore(config/nvim): update plugin revisions"
```

If a plugin download fails, lazy.nvim removes that plugin from the lockfile and
later installs its latest version. `lua/config/lazy.lua` puts the lockfile back
during startup, so a retry installs the locked version. If only the checkout of
the locked commit failed, the plugin is already there: run `:Lazy restore`.

On another Mac, pull the changes and run `:Lazy restore` to match the
committed plugin versions. The lockfile covers plugins only. Direct
`:Lazy update` changes the current snapshot in place, so use `nvim-update`
when you want a rollback point. Rollback leaves your Lua configuration intact.

On macOS 27, the loader can reject the native `blink.cmp` library with a
`mis-aligned LINKEDIT string pool` error. The build hook uses the macOS 26
Command Line Tools SDK when available on that OS and restores the environment
after the build. An explicit `SDKROOT` takes precedence. If the native matcher
worked before an upgrade, the candidate must load it before activation.

Run the offline snapshot tests on macOS with
`/usr/bin/python3 -B tests/test_neovim.py`.

## Test the first start of Neovim

```bash
/usr/bin/python3 -B scripts/test-neovim.py
```

This starts the installed Neovim without any plugins and waits until everything
is installed. It takes one to four minutes. Home, config, plugins, state and
caches are in a temporary directory, so your own Neovim data does not change.
It needs a network connection and the tools that `bootstrap.sh` installs.

| Start | Checks |
| --- | --- |
| First, headless | Startup errors, every plugin present and at its commit in `lazy-lock.json`, lockfile unchanged |
| With test files, headless | Native modules of blink.cmp and Telescope, each Tree-sitter parser and its queries, each enabled language server, each formatter, format on save |
| Second, headless | No download, build or parser install, and unchanged files |
| In a terminal | The automatic update checks run and change nothing |

The lists of plugins, parsers, language servers and formatters come from the
running configuration. A new one without a test sample fails the test: add the
sample to `tests/verify-neovim.lua`. The exit status of Neovim is not enough,
because it is 0 after a failed download, build or plugin setup.

ESLint needs its library in the project, so the test installs a fixed version in
its temporary project. `jdtls` is only checked as a command, because Neovim has
no configuration for it. Completion menus, key mappings and colours are not tested.

The exit status is 0 if everything passed, 1 if a check failed and 2 if the test
itself failed. Each failure has a kind:

| Kind | Look at |
| --- | --- |
| `network` | Your connection or proxy, then run the test again |
| `revision` | The expected and installed commits in the report |
| `build` | `install.log`, and `state-blink.cmp.log` for blink.cmp |
| `parser` | `install.log`. Compiling needs `tree-sitter` and the Command Line Tools |
| `lsp` | `state-lsp.log` |
| `formatter`, `config` | The message in the report, `features.log` |
| `timeout` | The report names the step that was still running |
| `state` | The files that a later start or bootstrap run changed |
| `test` | `scripts/test-neovim.py` or `tests/verify-neovim.lua`, not Neovim |

After a failure the script keeps the temporary directory and prints its path.
`--logs DIR` keeps the logs of every run in `DIR`.

The offline tests of this script cover missing plugins, wrong revisions, missing
native modules, timeouts and similar cases:
`/usr/bin/python3 -B tests/test_verify_neovim.py`.

## Offline bootstrap tests

```bash
/usr/bin/python3 -B tests/test_bootstrap.py
```

These tests simulate failed downloads, failed installers, missing loaders,
existing config files and backups. They also run the Quick Start line above.
They run a copy of the repo with a temporary home directory and mock commands.
A macOS sandbox blocks network access, the real Homebrew and writes outside
the temporary directory. They need Homebrew's Bash from the Brewfile.

## Test on a fresh macOS VM

On an Apple Silicon Mac with Tart and a stopped local `macos-base` template, run

```bash
bash scripts/test-bootstrap.sh
```

If the VM cannot reach GitHub reliably, use a proxy that runs on this Mac:

```bash
DOTFILES_TEST_PROXY=http://127.0.0.1:7897 bash scripts/test-bootstrap.sh
```

The proxy may listen on `127.0.0.1` only. During the test, `scripts/test-proxy.py`
forwards it on the VM's network to this one VM, and stops when the test ends.
The template and the proxy's own settings don't change. Without the variable,
the VM connects directly.

The template needs a dedicated `tester` account with automatic login, the
Tart Guest Agent running as that user, Xcode Command Line Tools, and an empty
`/opt/homebrew` writable by `tester`. Leave Homebrew and dotfiles uninstalled.
Anyone who can start the template or a clone can access that account. Keep
personal credentials out of the template.

The test boots a disposable headless clone. It copies the working versions of
`bootstrap.sh`, `Brewfile`, `config/`, `scripts/` and `tests/`, including new
non-ignored files. The host checkout and home directory are never mounted.
It runs `/bin/bash bootstrap.sh` with `NONINTERACTIVE=1` and `HOMEBREW_NO_SUDO=1`.
The non-interactive run skips App Store sign-in and optional macOS preferences.
It exercises the local checkout path, so the initial Git clone and CLT installer
are outside this test.

The test runs the bootstrap five times in the same clone:

1. `first` installs everything on the clean system. Then Neovim starts for the
   first time and runs [the Neovim test](#test-the-first-start-of-neovim) with the
   real home directory and config links.
2. `repeat` runs it again. Local config, backups and active tool versions must
   stay the same, including a custom line added to `~/.zshrc`.
3. `restored` runs it after deleting the guest's `~/.zshrc`. The loaders must
   return without changing the installed toolchain.
4. `partial` starts from custom config files without repo references, a partly
   missing NVM loader and an old `~/.zshrc.bak`. Custom settings and the backup
   must survive, without repeated lines.
5. `final` runs it again. Nothing may change.

After each run, a fresh interactive login Zsh checks the Brewfile, Rust,
Neovim nightly, config links, shell loaders, Node.js tools and SDKMAN defaults.
After the later runs, Neovim starts once more. Its plugins, parsers, native modules,
lockfile and snapshot links must be the same files as after `first`. Nothing is
downloaded or built again. The last report includes all stages.

A failed run, check or comparison returns a nonzero status. Each bootstrap run
has a one-hour limit and each verification has a five-minute limit. The Neovim
test has its own limits for each start, 65 minutes in total. The script
prints the clone name and temporary host log directory (`tart.log`,
`result.log`, and `bootstrap-*.log`, `verify-*.log`, `neovim-*.log`, `state-*.log`).
Its `neovim/` directory has the detailed Neovim logs from the clone, also after a
failure. The script deletes the clone on success and stops it for inspection on failure. Use `tart run <name>` to
inspect a retained clone and `tart delete <name>` when finished with it.

## Repository Layout

```
dotfiles/
├── bootstrap.sh            # Entry point — run this first
├── Brewfile                # Homebrew packages, casks, and Mac App Store apps
├── config/                 # Files linked into $HOME (.zshrc, .gitconfig, .config/ghostty, .config/nvim, .config/tmux, .config/git/ignore)
├── tests/                  # Offline tests and guest environment checks
└── scripts/
    ├── test-bootstrap.sh   # Run the working tree in a disposable Tart clone
    ├── test-proxy.py       # Optional proxy access for that clone
    ├── neovim.py           # Nightly install, checks, upgrade and rollback
    ├── neovim-plugins.lua  # Headless lazy.nvim operations and startup checks
    ├── neovim-checks.lua   # Plugin checks shared by updates and the Neovim test
    ├── test-neovim.py      # Test the first start of Neovim in temporary directories
    ├── install-node-tools.sh # Installs global TypeScript/Neovim tooling via npm
    ├── install-helpers.sh  # Installer downloads and ~/.zshrc loader repair
    ├── install-sdkman.sh   # Sets up SDKMAN, Java, Maven and sbt with Bash 4+
    ├── symlink.sh          # Links files from config/ into $HOME, backing up existing ones
    └── macos-defaults.sh   # macOS `defaults write` tweaks (Dock, etc.)
```

## Customization

### Add a package

Edit `Brewfile` and re-run `brew bundle` (or `bash bootstrap.sh`):

```ruby
brew "ripgrep"
cask "visual-studio-code"
```

For Mac App Store apps, keep each entry on one line in the format
`mas "Xcode", id: 497799835`. The bootstrap reads these entries automatically
and uses their numeric IDs in `HOMEBREW_BUNDLE_MAS_SKIP` for the current run.

Node.js and NVM are intentionally not listed in the `Brewfile`. NVM is pinned
in `bootstrap.sh`, while `nvm install --lts` installs the latest LTS Node.js
and assigns the `lts/*` release line to the `default` alias.

The bootstrap also runs `scripts/install-node-tools.sh`, which installs the
latest versions of `@vtsls/language-server`, `typescript`,
`vscode-langservers-extracted`, `@fsouza/prettierd`, and `prettier` globally.
Projects should still pin TypeScript, ESLint, and Prettier in their own
`devDependencies` so project-specific versions and configuration take priority.

### Add a config file

1. Drop the file into `config/` (e.g. `config/.config/foo/config`).
2. Add its name to the `FILES` array in `scripts/symlink.sh`:
   ```bash
   FILES=(
     ".config/git/ignore"
     ".config/foo/config"
   )
   ```
3. Re-run `bash bootstrap.sh` or `bash scripts/symlink.sh`.

Whole directories (e.g. `.config/nvim`, `.config/tmux`) go in the `DIRS` array instead.

Missing parent directories (e.g. `~/.config/git`) are created automatically.
Existing files, directories and links to other places are moved to the first unused name among `<file>.bak`, `<file>.bak.1`, and so on, so neither local changes nor older backups are lost.

### Machine-local settings

Keep machine-specific settings and secrets out of the repo:

- **Zsh**: put them in `~/.zshrc` below the `source` line, or in
  `~/.zshrc.local`, which `config/.zshrc` sources last if it exists. Installers
  that append to `~/.zshrc` write to that local file, not into the repo.
  `bootstrap.sh` also adds the NVM and SDKMAN loaders there, because
  `config/.zshrc` does not load them. If lines are lost, run
  `bash bootstrap.sh` to restore them without reinstalling either tool. It adds
  only the missing ones of these lines, and leaves any other loader that works
  alone, including one in `~/.zshrc.local`:

  ```zsh
  export NVM_DIR="$HOME/.nvm"
  [ -s "$HOME/.nvm/nvm.sh" ] && \. "$HOME/.nvm/nvm.sh"
  [ -s "$NVM_DIR/bash_completion" ] && \. "$NVM_DIR/bash_completion"

  export SDKMAN_DIR="$HOME/.sdkman"
  [[ -s "$HOME/.sdkman/bin/sdkman-init.sh" ]] && source "$HOME/.sdkman/bin/sdkman-init.sh"
  ```
- **Git**: put them in `~/.gitconfig` itself (e.g. a work `user.email` or a
  managed `core.hooksPath`). That file only `[include]`s `config/.gitconfig`,
  so `git config --global` and tools that call it write there, not into the repo.

If a `~/.zshrc` or `~/.gitconfig` already exists without loading the repo copy,
the script adds the reference at the top. Your settings follow it and win over
the repo's. If the file is a symlink to somewhere else, its content is copied to
a local file and the link is kept as a backup.

If you move the checkout, run `bash scripts/symlink.sh` from its new place. It
updates the reference that it wrote before, and leaves references that you
wrote yourself alone.

An existing `~/.zshrc` that loads Oh My Zsh itself keeps working, but loads it
twice. Remove its own Oh My Zsh lines to start faster.

### Ghostty

`config/.config/ghostty/config.ghostty` sets the font and a theme that matches
Neovim. Press `cmd+shift+,` in Ghostty to reload it. Put settings for one Mac in
`~/Library/Application Support/com.mitchellh.ghostty/config.ghostty`, which
Ghostty loads later. To replace the font there, put `font-family = ""` before your
own `font-family` line; otherwise Ghostty only adds yours as a fallback. Check the
result with `ghostty +validate-config`. It does not report a missing font.

### Tweak macOS defaults

Edit `scripts/macos-defaults.sh` and run it directly:

```bash
bash scripts/macos-defaults.sh
```

## Re-running

The bootstrap script is safe to re-run — it will:

- Skip Xcode CLT / Homebrew / Oh My Zsh if already installed, and skip `rustup default stable` once a Rust toolchain is active.
- Let `brew bundle` reconcile any new entries in the `Brewfile`. If some entries fail (e.g. a cask download), the remaining steps still run, and the script lists the missing entries and exits with a nonzero status.
- Keep the managed Neovim version on re-runs. Use `nvim-update` to upgrade.
- Keep NVM at the pinned version, update the `default` alias to the latest LTS Node.js, and update global Node.js editor tools.
- Keep existing SDKMAN defaults for Java, Maven, and sbt. Install only missing defaults and leave other installed versions in place. If an older JDK prevents sbt from starting, use `sdk list java` to find the recommended identifier, then run `sdk install java` and `sdk default java <identifier>`.
- Skip symlinks that already lead to the correct target, and leave `~/.zshrc` / `~/.gitconfig` alone if they already load the repo copies. A commented-out reference does not count.
- Restore missing NVM or SDKMAN loader lines in `~/.zshrc`. Working lines are not added again.

## License

MIT
