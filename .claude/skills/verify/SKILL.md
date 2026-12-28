---
name: verify
description: Verify changes to this dotfiles repo by running them in isolation and observing the result. Use before committing changes to bootstrap.sh, scripts/, config/ or Brewfile, and whenever asked to verify, test or confirm that a change works. Has a quick offline tier and a full macOS VM tier.
---

# Verify dotfiles changes

Confirm the behaviour that changed, not only that the tests pass. Read the diff
first and name the result you expect to see.

## Never run on this Mac

These change the real machine. Run them only through the tests below:

- `bootstrap.sh`
- `scripts/symlink.sh`, `scripts/macos-defaults.sh`, `scripts/install-*.sh`
- `scripts/neovim.py` or `nvim-update` / `nvim-rollback`
- `brew bundle` without `check`

## Quick tier: before every commit

Run from the repo root. The tests use a temporary `HOME` and mock commands.
`test_bootstrap.py` also blocks the network and outside writes with a sandbox.

1. Syntax, always:

   ```bash
   rc=0
   for f in bootstrap.sh scripts/*.sh; do /bin/bash -n "$f" || rc=1; done
   for f in config/.zshrc tests/*.zsh; do zsh -n "$f" || rc=1; done
   (exit "$rc")
   ```

   Use `/bin/bash`: a fresh Mac runs `bootstrap.sh` with Bash 3.2.

2. Tests, by changed file. Run both when unsure, in parallel if possible:

   | Changed | Run |
   | --- | --- |
   | `bootstrap.sh`, `scripts/*.sh`, `config/.zshrc`, `config/.gitconfig`, `tests/test_bootstrap.py` | `/usr/bin/python3 -B tests/test_bootstrap.py` |
   | `scripts/neovim.py`, `lua/config/lazy.lua`, `tests/test_neovim.py` | `/usr/bin/python3 -B tests/test_neovim.py` |
   | `scripts/test-neovim.py`, `tests/verify-neovim.lua`, `tests/test_verify_neovim.py` | `/usr/bin/python3 -B tests/test_verify_neovim.py` |
   | `scripts/test-proxy.py`, `tests/test_proxy.py` | `/usr/bin/python3 -B tests/test_proxy.py` |

   Run one test with `/usr/bin/python3 -B tests/test_bootstrap.py Bootstrap.<test_name>`.
   The bootstrap tests need Homebrew Bash. The suite normally takes under a
   minute; a test that reaches its 120-second timeout is a hang to investigate,
   not a slow machine.

3. If no test covers the changed behaviour, add one that fails without the
   change. The mocks replace `brew`, `curl`, `neovim.py`,
   `install-node-tools.sh` and `macos-defaults.sh`, so the quick tier says
   nothing about whether the real versions work. It also does not load the
   tmux, Ghostty or global gitignore config; report those as not covered.

## Neovim tier: a real first start in temporary directories

After a change in `config/.config/nvim`, `scripts/neovim-*.lua`,
`scripts/test-neovim.py` or `tests/verify-neovim.lua`, run
`/usr/bin/python3 -B scripts/test-neovim.py`. It downloads and builds all plugins
and parsers in a temporary home, which takes one to four minutes, and leaves the
Neovim data of this Mac alone. Never pass `--in-place` or `--recheck` here; they
are for the VM. A `network` failure says nothing about the change: run it again.

## Full tier: a real install in a VM

`bash scripts/test-bootstrap.sh` clones the `macos-base` Tart VM and copies in
the working tree, including uncommitted files. It runs the real bootstrap five
times (first install, repeat, with `~/.zshrc` deleted, with custom and partial
config, and a final repeat) and checks a new login shell after each run. After the
first run it also runs the Neovim test with the real home directory.

Recommend it when a change affects what gets installed or how: `Brewfile`,
installer URLs or versions, step order, loaders, or a script the quick tier
mocks. Ask before starting it, unless the user already requested it. It
downloads a lot, needs tens of GB of disk, and each run may take up to an hour.

1. Run `tart list` first. If a `dotfiles-test-*` VM is running, another test is
   in progress: do not start a second one, and do not stop it.
2. Run the script in the background. If GitHub answers with HTTP 503, set
   `DOTFILES_TEST_PROXY=http://127.0.0.1:<port>` to use a proxy of this Mac.
3. Read `result.log` in the printed `Logs:` directory, then `bootstrap-*.log`,
   `verify-*.log` and `neovim-*.log` for the stage that failed.
4. A failed run keeps its VM for inspection. Report its name. Never delete a VM
   without asking, including ones left by earlier runs.

The VM skips App Store apps and macOS preferences. No tier covers those.

## Report

- List each command that ran and its result. Quote the output of any failure.
- Say whether a failure comes from this change or was there before. Check with
  `DOTFILES_TEST_SOURCE=<clean checkout>` for the bootstrap tests, rather than
  stashing the user's work.
- If the full tier was relevant but did not run, say "not verified in a VM".
- Never report an unrun or timed-out check as passed.

Edit this file only when a step here is wrong or missing.
