#!/usr/bin/env bash
# bootstrap.sh - Entry point for setting up a new machine
# Usage: bash -c "$(curl -fsSL https://raw.githubusercontent.com/CharlieStras/dotfiles/main/bootstrap.sh)"
# Or after cloning: cd dotfiles && bash bootstrap.sh

set -eo pipefail

DOTFILES_REPO="https://github.com/CharlieStras/dotfiles.git"

# BASH_SOURCE is empty under `bash -c "$(curl ...)"`; fall back to ~/dotfiles
if [[ -n "${BASH_SOURCE[0]:-}" && -f "$(dirname "${BASH_SOURCE[0]}")/Brewfile" ]]; then
  DOTFILES_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
else
  DOTFILES_DIR="$HOME/dotfiles"
fi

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

# ── 3. Homebrew ───────────────────────────────────────────────────────────────
# Put an existing brew on PATH first: /opt/homebrew is not on the default PATH,
# so `command -v brew` alone would re-run the installer on Apple Silicon
load_brew() {
  local brew_bin
  for brew_bin in /opt/homebrew/bin/brew /usr/local/bin/brew; do
    if [[ -x "$brew_bin" ]]; then
      eval "$("$brew_bin" shellenv)"
      return 0
    fi
  done
  return 1
}

if ! load_brew; then
  echo "→ Installing Homebrew..."
  /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
  load_brew || { echo "✗ Homebrew installed but brew was not found."; exit 1; }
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
BREW_BUNDLE_FAILED=0
if ! HOMEBREW_BUNDLE_MAS_SKIP="$MAS_SKIP" brew bundle --file="$DOTFILES_DIR/Brewfile"; then
  BREW_BUNDLE_FAILED=1
  echo "⚠ Some Brewfile entries failed; continuing. Re-run \`brew bundle\` later."
fi

# ── 4. Rust ──────────────────────────────────────────────────────────────────
# blink.cmp builds its fuzzy matcher with cargo. Homebrew's rustup is keg-only,
# so config/.zshrc puts its bin (the cargo/rustc proxies) on PATH
RUSTUP_BIN="$(brew --prefix)/opt/rustup/bin"
if [[ -x "$RUSTUP_BIN/rustup" ]]; then
  export PATH="$PATH:$RUSTUP_BIN"
  if ! rustup show active-toolchain &>/dev/null; then
    echo "→ Installing the stable Rust toolchain..."
    rustup default stable
  fi
else
  echo "⚠ rustup not found; blink.cmp falls back to its Lua fuzzy matcher."
fi

# ── 5. Build NeoVim ──────────────────────────────────────────────────────────
# Installs into ~/.local (on PATH via .zshrc), so no sudo is needed.
# Skipped once installed; run with NVIM_UPDATE=1 to rebuild from NVIM_REF.
NVIM_REF="nightly" # or a release tag like "v0.12.6"
NVIM_SRC="$HOME/Projects/neovim"
NVIM_PREFIX="$HOME/.local"

if [[ ! -x "$NVIM_PREFIX/bin/nvim" || "${NVIM_UPDATE:-}" == 1 ]]; then
  echo "→ Building NeoVim (${NVIM_REF})..."
  if [[ ! -d "$NVIM_SRC/.git" ]]; then
    mkdir -p "$(dirname "$NVIM_SRC")"
    git clone https://github.com/neovim/neovim "$NVIM_SRC"
  fi
  # nightly/stable are moving tags, so force-update them
  git -C "$NVIM_SRC" fetch --tags --force
  git -C "$NVIM_SRC" checkout --detach "$NVIM_REF"
  make -C "$NVIM_SRC" distclean
  make -C "$NVIM_SRC" CMAKE_BUILD_TYPE=RelWithDebInfo CMAKE_INSTALL_PREFIX="$NVIM_PREFIX"
  make -C "$NVIM_SRC" install
else
  echo "→ NeoVim already installed in $NVIM_PREFIX (set NVIM_UPDATE=1 to rebuild)."
fi

# ── 6. Sync config files ─────────────────────────────────────────────────────
# Before Oh My Zsh, so --keep-zshrc keeps this ~/.zshrc instead of writing its
# template (which symlink.sh would then move to ~/.zshrc.bak), and before
# NVM/SDKMAN, so their installers append to the final local ~/.zshrc
echo "→ Syncing config files..."
bash "$DOTFILES_DIR/scripts/symlink.sh"

