#!/usr/bin/env bash
## Materialize pstack's production-only CLI dependency cache at build time.
set -euo pipefail

export XDG_CACHE_HOME="$HOME/.cache"
PSTACK_DIR="$HOME/.local/share/personal-setup/pstack"

cd "$PSTACK_DIR/skills/poteto-mode/scripts"
"$HOME/.local/bin/bun" -e 'import { ensureDependenciesInstalled } from "./bootstrap.ts"; ensureDependenciesInstalled();'
