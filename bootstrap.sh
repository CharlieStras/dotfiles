#!/usr/bin/env bash
# bootstrap.sh - Entry point for setting up a new machine
# Usage after cloning: cd dotfiles && bash bootstrap.sh
# Or paste this block, also in README.md, into Zsh or Bash:
#
#   (
#     set -e
#     dir="$(mktemp -d "${TMPDIR:-/tmp}/dotfiles.XXXXXX")"
#     trap 'rm -rf "$dir"' EXIT
#     trap 'exit 129' HUP
#     trap 'exit 130' INT
#     trap 'exit 143' TERM
#     curl -fsSL https://raw.githubusercontent.com/CharlieStras/dotfiles/main/bootstrap.sh -o "$dir/bootstrap.sh"
#     if [[ "$(head -n 1 "$dir/bootstrap.sh")" != '#!'*bash ]]; then
#       echo "The download is empty or not a Bash script. Nothing was run." >&2
#       exit 1
#     fi
#     bash "$dir/bootstrap.sh"
#   )

set -eo pipefail

DOTFILES_REPO="https://github.com/CharlieStras/dotfiles.git"

# A downloaded copy has no Brewfile next to it; fall back to ~/dotfiles
if [[ -n "${BASH_SOURCE[0]:-}" && -f "$(dirname "${BASH_SOURCE[0]}")/Brewfile" ]]; then
  DOTFILES_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
else
  DOTFILES_DIR="$HOME/dotfiles"
fi

# Independent steps record a failure and let the rest continue. The exit status
# and the success message depend on this list.
FAILURES=()
BREW_BUNDLE_FAILED=0

record_failure() {
  FAILURES+=("$1")
  echo "✗ $1" >&2
}

