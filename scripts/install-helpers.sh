#!/usr/bin/env bash
# Sourced by bootstrap.sh (Bash 3.2) and install-sdkman.sh (Bash 4+).
# Callers use these functions in conditions, where `set -e` is off, so every
# failure is returned explicitly.

# Fetch an installer to a file. Retry here because `curl --retry` ignores some
# transient failures, such as an HTTP/2 503 reported as exit status 56.
download_script() {
  local label="$1" url="$2" file="$3" attempt reason
  for attempt in 1 2 3; do
    if (( attempt > 1 )); then
      sleep $(( attempt * 2 ))
    fi
    if curl -fsSL --connect-timeout 10 --max-time 60 -o "$file" "$url"; then
      if [[ ! -s "$file" ]]; then
        reason="empty response"
      elif [[ "$(head -c 2 "$file")" != "#!" ]]; then
        reason="response is not a shell script"
      else
        return 0
      fi
    else
      reason="curl exit status $?"
    fi
    echo "⚠ $label installer download failed (attempt $attempt/3): $reason" >&2
  done
  echo "✗ Could not download the $label installer from $url" >&2
  return 1
}

# run_installer <label> <url> <shell> [installer args...]
# Never use `sh -c "$(curl ...)"`: a failed download runs an empty script and
# succeeds. Callers must still check for the installed files afterwards.
run_installer() {
  local label="$1" url="$2" shell="$3" file rc=0
  shift 3
  file="$(mktemp "${TMPDIR:-/tmp}/dotfiles-installer.XXXXXX")" || return 1
  if download_script "$label" "$url" "$file"; then
    "$shell" "$file" "$@" || rc=$?
    if (( rc != 0 )); then
      echo "✗ The $label installer exited with status $rc." >&2
    fi
  else
    rc=1
  fi
  rm -f "$file"
  return "$rc"
}

# Run a new interactive login Zsh from a clean environment, so PATH and NVM_DIR
# from this process don't leak in. A background job in ~/.zshrc can keep the
# output open for as long as it runs, so callers must stop reading at a marker
# instead of waiting for the end of the output.
new_zsh() (
  cd "$HOME" || exit 1
  exec /usr/bin/env -i HOME="$HOME" USER="${USER:-$(id -un)}" \
    TERM="${TERM:-dumb}" PATH="/usr/bin:/bin:/usr/sbin:/sbin" \
    DISABLE_AUTO_UPDATE=true /bin/zsh +m "$@" </dev/null
)

# Print the given commands that a new Zsh cannot find. /usr/bin/java is only
# Apple's stub, so /usr/bin does not count.
missing_in_new_zsh() {
  local found=$'\n' line cmd
  # No here-string: Bash needs a temporary file for it, and a false "missing"
  # would change ~/.zshrc
  # shellcheck disable=SC2016
  while IFS= read -r line && [[ "$line" != "@done" ]]; do
    found+="$line"$'\n'
  done < <(new_zsh -lic '
      for cmd in "$@"; do
        if (( $+functions[$cmd] )) ||
           [[ -n "${commands[$cmd]}" && "${commands[$cmd]}" != /usr/bin/* ]]; then
          print -r -- "@found $cmd"
        fi
      done
      print "\n@done"
    ' zsh "$@" 2>/dev/null)
  for cmd in "$@"; do
    [[ "$found" == *$'\n'"@found $cmd"$'\n'* ]] || echo "$cmd"
  done
}

# insert_at <file> <line number> <text> [number of old lines to replace]
# Replace the file in one step and keep its permissions and other content. Any
# read or write failure leaves the original as it was.
insert_at() {
  local file="$1" number="$2" text="$3" replaced="${4:-0}" tmp
  tmp="$(mktemp "$file.XXXXXX")" || return 1
  if { (( number == 1 )) || head -n "$(( number - 1 ))" "$file" > "$tmp"; } &&
    printf '%s\n' "$text" >> "$tmp" &&
    tail -n "+$(( number + replaced ))" "$file" >> "$tmp" &&
    chmod "$(/usr/bin/stat -f %Lp "$file")" "$tmp" &&
    mv -f "$tmp" "$file"; then
    return 0
  fi
  rm -f "$tmp"
  return 1
}

# ensure_loader <label> <command> <source line> <snippet containing that line>
# Append the snippet to the local ~/.zshrc unless a new shell already has the
# command. Testing a real shell ignores commented-out loaders, which the NVM
# and SDKMAN installers mistake for working ones.
ensure_loader() {
  local label="$1" cmd="$2" source_line="$3" snippet="$4"
  if [[ -z "$(missing_in_new_zsh "$cmd")" ]]; then
    return 0
  fi
  # Appending again would not help if our own line is active but has no effect.
  if ! grep -Fxq "$source_line" "$HOME/.zshrc"; then
    echo "→ Adding the $label loader to ~/.zshrc..."
    printf '\n%s\n' "$snippet" >> "$HOME/.zshrc" || return 1
    if [[ -z "$(missing_in_new_zsh "$cmd")" ]]; then
      return 0
    fi
  fi
  echo "✗ ~/.zshrc has the $label loader, but '$cmd' is missing in a new Zsh. Check ~/.zshrc for earlier errors." >&2
  return 1
}
