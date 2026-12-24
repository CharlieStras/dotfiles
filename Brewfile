# Brewfile - Package manifest
# Usage: brew bundle

# CLI tools
brew "git"
brew "gh"
brew "tmux"
brew "tree-sitter-cli"
brew "lua-language-server"
brew "jdtls"
brew "jq"
brew "ripgrep"
brew "stylua"
brew "rustup" # cargo for blink.cmp's fuzzy matcher

# Build neovim prerequistes
brew "ninja"
brew "cmake"
brew "gettext"

# Cask apps
cask "google-chrome"
cask "raycast"
cask "contexts"
cask "chatgpt"
cask "1password"
cask "clash-verge-rev"
cask "herdr-app" if Hardware::CPU.arm?

# Fonts (icons in mini.icons / mini.statusline)
cask "font-jetbrains-mono-nerd-font"

# Mac App Store (keep one app per line for bootstrap.sh)
mas "Xcode", id: 497799835