finish() {
  trap - EXIT
  echo ""
  if (( ${#FAILURES[@]} == 0 )); then
    echo "✅ Setup complete! It's recommended to restart your terminal."
    exit 0
  fi
  echo "✗ Setup incomplete. Failed steps:" >&2
  printf '  • %s\n' "${FAILURES[@]}" >&2
  if [[ "$BREW_BUNDLE_FAILED" == 1 ]]; then
    echo "Brewfile entries still missing:" >&2
    HOMEBREW_BUNDLE_MAS_SKIP="$MAS_SKIP" HOMEBREW_NO_AUTO_UPDATE=1 \
      brew bundle check --verbose --no-upgrade --file="$DOTFILES_DIR/Brewfile" >&2 || true
  fi
  echo "Check the errors above and your network, then retry: bash \"$DOTFILES_DIR/bootstrap.sh\"" >&2
  echo "Finished steps are safe to repeat." >&2
  exit 1
}

# Report recorded failures even if `set -e` or a signal ends the script early
unexpected_exit() {
  record_failure "Setup stopped before it finished (exit status $1)"
  finish
}

echo "⚡ Starting setup..."

# ── 1. Xcode Command Line Tools ──────────────────────────────────────────────
if ! xcode-select -p &>/dev/null; then
  echo "→ Installing Xcode Command Line Tools..."
  xcode-select --install
  echo " Click \"Install\" in the popup, then re-run this script after it finishes."
  exit 0
fi

# ── 2. Clone dotfiles (in case the script is run directly via curl) ──────────
if [[ ! -f "$DOTFILES_DIR/Brewfile" ]]; then
  if [[ -e "$DOTFILES_DIR" ]]; then
    echo "✗ $DOTFILES_DIR exists but is not this dotfiles repo. Move it away and re-run."
    exit 1
  fi
  echo "→ Cloning dotfiles repo..."
  git clone "$DOTFILES_REPO" "$DOTFILES_DIR"
fi

# A downloaded bootstrap.sh can differ from an existing checkout. Stop before
# scripts that don't fit change anything.
HELPERS_VERSION=""
if [[ -f "$DOTFILES_DIR/scripts/install-helpers.sh" ]]; then
  source "$DOTFILES_DIR/scripts/install-helpers.sh"
fi
if [[ "$HELPERS_VERSION" != 2 ]]; then
  echo "✗ $DOTFILES_DIR and this bootstrap.sh are incompatible versions." >&2
  echo "  Update the checkout with 'git -C \"$DOTFILES_DIR\" pull', or run its own bootstrap.sh." >&2
  exit 1
fi

# ── 3. Homebrew ───────────────────────────────────────────────────────────────
# Put an existing brew on PATH first: /opt/homebrew is not on the default PATH,
# so `command -v brew` alone would re-run the installer on Apple Silicon
# Return 1 if brew is not installed, 2 if it is installed but does not work
load_brew() {
  local brew_bin brew_env status=1
  for brew_bin in /opt/homebrew/bin/brew /usr/local/bin/brew; do
    if [[ -x "$brew_bin" ]]; then
      status=2
      # Not `eval "$(...)"`, which hides a failure. The output may be empty if
      # brew is already on PATH.
      if brew_env="$("$brew_bin" shellenv)"; then
        eval "$brew_env"
        if command -v brew >/dev/null; then
          return 0
        fi
      fi
    fi
  done
  return "$status"
}

trap 'unexpected_exit $?' EXIT
# Bash 3.2 reports status 0 to the EXIT trap after a signal, so set it here
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

BREW_STATUS=0
load_brew || BREW_STATUS=$?
if [[ "$BREW_STATUS" == 1 ]]; then
  echo "→ Installing Homebrew..."
  # The remaining steps need Homebrew, so stop here if it is unavailable
  if ! run_installer "Homebrew" "https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh" /bin/bash; then
    record_failure "Homebrew: installation failed"
    finish
  fi
  BREW_STATUS=0
  load_brew || BREW_STATUS=$?
  if [[ "$BREW_STATUS" == 1 ]]; then
    record_failure "Homebrew: the installer finished, but brew was not found"
    finish
  fi
fi
if [[ "$BREW_STATUS" != 0 ]]; then
  record_failure "Homebrew: brew is installed, but 'brew shellenv' failed; run 'brew doctor'"
  finish
fi

# Only macOS handles Apple Account credentials. Never ask for them here.
confirm_app_store_install() {
  local choice
  [[ -t 0 ]] || return 1
  echo "  1) Already signed in, continue"
  echo "  2) Open the App Store to sign in"
  echo "  3) Skip App Store apps for this run"
  while read -r -p "Select an option [1/2/3, default 3]: " choice; do
    case "$choice" in
      1) return 0 ;;
      2)
        if ! open -a "App Store"; then
          echo "⚠ Could not open the App Store."
          return 1
        fi
        read -r -p "Sign in to the App Store, then press Enter here (s to skip): " choice || return 1
        [[ -z "$choice" ]] && return 0
        return 1
        ;;
      3|"") return 1 ;;
      *) echo "Please enter 1, 2 or 3." ;;
    esac
  done
  return 1
}

prepare_app_store() {
  local line name id installed_ids="" pending_ids=""
  local pending_names=()
  # Match the single-line mas "App Name", id: 123 syntax used by brew bundle dump.
  local pattern="^[[:space:]]*mas[[:space:]]+[\"'](.+)[\"'][[:space:]]*,[[:space:]]*id:[[:space:]]*([0-9]+)"

  if command -v mas &>/dev/null; then
    installed_ids="$(mas list | awk '{print $1}')" || installed_ids=""
  fi
  while IFS= read -r line || [[ -n "$line" ]]; do
    [[ "$line" =~ $pattern ]] || continue
    name="${BASH_REMATCH[1]}"
    id="${BASH_REMATCH[2]}"
    [[ " $MAS_SKIP " == *" $id "* || " $MAS_SKIP " == *" $name "* ]] && continue

    # mas may not be installed yet. Check standard app locations as well.
    if grep -Fxq "$id" <<< "$installed_ids" ||
       [[ -d "/Applications/$name.app" || -d "$HOME/Applications/$name.app" ]]; then
      MAS_SKIP="${MAS_SKIP:+$MAS_SKIP }$id"
    else
      pending_ids="${pending_ids:+$pending_ids }$id"
      pending_names+=("$name")
    fi
  done < "$DOTFILES_DIR/Brewfile"

  [[ -n "$pending_ids" ]] || return 0
  echo "→ These apps require Mac App Store sign-in:"
  printf '  • %s\n' "${pending_names[@]}"
  if ! confirm_app_store_install; then
    MAS_SKIP="${MAS_SKIP:+$MAS_SKIP }$pending_ids"
    echo "→ Skipping App Store apps. Run bash bootstrap.sh again to install them later."
  fi
}

