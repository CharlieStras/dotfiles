#!/usr/bin/env bash
# Run from the host. Never mount the checkout, credentials or host home in the VM.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."
command -v tart >/dev/null || { echo "Install Tart first." >&2; exit 1; }
base=macos-base
name="dotfiles-test-$(uuidgen | tr '[:upper:]' '[:lower:]')"
tmp="${TMPDIR:-/tmp}"
logs="$(mktemp -d "${tmp%/}/dotfiles-test.XXXXXXXX")"
echo "VM: $name"
echo "Logs: $logs"

# Use the working tree, including new non-ignored files and excluding deletions.
# Stream the archive over RPC so no shared folders remain during installation.
snapshot() {
  git ls-files -co --exclude-standard -z -- bootstrap.sh Brewfile config scripts tests |
    while IFS= read -r -d '' file; do
      if [[ -f "$file" || -L "$file" ]]; then
        printf '%s\0' "$file"
      fi
    done | COPYFILE_DISABLE=1 tar -cf - --null -T -
}

cleanup() {
  local rc=$?
  trap - EXIT
  if [[ -n "${pid:-}" ]]; then
    if kill -0 "$pid" 2>/dev/null; then
      tart stop "$name" --timeout 90 || rc=1
    fi
    wait "$pid" || rc=1
  fi
  if (( rc == 0 )); then
    tart delete "$name" || exit 1
    echo "PASS: removed $name"
  else
    echo "FAIL: retained $name. Inspect with: tart run $name" >&2
  fi
  echo "Logs: $logs"
  exit "$rc"
}

# Bound remote calls. The EXIT trap stops the VM even if a remote process hangs.
run_guest() {
  local seconds=$1
  shift
  /usr/bin/perl -e 'alarm shift; exec @ARGV or die $!' \
    "$seconds" tart exec "$name" "$@" </dev/null
}

# `tart exec -i` once failed to stream its input shortly after boot. Both callers
# are safe to repeat. Never retry the bootstrap or its checks.
retry() {
  local attempt
  for attempt in 1 2 3; do
    "$@" && return 0
    echo "$1 failed (attempt $attempt/3)" >&2
    sleep 2
  done
  return 1
}

check_guest() {
  tart exec -i "$name" /bin/bash -s <<'GUEST'
set -eu
if [[ "$(sysctl -n hw.model)" != VirtualMac* || "$HOME" != /Users/tester ||
      "$(stat -f %Su /dev/console)" != tester ]]; then
  echo "Expected an automatically logged-in tester in a macOS VM" >&2
  exit 1
fi
if [[ ! -w /opt/homebrew || -n "$(ls -A /opt/homebrew)" ]]; then
  echo "The template needs an empty, writable /opt/homebrew" >&2
  exit 1
fi
sw_vers
xcode-select -p
mkdir -p "$HOME/dotfiles"
GUEST
}

copy_snapshot() {
  snapshot | tart exec -i "$name" /usr/bin/tar -xf - -C /Users/tester/dotfiles
}

fail() {
  echo "FAIL: $1" | tee -a "$logs/result.log" >&2
  exit 1
}

# Checksums of the local config, backups and active tool versions in the guest.
guest_state() {
  run_guest 60 /bin/bash -c '
    set -e
    cd "$HOME"
    cksum .zshrc .gitconfig | sed "s| \.| $HOME/.|"
    # Only where symlink.sh writes. Scanning all of $HOME hits privacy prompts.
    find .zshrc.bak .gitconfig.bak .config -maxdepth 2 -name "*.bak" 2>/dev/null | sort
    readlink .local/opt/neovim/current .sdkman/candidates/{java,maven,sbt}/current
    ls -d .nvm/versions/node/* .rustup/toolchains/*
    cat .nvm/alias/default
    cd dotfiles
    find config -type f -exec cksum {} + | sort -k 3
  '
}

# Run bootstrap.sh, then check the environment in a new login shell.
run_stage() {
  local stage=$1 bootstrap_rc=0 verify_rc=0
  echo "=== $stage run"
  run_guest 3600 /bin/bash -c '
    cd "$HOME/dotfiles" || exit 1
    export NONINTERACTIVE=1 HOMEBREW_NO_SUDO=1 HOMEBREW_NO_ANALYTICS=1
    exec /bin/bash bootstrap.sh
  ' 2>&1 | tee "$logs/bootstrap-$stage.log" || bootstrap_rc=$?

  # Always check the real login shell, even after an incomplete installation.
  run_guest 300 /bin/zsh -lic 'source "$HOME/dotfiles/tests/verify-bootstrap.zsh"' \
    2>&1 | tee "$logs/verify-$stage.log" || verify_rc=$?
  echo "$stage: bootstrap exit=$bootstrap_rc, verification exit=$verify_rc" | tee -a "$logs/result.log"
  if (( bootstrap_rc != 0 || verify_rc != 0 )) ||
     ! grep -Fxq 'PASS: environment verified' "$logs/verify-$stage.log"; then
    fail "$stage run"
  fi
}

# Parse the full run before booting so edits during a long install cannot alter it.
main() {
  tart clone "$base" "$name"
  trap cleanup EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
  tart run "$name" --no-graphics --no-audio --no-usb-accessories --no-clipboard \
    > "$logs/tart.log" 2>&1 &
  pid=$!
  started=$SECONDS
  until [[ "$(run_guest 10 /usr/bin/id -un 2>/dev/null || true)" == tester ]]; do
    if ! kill -0 "$pid" 2>/dev/null || (( SECONDS - started >= 180 )); then
      cat "$logs/tart.log" >&2
      echo "Guest Agent did not become ready as tester" >&2
      exit 1
    fi
    sleep 2
  done
  echo "Guest ready in $((SECONDS - started)) seconds"
  retry check_guest
  retry copy_snapshot

  run_stage first
  # A user's own line must survive the next run.
  run_guest 30 /bin/bash -c 'printf "\nexport DOTFILES_TEST_CUSTOM=1\n" >> "$HOME/.zshrc"'
  guest_state > "$logs/state-before.log"
  run_stage repeat
  guest_state > "$logs/state-after.log"
  diff -u "$logs/state-before.log" "$logs/state-after.log" ||
    fail "the second run changed local config or the installed toolchain"

  # Keep the components but lose the loaders.
  run_guest 30 /bin/rm /Users/tester/.zshrc
  run_stage restored
  guest_state > "$logs/state-restored.log"
  diff -u <(grep -v '/.zshrc$' "$logs/state-before.log") <(grep -v '/.zshrc$' "$logs/state-restored.log") ||
    fail "restoring ~/.zshrc changed other config or the installed toolchain"
  exit 0
}

main
