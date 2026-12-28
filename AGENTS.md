# Repository Guidelines

## Project Overview
Personal macOS dotfiles repository. A single `bootstrap.sh` installs Xcode
Command Line Tools, Homebrew, runs `brew bundle` against the `Brewfile`, sets
up the stable Rust toolchain via `rustup`, installs the official Neovim nightly, links
files in `config/` into `$HOME` via `scripts/symlink.sh`, installs Oh My Zsh,
installs NVM with LTS Node.js and SDKMAN with
its recommended JDK, Maven, and sbt, and optionally applies macOS defaults via
`scripts/macos-defaults.sh`.

`symlink.sh` symlinks everything except `.zshrc` and `.gitconfig`: those are
local files that `source` / `[include]` the repo copies, so installer appends
and `git config --global` writes (work email, managed `core.hooksPath`, ...)
never land in the repo.

NVM and SDKMAN loaders live in the local `~/.zshrc`, not in `config/.zshrc`.
`bootstrap.sh` turns off the installers' own profile edits and adds only the
missing loader lines when a new Zsh lacks `nvm` or `sdk`. Keep config sync
**before** the Oh My Zsh and NVM/SDKMAN steps in `bootstrap.sh`: otherwise Oh
My Zsh writes its template `~/.zshrc`, which `symlink.sh` keeps below the repo
reference, so the template overrides the repo's theme and plugins.

A downloaded `bootstrap.sh` can meet an older `~/dotfiles`. When it needs newer
scripts, raise `HELPERS_VERSION` in both `bootstrap.sh` and
`scripts/install-helpers.sh`, so it stops before changing anything.

## Project Structure
```
dotfiles/
├── bootstrap.sh            # Entry point
├── Brewfile                # Homebrew and Mac App Store packages
├── config/                 # Files linked into $HOME (incl. .config/git/ignore)
├── scripts/
│   ├── symlink.sh          # Links config/ into $HOME, unused *.bak name on conflict;
│   │                       #   makes ~/.zshrc, ~/.gitconfig load the repo
│   ├── install-helpers.sh  # Installer downloads, ~/.zshrc loader repair
│   ├── install-node-tools.sh # Global npm tools for Neovim and TypeScript
│   ├── install-sdkman.sh   # SDKMAN, Java, Maven and sbt (Bash 4+)
│   ├── neovim.py           # Install, check, update and roll back Neovim
│   ├── neovim-plugins.lua  # Headless lazy.nvim operations
│   ├── neovim-checks.lua   # Plugin checks shared by nvim-update and the Neovim test
│   ├── macos-defaults.sh   # macOS `defaults write` tweaks
│   ├── test-bootstrap.sh   # Real install in a disposable Tart VM
│   ├── test-neovim.py      # First start of Neovim, in temp dirs or in that VM
│   └── test-proxy.py       # Lets that VM use a proxy of this Mac (optional)
├── tests/
│   ├── test_bootstrap.py   # Offline bootstrap tests (sandbox, mock commands)
│   ├── test_neovim.py      # Offline tests for scripts/neovim.py
│   ├── test_proxy.py       # Offline tests for scripts/test-proxy.py
│   ├── test_verify_neovim.py # Offline tests for scripts/test-neovim.py
│   ├── verify-neovim.lua   # Runs inside Neovim for test-neovim.py
│   └── verify-bootstrap.zsh # Environment checks run inside the VM
├── .claude/skills/verify/  # Which checks to run before a commit or push
├── .githooks/
│   └── commit-msg          # Conventional Commits validator (enable per clone)
├── COMMIT_CONVENTION.md    # Full commit message spec
├── README.md
└── AGENTS.md               # This file
```

## Coding Style
- **Shell scripts**: `bash`, 2-space indentation, `set -e` (and `set -u` where
  safe), prefer `[[ ... ]]` over `[ ... ]`, quote all variable expansions.
- **Filenames**: kebab-case for scripts, leading-dot for dotfiles in `config/`.
- **Idempotency**: every installation/symlink step MUST be safe to re-run.
- **No secrets**: never commit API tokens, SSH keys, or machine-specific
  credentials. Put machine-local overrides outside the repo: `~/.zshrc` or
  `~/.zshrc.local` for zsh, `~/.gitconfig` itself for git. Never hardcode
  `/Users/<name>` paths in `config/`; use `$HOME`.

## Commit & Pull Request Guidelines

**All commits MUST follow [Conventional Commits 1.0.0](https://www.conventionalcommits.org/en/v1.0.0/).**
See [`COMMIT_CONVENTION.md`](./COMMIT_CONVENTION.md) for the full specification,
allowed types, scopes, breaking-change syntax, and examples.

Quick reference:

```
<type>(<scope>)!?: <description>

[optional body]

[optional footer(s)]
```

- Allowed types: `feat`, `fix`, `docs`, `style`, `refactor`, `perf`, `test`,
  `build`, `ci`, `chore`, `revert`.
- Typical scopes for this repo: `config/zsh`, `config/nvim`, `scripts`,
  `brewfile`, `bootstrap`, `git`, `readme`.
- Subject ≤ 100 chars, imperative mood, no trailing period.
- Split unrelated changes into separate commits.
- This is a personal repo: commit directly to `main` by default. Use a
  short-lived branch only for large or experimental work.
- Ask before pushing. New Macs download `bootstrap.sh` from `main`, so a push
  is a release.

### Enable the local commit-msg hook (one-time per clone)
```bash
git config core.hooksPath .githooks
```
After this, non-conforming commit messages are rejected locally.

## Security & Configuration Tips
- Review `Brewfile` diffs before merging — casks can auto-install apps with
  elevated privileges on first launch.
- `scripts/macos-defaults.sh` changes user-level system behaviour; read it
  before running.
- `scripts/symlink.sh` backs up existing targets as `*.bak`, `*.bak.1`, ... — do
  not commit those backups (already covered by `.gitignore`).
