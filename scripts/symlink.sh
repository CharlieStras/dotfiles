#!/usr/bin/env bash
# scripts/symlink.sh - Symlink files and directories under config/ into $HOME

set -eo pipefail

DOTFILES_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONFIG_DIR="$DOTFILES_DIR/config"
source "$DOTFILES_DIR/scripts/install-helpers.sh"

# Files to symlink (paths are relative to config/)
FILES=(
  ".config/git/ignore"
)

# Directories to symlink (paths are relative to config/)
DIRS=(
  ".config/ghostty"
  ".config/nvim"
  ".config/tmux"
)

# Move $1 to the first unused name: .bak, .bak.1, .bak.2, ...
# Sets BACKUP. Moving a symlink keeps the link itself, even if it is broken.
back_up() {
  local dest="$1" n=0
  BACKUP="$dest.bak"
  while [[ -e "$BACKUP" || -L "$BACKUP" ]]; do
    n=$(( n + 1 ))
    BACKUP="$dest.bak.$n"
  done
  echo "  Backing up $dest → $BACKUP"
  mv "$dest" "$BACKUP"
}

link_target() {
  local src="$1"
  local dest="$2"
  local label="$3"

  # Already resolves to the repo copy → skip
  if [[ "$dest" -ef "$src" ]]; then
    echo "  Skipping $label (already linked)"
    return
  fi

  if [[ -e "$dest" || -L "$dest" ]]; then
    back_up "$dest"
  fi
  ln -s "$src" "$dest"
  echo "  Linked $label → $dest"
}

# Ask Zsh and Git which files they really load. This follows variables, ~ and
# nested includes, and ignores comments and code that never runs.
zshrc_loads_repo() {
  local src="$1" dest="$2" line dest_read=0
  while IFS= read -r line && [[ "$line" != "@done" ]]; do
    [[ "$line" == +*"> <sourcetrace>" ]] || continue
    line="${line#+}"
    line="${line%:*}"
    if [[ "$line" -ef "$src" ]]; then
      return 0
    elif [[ "$line" -ef "$dest" ]]; then
      dest_read=1
    fi
  done < <(new_zsh -o sourcetrace -lic 'print -u2 "\n@done"' 2>&1 >/dev/null)
  (( dest_read )) && return 1
  # Zsh does not read this file, for example because of ZDOTDIR
  grep -Fxq "source \"$src\"" "$dest"
}

gitconfig_loads_repo() {
  local src="$1" dest="$2" origin
  # Outside any repo, so an [includeIf] for some directories does not count
  if ! (cd / && git config --file "$dest" --includes --list >/dev/null); then
    echo "✗ Git cannot read $dest. Fix it and retry." >&2
    exit 1
  fi
  while IFS= read -r -d '' origin; do
    if [[ "$origin" == file:* && "${origin#file:}" -ef "$src" ]]; then
      return 0
    fi
  done < <(cd / && git config --file "$dest" --includes --show-origin --name-only --list -z)
  return 1
}

# old_reference <file> <label> <content>
# Print the line number of a reference that this script wrote for a checkout in
# another place. It has the same first line and the same start of the second.
# A .gitconfig reference has no comment to recognize, so it must be at the top.
old_reference() {
  local second="${3#*$'\n'}"
  FIRST="${3%%$'\n'*}" START="${second%%\"*}" END="/config/$2" awk '
    previous == ENVIRON["FIRST"] && (NR == 2 || previous ~ /^#/) && index($0, ENVIRON["START"]) == 1 {
      path = $0
      sub(/"$/, "", path)
      if (substr(path, length(path) - length(ENVIRON["END"]) + 1) == ENVIRON["END"]) { print NR - 1; exit }
    }
    { previous = $0 }' "$1"
}

# Make $dest a local file that loads the repo copy instead of symlinking it, so
# tools that append to it (installers, `git config --global`) stay on this
# machine. Existing content stays below the reference and overrides the repo.
include_target() {
  local src="$1"
  local dest="$2"
  local label="$3"
  local content="$4"
  local loads_repo="$5"
  local old

  if [[ "$dest" -ef "$src" ]]; then
    # A symlink from an older version of this script, or a hard link. Changes to
    # it would end up in the repo.
    rm "$dest"
  elif [[ -L "$dest" ]]; then
    back_up "$dest"
    # Keep the settings from a file that is managed elsewhere
    if [[ -f "$BACKUP" ]]; then
      cp -p "$BACKUP" "$dest"
      # The original can be read-only, but the loaders are added to this copy
      chmod u+w "$dest"
    fi
  elif [[ -e "$dest" && ! -f "$dest" ]]; then
    back_up "$dest"
  fi

  if [[ ! -e "$dest" ]]; then
    printf '%s\n' "$content" > "$dest"
  elif "$loads_repo" "$src" "$dest"; then
    echo "  Skipping $label (already included)"
    return
  else
    # After the repo has moved, two references would load both copies, or fail
    old="$(old_reference "$dest" "$label" "$content")"
    if [[ -n "$old" ]]; then
      insert_at "$dest" "$old" "$content" 2
    fi
    if [[ -z "$old" ]] || ! "$loads_repo" "$src" "$dest"; then
      insert_at "$dest" 1 "$content"$'\n'
    fi
  fi
  echo "  Included $label → $dest"
}

for file in "${FILES[@]}"; do
  src="$CONFIG_DIR/$file"
  dest="$HOME/$file"

  if [[ ! -f "$src" ]]; then
    echo "  Skipping $file (source not found)"
    continue
  fi

  # Ensure parent directory exists
  mkdir -p "$(dirname "$dest")"
  link_target "$src" "$dest" "$file"
done

for dir in "${DIRS[@]}"; do
  src="$CONFIG_DIR/$dir"
  dest="$HOME/$dir"

  if [[ ! -d "$src" ]]; then
    echo "  Skipping $dir (source not found)"
    continue
  fi

  # Ensure parent directory exists
  mkdir -p "$(dirname "$dest")"
  link_target "$src" "$dest" "$dir"
done

include_target "$CONFIG_DIR/.zshrc" "$HOME/.zshrc" ".zshrc" \
  "$(printf '# Local zshrc; machine-specific lines can go below\nsource "%s"' "$CONFIG_DIR/.zshrc")" zshrc_loads_repo
include_target "$CONFIG_DIR/.gitconfig" "$HOME/.gitconfig" ".gitconfig" \
  "$(printf '[include]\n  path = "%s"' "$CONFIG_DIR/.gitconfig")" gitconfig_loads_repo

