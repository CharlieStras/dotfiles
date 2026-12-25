#!/usr/bin/env bash
# Sourced by bootstrap.sh (Bash 3.2) and install-sdkman.sh (Bash 4+).
# Callers use these functions in conditions, where `set -e` is off, so every
# failure is returned explicitly.

# bootstrap.sh checks this, because a downloaded copy can meet an older checkout.
# Raise both when a function here or a script that bootstrap.sh calls changes in
# a way that the other side must know about.
# shellcheck disable=SC2034
HELPERS_VERSION=2

# Fetch an installer to a file. Retry here because `curl --retry` ignores some
# transient failures, such as an HTTP/2 503 reported as exit status 56. GitHub
# can answer 503 for 20 seconds or more, so wait 4, 8, 16 and 32 seconds.
download_script() {
  local label="$1" url="$2" file="$3" attempt reason
  for attempt in 1 2 3 4 5; do
    if (( attempt > 1 )); then
      echo "  Retrying in $(( 1 << attempt )) seconds..." >&2
      sleep $(( 1 << attempt ))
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
    echo "⚠ $label installer download failed (attempt $attempt/5): $reason" >&2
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

# Print the value of a variable in a new Zsh.
value_in_new_zsh() {
  # shellcheck disable=SC2016
  new_zsh -lic 'print -r -- "@value ${(P)1}"' zsh "$1" 2>/dev/null | sed -n '/^@value /{s///p;q;}'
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

# Print the number of the first ~/.zshrc line that matches a pattern. Skip a
# command continued from the line above, which a new line would break.
line_before() {
  PATTERN="$1" awk '
    $0 ~ ENVIRON["PATTERN"] && previous !~ /[\\|&][[:space:]]*$/ { print NR; exit }
    { previous = $0 }' "$HOME/.zshrc"
}

# ensure_loader <label> <command> <directory variable> <directory> <source line>
#               [pattern of the first line that needs the command]
# Add only the lines that a new shell needs to find the command. Testing a real
# shell ignores commented-out loaders, which the NVM and SDKMAN installers
# mistake for working ones, and accepts any loader the user wrote.
# The source line must use $HOME so that it works wherever it is placed.
ensure_loader() {
  local label="$1" cmd="$2" var="$3" dir="$4" source_line="$5" dependent="${6:-}"
  local value export_line number="" added=""
  if [[ -z "$(missing_in_new_zsh "$cmd")" ]]; then
    return 0
  fi

  # Adding it again would not help if our own line is active but has no effect.
  if ! grep -Fxq "$source_line" "$HOME/.zshrc"; then
    echo "→ Adding the missing $label loader lines to ~/.zshrc..."
    export_line="export $var=\"\$HOME/${dir#"$HOME"/}\""
    value="$(value_in_new_zsh "$var")"
    if [[ -z "$value" ]]; then
      # Define the variable before the loader that already uses it, if any.
      number="$(line_before "^[[:space:]]*(\\[\\[?|source|\\\\?\\.)[[:space:]].*[$][{]?$var")"
      if [[ -n "$number" ]]; then
        insert_at "$HOME/.zshrc" "$number" "$export_line" || return 1
        if [[ -z "$(missing_in_new_zsh "$cmd")" ]]; then
          return 0
        fi
      else
        added="$export_line"$'\n'
      fi
    elif [[ ! "$value" -ef "$dir" ]]; then
      added="$export_line"$'\n'
    fi

    number=""
    if [[ -z "$added" && -n "$dependent" ]]; then
      number="$(line_before "$dependent")"
    fi
    if [[ -n "$number" ]]; then
      insert_at "$HOME/.zshrc" "$number" "$source_line" || return 1
    else
      printf '\n%s\n' "$added$source_line" >> "$HOME/.zshrc" || return 1
    fi
    if [[ -z "$(missing_in_new_zsh "$cmd")" ]]; then
      return 0
    fi
  fi
  echo "✗ ~/.zshrc has the $label loader, but '$cmd' is missing in a new Zsh. Check ~/.zshrc for earlier errors." >&2
  return 1
}

# Matches the path of NVM's completion file, not that of another tool, such as
# Homebrew's bash_completion.
NVM_COMPLETION_PATH='(NVM_DIR[}]?|[.]nvm)"?/bash_completion'

# Add NVM's completion line if ~/.zshrc uses the installer's nvm.sh line. A
# custom loader without completion is the user's choice, so leave it alone.
ensure_nvm_completion() {
  # shellcheck disable=SC2016
  local line='[ -s "$NVM_DIR/bash_completion" ] && \. "$NVM_DIR/bash_completion"' state
  [[ -s "$HOME/.nvm/bash_completion" ]] || return 0
  if [[ -z "$(missing_in_new_zsh __nvm)" ]]; then
    return 0
  fi
  # It only works after nvm.sh, so an earlier line does not count. An indented
  # nvm.sh line can be in a function that loads nvm later, so it is custom.
  state="$(LINE="$line" COMPLETION="^[^#]*$NVM_COMPLETION_PATH" awk '
    /^\[ -s "[^"]*nvm\.sh" \] && \\\. "/ { state = "missing"; next }
    state && $0 ~ ENVIRON["COMPLETION"] { state = index($0, ENVIRON["LINE"]) == 1 ? "standard" : "custom" }
    END { print state }' "$HOME/.zshrc")" || return 1
  if [[ "$state" == missing ]]; then
    echo "→ Adding the missing NVM completion line to ~/.zshrc..."
    printf '\n%s\n' "$line" >> "$HOME/.zshrc" || return 1
    if [[ -z "$(missing_in_new_zsh __nvm)" ]]; then
      return 0
    fi
  elif [[ "$state" != standard ]]; then
    return 0
  fi
  echo "✗ ~/.zshrc has NVM's completion line, but it has no effect in a new Zsh. Check ~/.zshrc for earlier errors." >&2
  return 1
}
