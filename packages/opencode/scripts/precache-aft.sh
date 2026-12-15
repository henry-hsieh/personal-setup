#!/usr/bin/env bash
## Stage AFT's embedding model, ONNX Runtime, and SystemVerilog grammar in the
## release archive for offline use.

set -euo pipefail

PLUGIN="$1"
PLUGIN_PATH="$2"
SCRIPT_DIR="$3"

if [[ "${PLUGIN}" != @cortexkit/aft-opencode@* ]]; then
  exit 0
fi

BRIDGE="${PLUGIN_PATH}/node_modules/@cortexkit/aft-bridge/dist/onnx-runtime.js"
python3 "${SCRIPT_DIR}/precache-aft.py" "${BRIDGE}" "${PLUGIN##*@}"
echo "[opencode] AFT embedding model, ONNX Runtime, and SystemVerilog grammar pre-downloaded"
