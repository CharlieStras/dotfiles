# Sourced by scripts/test-bootstrap.sh in a fresh interactive login shell.
# Collect all failures rather than stopping at the first missing tool.
failures=0
check() {
  local label="$1"
  shift
  if "$@"; then
    echo "PASS: $label"
  else
    echo "FAIL: $label" >&2
    (( ++failures ))
  fi
}

cd "$HOME/dotfiles" || exit 1
check "Homebrew" brew --version
if (( $+commands[brew] )); then
  # Skip only the same App Store entries as the non-interactive bootstrap.
  mas_ids=$(awk -F 'id: *' '/^[[:space:]]*mas "/ {print $2}' Brewfile | tr '\n' ' ')
  check "Brewfile (excluding App Store)" env HOMEBREW_BUNDLE_MAS_SKIP="$mas_ids" \
    HOMEBREW_NO_AUTO_UPDATE=1 HOMEBREW_NO_ANALYTICS=1 brew bundle check --verbose --no-upgrade --file=Brewfile
fi
check "Homebrew Bash" test "$(command -v bash)" = /opt/homebrew/bin/bash
check "Rust stable" zsh -c 'rustup show active-toolchain | grep "^stable"'
check "cargo" cargo --version
check "Neovim nightly" zsh -c 'nvim --version | grep "^NVIM .*dev"'
for tool in nvim-check nvim-update nvim-rollback; do
  check "$tool" test -x "$HOME/.local/bin/$tool"
done
check "Neovim lockfile" cmp config/.config/nvim/lazy-lock.json "$HOME/.local/opt/neovim/current/lazy-lock.json"
for item in .config/git/ignore .config/ghostty .config/nvim .config/tmux; do
  check "$item" test "$(readlink "$HOME/$item")" = "$PWD/config/$item"
done
for item in .zshrc .gitconfig; do
  check "local $item" test ! -L "$HOME/$item"
  check "$item includes repo config" grep -Fq "$PWD/config/$item" "$HOME/$item"
done
# Look up the names without starting Ghostty: macOS asks before a downloaded app runs
# for the first time, and nobody can answer here. Read the font's name from its file,
# because macOS does not list a newly installed font at once on a new account.
ghostty_setting() { sed -n "s/^$1 = //p" "$HOME/.config/ghostty/config.ghostty"; }
check "Ghostty theme" test -f "/Applications/Ghostty.app/Contents/Resources/ghostty/themes/$(ghostty_setting theme)"
check "Ghostty font" test "$(ghostty_setting font-family)" = "$(osascript -l JavaScript -e '
  ObjC.import("AppKit")
  ObjC.import("CoreText")
  const file = $.NSHomeDirectory().js + "/Library/Fonts/JetBrainsMonoNerdFont-Regular.ttf"
  const fonts = $.CTFontManagerCreateFontDescriptorsFromURL($.NSURL.fileURLWithPath(file))
  ObjC.castRefToObject(fonts).objectAtIndex(0).objectForKey($.NSFontFamilyAttribute).js')"
for loader in nvm.sh sdkman-init.sh; do
  check "one $loader loader" test "$(grep -c "^[^#]*/$loader" "$HOME/.zshrc")" = 1
done
check "Oh My Zsh" command -v omz
check "NVM" nvm --version
check "Node.js LTS via NVM" node -e '
  console.log(process.version)
  if (!process.release.lts || !process.execPath.startsWith(process.env.HOME + "/.nvm/")) process.exit(1)
'
for tool in npm tsc prettierd prettier; do
  check "$tool" "$tool" --version
done
for tool in vtsls vscode-json-language-server; do
  check "$tool" command -v "$tool"
done
check "SDKMAN" command -v sdk
for candidate in java maven sbt; do
  check "$candidate default" test -d "$HOME/.sdkman/candidates/$candidate/current"
done
check "SDKMAN Java on PATH" test "$(command -v java)" = "$HOME/.sdkman/candidates/java/current/bin/java"
check "JDK" javac -version
check "Maven" mvn --version
check "sbt" command -v sbt
if (( failures )); then
  echo "Failed checks: $failures"
  exit 1
fi
echo "PASS: environment verified"