MAS_SKIP="${HOMEBREW_BUNDLE_MAS_SKIP:-}"
prepare_app_store
echo "→ Installing packages from Brewfile..."
# brew bundle tries every entry and only then exits non-zero; most later steps
# don't depend on every package, so report failures at the end instead of aborting
if ! HOMEBREW_BUNDLE_MAS_SKIP="$MAS_SKIP" brew bundle --file="$DOTFILES_DIR/Brewfile"; then
  BREW_BUNDLE_FAILED=1
  record_failure "Homebrew packages: brew bundle could not install every Brewfile entry"
fi

# ── 4. Rust ──────────────────────────────────────────────────────────────────
# blink.cmp builds its fuzzy matcher with cargo. Homebrew's rustup is keg-only,
# so config/.zshrc puts its bin (the cargo/rustc proxies) on PATH
BREW_PREFIX="$(brew --prefix)" || BREW_PREFIX=""
RUSTUP_BIN="$BREW_PREFIX/opt/rustup/bin"
if [[ ! -d "$BREW_PREFIX" ]]; then
  record_failure "Rust: skipped because 'brew --prefix' did not return the Homebrew directory"
elif [[ -x "$RUSTUP_BIN/rustup" ]]; then
  export PATH="$PATH:$RUSTUP_BIN"
  if ! rustup show active-toolchain &>/dev/null; then
    echo "→ Installing the stable Rust toolchain..."
    rustup default stable || record_failure "Rust: could not install the stable toolchain"
  fi
else
  echo "⚠ rustup not found; blink.cmp falls back to its Lua fuzzy matcher."
fi

# ── 5. Install the official Neovim nightly and maintenance commands ──────────
"$DOTFILES_DIR/scripts/neovim.py" install || record_failure "Neovim: nightly installation failed"

# ── 6. Sync config files ─────────────────────────────────────────────────────
# Before Oh My Zsh, so --keep-zshrc keeps this ~/.zshrc instead of writing its
# template (which symlink.sh would then load on top of the repo copy), and before
# NVM/SDKMAN, so their loaders are added to the final local ~/.zshrc
echo "→ Syncing config files..."
if ! bash "$DOTFILES_DIR/scripts/symlink.sh"; then
  record_failure "Config files: sync failed; the shell tools were not installed"
  finish
fi

# ── 7. Oh My Zsh ─────────────────────────────────────────────────────────────
# --keep-zshrc: keep the ~/.zshrc written by symlink.sh in the previous step
OMZ_DIR="$HOME/.oh-my-zsh"
if [[ ! -s "$OMZ_DIR/oh-my-zsh.sh" ]]; then
  echo "→ Installing Oh My Zsh..."
  if [[ -e "$OMZ_DIR" ]]; then
    # The installer refuses to replace an existing directory
    record_failure "Oh My Zsh: $OMZ_DIR is incomplete; move it away before retrying"
  elif ! run_installer "Oh My Zsh" "https://raw.githubusercontent.com/ohmyzsh/ohmyzsh/master/tools/install.sh" \
    sh --unattended --keep-zshrc; then
    record_failure "Oh My Zsh: installation failed"
  elif [[ ! -s "$OMZ_DIR/oh-my-zsh.sh" ]]; then
    record_failure "Oh My Zsh: the installer finished, but $OMZ_DIR/oh-my-zsh.sh is missing"
  fi
fi

