#!/usr/bin/env bash
# Install SDKMAN and its recommended Java toolchain.

set -eo pipefail

if (( BASH_VERSINFO[0] < 4 )); then
  echo "✗ SDKMAN requires Bash 4 or newer. Run 'brew install bash' and retry." >&2
  exit 1
fi

source "$(dirname "${BASH_SOURCE[0]}")/install-helpers.sh"

export SDKMAN_DIR="$HOME/.sdkman"
if [[ ! -s "$SDKMAN_DIR/bin/sdkman-init.sh" ]]; then
  echo "→ Installing SDKMAN..."
  # bootstrap.sh adds the loader to ~/.zshrc, so the installer must not
  run_installer "SDKMAN" "https://get.sdkman.io?rcupdate=false" bash
  # The installer exits 0 when the archive it downloads is corrupt.
  if [[ ! -s "$SDKMAN_DIR/bin/sdkman-init.sh" ]]; then
    echo "✗ The SDKMAN installer finished, but $SDKMAN_DIR/bin/sdkman-init.sh is missing." >&2
    exit 1
  fi
fi

source "$SDKMAN_DIR/bin/sdkman-init.sh"
# Set after sourcing init, which loads SDKMAN's own configuration.
sdkman_auto_answer=true

# Let SDKMAN choose each version on first install. Preserve existing defaults.
for candidate in java maven sbt; do
  if [[ ! -d "$SDKMAN_CANDIDATES_DIR/$candidate/current" ]]; then
    echo "→ Installing SDKMAN's default $candidate..."
    if ! sdk install "$candidate"; then
      echo "✗ 'sdk install $candidate' failed." >&2
      exit 1
    fi
    if [[ ! -d "$SDKMAN_CANDIDATES_DIR/$candidate/current" ]]; then
      echo "✗ No active $candidate. Set a default with 'sdk default $candidate <version>' and retry." >&2
      exit 1
    fi
  fi
done
