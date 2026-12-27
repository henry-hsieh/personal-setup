#!/usr/bin/env bash
## Main orchestrator for opencode post-install initialization.
## Called by the build system as: bash {pkg_dir}/scripts/init.sh {version}

set -euo pipefail

VERSION="$1"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

# 1. Shell completions
opencode --completions bash > "$HOME/.local/share/bash-completion/completions/opencode.bash"

# 2. Install the v2 SDK for local plugins and their tests
OPENCODE_CONFIG_DIR="$HOME/.config/opencode/"
rm -rf "$OPENCODE_CONFIG_DIR"/node_modules/
rm -rf "$OPENCODE_CONFIG_DIR"/package.json
rm -rf "$OPENCODE_CONFIG_DIR"/package-lock.json
# Remove the lockfile left by earlier builds that used Bun.
rm -rf "$OPENCODE_CONFIG_DIR"/bun.lock
npm --prefix "$OPENCODE_CONFIG_DIR" install --save-exact "@opencode/plugin@${VERSION}" "@opencode/ai@${VERSION}" solid-js

# OpenCode v2 selects the highest numeric generation under each npm spec.
OPENCODE_PLUGIN_DIR="$HOME/.cache/opencode/npm/"
rm -rf "$HOME/.cache/opencode/"
mkdir -p "$OPENCODE_PLUGIN_DIR"
PLUGIN_LIST=$(cpp -P "$HOME/.config/opencode/opencode.jsonc" | yq -r '
  .plugins[] | (select(tag == "!!str") // .package)
  | select(. != null) | select(test("^(\\.|/|file:)") | not)
')
if [[ -z "$PLUGIN_LIST" ]]; then
  echo "[opencode] WARNING: no plugins found in opencode.jsonc"
  exit 1
fi
while IFS= read -r plugin; do
  PLUGIN_PATH="${OPENCODE_PLUGIN_DIR}/${plugin}/1"
  mkdir -p "${PLUGIN_PATH}"
  npm --prefix "$PLUGIN_PATH" install --save-exact "${plugin}"

  # Pre-download Magic Context's local embedding model
  bash "${SCRIPT_DIR}/precache-magic-context.sh" "${plugin}" "${PLUGIN_PATH}"

  # Pre-download AFT's embedding model, ONNX Runtime, and SystemVerilog grammar
  bash "${SCRIPT_DIR}/precache-aft.sh" "${plugin}" "${PLUGIN_PATH}" "${SCRIPT_DIR}"

  # Compile Ensemble's browser-loaded Tailwind CSS
  bash "${SCRIPT_DIR}/build-ensemble-tailwind.sh" "${plugin}" "${PLUGIN_PATH}" "${SCRIPT_DIR}"

done <<< "$PLUGIN_LIST"

# 3. Install pre-pinned OpenCode agent skills (see skills.yaml)
python3 "${SCRIPT_DIR}/install-skills.py"