# ── 7. Oh My Zsh ─────────────────────────────────────────────────────────────
# --keep-zshrc: keep the ~/.zshrc written by symlink.sh in the previous step
if [[ ! -d "$HOME/.oh-my-zsh" ]]; then
  echo "→ Installing Oh My Zsh..."
  sh -c "$(curl -fsSL https://raw.githubusercontent.com/ohmyzsh/ohmyzsh/master/tools/install.sh)" "" --unattended --keep-zshrc
fi

# ── 8. NVM + Node.js ─────────────────────────────────────────────────────────
NVM_VERSION="v0.40.4"
export NVM_DIR="$HOME/.nvm"

CURRENT_NVM_VERSION=""
if [[ -s "$NVM_DIR/nvm.sh" ]]; then
  source "$NVM_DIR/nvm.sh"
  CURRENT_NVM_VERSION="v$(nvm --version)"
fi

# The installer appends its loader to ~/.zshrc unless one is already there
if [[ "$CURRENT_NVM_VERSION" != "$NVM_VERSION" ]]; then
  echo "→ Installing NVM ${NVM_VERSION}..."
  PROFILE="$HOME/.zshrc" NVM_DIR="$NVM_DIR" bash -c \
    "$(curl -fsSL "https://raw.githubusercontent.com/nvm-sh/nvm/${NVM_VERSION}/install.sh")"
  source "$NVM_DIR/nvm.sh"
fi

echo "→ Installing the latest LTS Node.js..."
nvm install --lts
nvm alias default "lts/*"
nvm use default
echo "→ Node.js $(node --version) installed via NVM."

echo "→ Installing Node.js tools..."
bash "$DOTFILES_DIR/scripts/install-node-tools.sh"

# ── 9. SDKMAN + Java + Maven + Sbt ───────────────────────────────────────────
export SDKMAN_DIR="$HOME/.sdkman"

# On first install, the installer appends its loader to ~/.zshrc and ~/.bash_profile
if [[ ! -s "$SDKMAN_DIR/bin/sdkman-init.sh" ]]; then
  echo "→ Installing SDKMAN..."
  curl -fsSL "https://get.sdkman.io" | bash
fi

# Source SDKMAN so sdk command is available in this session
source "$SDKMAN_DIR/bin/sdkman-init.sh"
# Set after sourcing init, which loads etc/config (sdkman_auto_answer=false)
sdkman_auto_answer=true

# Return 0 if any installed version of candidate $1 matches glob $2 (default: any)
sdk_has() {
  local matches=("$SDKMAN_DIR/candidates/$1/"${2:-*})
  [[ -d "${matches[0]}" ]]
}

if sdk_has java "8.*-kona"; then
  echo "→ Tencent Kona JDK 8 already installed."
else
  KONA_JAVA_VERSION="$(sdk list java | awk -F'|' '$NF ~ /^ *8\..*-kona *$/ { gsub(/ /, "", $NF); print $NF; exit }')"
  if [[ -z "$KONA_JAVA_VERSION" ]]; then
    echo "✗ Could not resolve Tencent Kona JDK 8 version from SDKMAN. Skipping Java install."
  else
    echo "→ Installing Tencent Kona JDK 8 (${KONA_JAVA_VERSION})..."
    sdk install java "${KONA_JAVA_VERSION}"
  fi
fi

if ! sdk_has maven; then
  echo "→ Installing Maven..."
  sdk install maven
fi

if ! sdk_has sbt; then
  echo "→ Installing Sbt..."
  sdk install sbt
fi

# Loaders live in the local ~/.zshrc, not in config/.zshrc; warn if one is missing
for loader in "/nvm.sh:NVM" "sdkman-init.sh:SDKMAN"; do
  if ! grep -Fq "${loader%%:*}" "$HOME/.zshrc"; then
    echo "⚠ ~/.zshrc does not load ${loader##*:}; add its loader snippet manually."
  fi
done

# ── 10. macOS system preferences ─────────────────────────────────────────────
read -p "Apply macOS system preferences? (y/N) " -n 1 -r || REPLY=n
echo
if [[ $REPLY =~ ^[Yy]$ ]]; then
  bash "$DOTFILES_DIR/scripts/macos-defaults.sh"
fi

if [[ "$BREW_BUNDLE_FAILED" == 1 ]]; then
  echo "⚠ brew bundle reported failures; run \`brew bundle check --verbose --file=$DOTFILES_DIR/Brewfile\` to see what is missing."
fi

echo ""
echo "✅ Setup complete! It's recommended to restart your terminal."

