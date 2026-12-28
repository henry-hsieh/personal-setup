#!/usr/bin/env bash

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
EC_BIN="$(command -v ec)"
export EC_BIN

TEMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TEMP_DIR"' EXIT

# Isolate the merge fixture from the user's Git configuration.
export GIT_CONFIG_NOSYSTEM=1
export GIT_CONFIG_GLOBAL="$ROOT_DIR/src/settings/.config/git/config"

git init -q -b main "$TEMP_DIR/repo"
cd "$TEMP_DIR/repo"
git config user.name "EC Test"
git config user.email "ec@example.invalid"

[[ "$(git config --get diff.tool)" == nvimdiff ]]
[[ "$(git config --get merge.tool)" == nvimdiff ]]
[[ "$(git config --bool --get mergetool.ec.trustExitCode)" == true ]]
[[ "$(git config --get mergetool.ec.cmd)" == 'ec "$BASE" "$LOCAL" "$REMOTE" "$MERGED"' ]]

# Include spaces to exercise the quoting in the configured mergetool command.
FILE="conflict file.txt"
echo base > "$FILE"
git add "$FILE"
git commit -qm base
git branch other
echo ours > "$FILE"
git commit -qam ours
git switch -q other
echo theirs > "$FILE"
git commit -qam theirs
git switch -q main

if git merge other; then
  echo "Expected a merge conflict"
  exit 1
fi
[[ -n "$(git ls-files -u)" ]]
cp "$FILE" "$TEMP_DIR/conflicted"

# Use the real EC binary in non-interactive mode instead of requiring a TUI.
# Git still invokes the exact mergetool command configured by personal-setup.
mkdir "$TEMP_DIR/bin"
cat > "$TEMP_DIR/bin/ec" <<'WRAPPER'
#!/usr/bin/env bash
set -euo pipefail
[[ $# -eq 4 ]]
if [[ "$EC_ACTION" == check ]]; then
  exec "$EC_BIN" --check --merged "$4"
fi
exec "$EC_BIN" --apply-all ours "$@"
WRAPPER
chmod +x "$TEMP_DIR/bin/ec"
export PATH="$TEMP_DIR/bin:$PATH"

# EC must not cause Git to stage an unresolved file.
if EC_ACTION=check git vm -t ec -- "$FILE" </dev/null; then
  echo "Expected EC to report unresolved conflicts"
  exit 1
fi
[[ -n "$(git ls-files -u)" ]]
cmp "$FILE" "$TEMP_DIR/conflicted"

# On success, Git should stage the result selected by EC.
EC_ACTION=resolve git vm -t ec -- "$FILE" </dev/null
[[ -z "$(git ls-files -u)" ]]
[[ "$(git show ":$FILE")" == ours ]]
"$EC_BIN" --check --merged "$FILE"
