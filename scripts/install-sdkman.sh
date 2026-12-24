#!/usr/bin/env bash
# Install SDKMAN and its recommended Java toolchain.

set -eo pipefail

if (( BASH_VERSINFO[0] < 4 )); then
  echo "✗ SDKMAN requires Bash 4 or newer. Run 'brew install bash' and retry." >&2
  exit 1
fi

export SDKMAN_DIR="$HOME/.sdkman"
if [[ ! -s "$SDKMAN_DIR/bin/sdkman-init.sh" ]]; then
  echo "→ Installing SDKMAN..."
  curl -fsSL "https://get.sdkman.io" | bash
fi

source "$SDKMAN_DIR/bin/sdkman-init.sh"
# Set after sourcing init, which loads SDKMAN's own configuration.
sdkman_auto_answer=true

# Let SDKMAN choose each version on first install. Preserve existing defaults.
for candidate in java maven sbt; do
  if [[ ! -d "$SDKMAN_CANDIDATES_DIR/$candidate/current" ]]; then
    echo "→ Installing SDKMAN's default $candidate..."
    sdk install "$candidate"
    if [[ ! -d "$SDKMAN_CANDIDATES_DIR/$candidate/current" ]]; then
      echo "✗ No active $candidate. Set a default with 'sdk default $candidate <version>' and retry." >&2
      exit 1
    fi
  fi
done