# ── 8. NVM + Node.js ─────────────────────────────────────────────────────────
NVM_VERSION="v0.40.4"
export NVM_DIR="$HOME/.nvm"

current_nvm_version() {
  [[ -s "$NVM_DIR/nvm.sh" ]] || return 0
  source "$NVM_DIR/nvm.sh"
  echo "v$(nvm --version)"
}

# Called in a condition, where `set -e` is off: return every failure explicitly
install_node() {
  if [[ "$(current_nvm_version)" != "$NVM_VERSION" ]]; then
    echo "→ Installing NVM ${NVM_VERSION}..."
    # Keep the installer away from ~/.zshrc: it can repeat lines or join one to an
    # unfinished last line. ensure_loader adds what is missing.
    PROFILE=/dev/null run_installer "NVM" \
      "https://raw.githubusercontent.com/nvm-sh/nvm/${NVM_VERSION}/install.sh" bash || return 1
    if [[ "$(current_nvm_version)" != "$NVM_VERSION" ]]; then
      echo "✗ The NVM installer finished, but NVM $NVM_VERSION is not in $NVM_DIR." >&2
      return 1
    fi
  fi
  source "$NVM_DIR/nvm.sh"

  echo "→ Installing the latest LTS Node.js..."
  nvm install --lts || return 1
  nvm alias default "lts/*" || return 1
  nvm use default || return 1
  echo "→ Node.js $(node --version) installed via NVM."

  echo "→ Installing Node.js tools..."
  bash "$DOTFILES_DIR/scripts/install-node-tools.sh"
}

install_node || record_failure "Node.js: NVM, Node.js or its global tools could not be installed"

# ── 9. SDKMAN + Java + Maven + Sbt ───────────────────────────────────────────
# A bootstrap started by /bin/bash still runs under Bash 3.2. Start a fresh
# Bash from PATH for both the installer and SDKMAN's shell functions.
bash "$DOTFILES_DIR/scripts/install-sdkman.sh" ||
  record_failure "SDKMAN: SDKMAN, Java, Maven or sbt could not be installed"

# Add the loaders to the local ~/.zshrc, after a new install or when lines are
# lost. Keep them out of config/.zshrc.
# shellcheck disable=SC2016
if [[ -s "$NVM_DIR/nvm.sh" ]]; then
  if ! ensure_loader "NVM" nvm NVM_DIR "$NVM_DIR" '[ -s "$HOME/.nvm/nvm.sh" ] && \. "$HOME/.nvm/nvm.sh"' \
    "^\\[ -s .*$NVM_COMPLETION_PATH"; then
    record_failure "NVM: could not load it from ~/.zshrc"
  elif ! ensure_nvm_completion; then
    record_failure "NVM: could not add its completion to ~/.zshrc"
  fi
fi
# shellcheck disable=SC2016
if [[ -s "$HOME/.sdkman/bin/sdkman-init.sh" ]]; then
  ensure_loader "SDKMAN" sdk SDKMAN_DIR "$HOME/.sdkman" \
    '[[ -s "$HOME/.sdkman/bin/sdkman-init.sh" ]] && source "$HOME/.sdkman/bin/sdkman-init.sh"' ||
    record_failure "SDKMAN: could not load it from ~/.zshrc"
fi

# ── 10. macOS system preferences ─────────────────────────────────────────────
read -p "Apply macOS system preferences? (y/N) " -n 1 -r || REPLY=n
echo
if [[ $REPLY =~ ^[Yy]$ ]]; then
  bash "$DOTFILES_DIR/scripts/macos-defaults.sh" || record_failure "macOS preferences: could not apply them"
fi

# With no failure so far, confirm that a new terminal finds the toolchain
if (( ${#FAILURES[@]} == 0 )); then
  MISSING_COMMANDS="$(missing_in_new_zsh nvm node sdk java mvn sbt)"
  if [[ -n "$MISSING_COMMANDS" ]]; then
    record_failure "Shell: a new Zsh cannot find ${MISSING_COMMANDS//$'\n'/, }"
  fi
fi

finish
