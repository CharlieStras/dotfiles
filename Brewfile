# Brewfile - Package manifest
# Usage: brew bundle

# CLI tools
brew "bash" # SDKMAN's installer requires Bash 4+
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

# Cask apps
cask "ghostty"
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
