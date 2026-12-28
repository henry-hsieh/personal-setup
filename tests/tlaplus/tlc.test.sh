#!/usr/bin/env bash
set -euo pipefail

# Run a finite model with and without its invariant: check the packaged jar
# works without a model download and that TLC failures propagate through tlc.
WORK_DIR=$(mktemp -d)
trap 'rm -rf "$WORK_DIR"' EXIT
cd "$WORK_DIR"

test "$TLA2TOOLS" = "$HOME/.local/share/tlaplus/tla2tools.jar"
test -f "$TLA2TOOLS"

cat > Smoke.tla <<'TLA'
---- MODULE Smoke ----
EXTENDS Naturals
VARIABLE x
Init == x = 0
Next == x' = (x + 1) % 2
Safe == x \in 0..1
Unsafe == x = 0
====
TLA

cat > Smoke.cfg <<'CFG'
INIT Init
NEXT Next
INVARIANT Safe
CFG
tlc -workers 1 -metadir "$WORK_DIR/pass" Smoke.tla > pass.log 2>&1 || { cat pass.log; exit 1; }
grep -q 'Model checking completed. No error has been found.' pass.log

sed -i 's/INVARIANT Safe/INVARIANT Unsafe/' Smoke.cfg
if tlc -workers 1 -metadir "$WORK_DIR/fail" Smoke.tla > fail.log 2>&1; then
  echo "TLC unexpectedly accepted the false invariant"
  cat fail.log
  exit 1
fi
grep -q 'Invariant Unsafe is violated' fail.log || { cat fail.log; exit 1; }
