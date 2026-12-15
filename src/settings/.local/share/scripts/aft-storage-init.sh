#!/usr/bin/env bash
# ==============================================================================
# Provision AFT storage on fast local storage (cortexkit/aft#263).
#
# Relocates AFT's runtime storage universe (SQLite DB, trigram/semantic/callgraph
# indexes, writer leases) off slow or network-mounted home directories by
# pointing AFT_STORAGE_DIR at tmpfs. The embedding model and ONNX Runtime are
# linked from persistent storage. The bundled SystemVerilog grammar is copied
# into a writable cache so AFT can also store other grammars it downloads.
#
# Usage: called from .bash_profile / .login. Prints the resolved root on stdout;
# exits non-zero silently when no fast location is writable.
# ==============================================================================
set -euo pipefail

USER_NAME="${USER:-$(id -un)}"
FAST_ROOT="aft-storage"
LEGACY="$HOME/.local/share/cortexkit/aft"

grammar_matches_hash() {
  local file="$1" expected="$2" checksum
  [[ -f "$file" && ! -L "$file" ]] || return 1
  checksum="$(sha256sum < "$file")" || return 1
  [[ "${checksum%% *}" == "$expected" ]]
}

seed_systemverilog() (
  local persistent="$LEGACY/grammars" cache="$ROOT/grammars"
  local hash source destination staged

  [[ -f "$persistent/systemverilog.sha256" ]] || return 0
  IFS= read -r hash < "$persistent/systemverilog.sha256" || return 1
  [[ "$hash" =~ ^[0-9a-f]{64}$ ]] || return 1
  source="$persistent/$hash.wasm"
  destination="$cache/$hash.wasm"

  # Replace only the directory symlink previously created by this script.
  if [[ -L "$cache" ]]; then
    [[ "$(readlink -- "$cache")" == "$persistent" ]] || return 0
    grammar_matches_hash "$source" "$hash" || return 1
    unlink -- "$cache" 2>/dev/null || [[ ! -L "$cache" ]] || return 1
  fi
  if grammar_matches_hash "$destination" "$hash"; then
    return 0
  fi

  [[ -f "$source" && ! -L "$source" ]] || return 1
  mkdir -p -m 0700 -- "$cache" || return 1
  [[ ! -L "$cache" ]] || return 1
  staged="$(mktemp -- "$cache/.systemverilog.XXXXXXXX")" || return 1
  trap 'rm -f -- "$staged"' EXIT
  cp -- "$source" "$staged" && grammar_matches_hash "$staged" "$hash" && mv -fT -- "$staged" "$destination"
)

# Pick the fastest writable base: /dev/shm first, /tmp as fallback.
# Validate ownership, permissions, and symlink safety to prevent attacks.
ROOT=""
CURRENT_UID="$(id -u)"
for base in "/dev/shm/$USER_NAME" "/tmp/$USER_NAME"; do
  # Try to create base directory with restrictive permissions
  mkdir -p -m 0700 "$base" 2>/dev/null || true

  # Validate base directory: not a symlink, owned by us, mode 0700, writable
  if [ -L "$base" ] || [ ! -d "$base" ]; then
    continue
  fi
  base_owner="$(stat -c '%u' "$base" 2>/dev/null)" || continue
  if [ "$base_owner" != "$CURRENT_UID" ]; then
    continue
  fi
  # Ensure restrictive permissions (tighten if needed)
  chmod 0700 "$base" 2>/dev/null || continue
  if [ ! -w "$base" ]; then
    continue
  fi

  # Now validate the final storage directory
  storage_path="$base/$FAST_ROOT"
  mkdir -p -m 0700 "$storage_path" 2>/dev/null || true

  # Validate storage directory: not a symlink, owned by us, mode 0700, writable
  if [ -L "$storage_path" ] || [ ! -d "$storage_path" ]; then
    continue
  fi
  storage_owner="$(stat -c '%u' "$storage_path" 2>/dev/null)" || continue
  if [ "$storage_owner" != "$CURRENT_UID" ]; then
    continue
  fi
  # Ensure restrictive permissions (tighten if needed)
  chmod 0700 "$storage_path" 2>/dev/null || continue
  if [ ! -w "$storage_path" ]; then
    continue
  fi

  # All checks passed
  ROOT="$storage_path"
  break
done
if [ -z "$ROOT" ]; then
  exit 1
fi

# Idempotent fill-if-absent provisioning.
if [ ! -e "$ROOT/semantic/models" ]; then
  mkdir -p "$ROOT/semantic"
  if [ -d "$LEGACY/semantic/models" ]; then
    ln -sfn "$LEGACY/semantic/models" "$ROOT/semantic/models"
  fi
fi
if [ ! -e "$ROOT/onnxruntime" ] && [ -d "$LEGACY/onnxruntime" ]; then
  ln -sfn "$LEGACY/onnxruntime" "$ROOT/onnxruntime"
fi
if ! seed_systemverilog; then
  printf '%s\n' '[aft] Could not seed the SystemVerilog grammar cache' >&2
fi

printf '%s\n' "$ROOT"
