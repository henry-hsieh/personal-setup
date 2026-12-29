#!/usr/bin/env bash

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
EC_BIN="$(command -v ec)"
NVIM_BIN="$(command -v nvim)"
export EC_BIN NVIM_BIN

TEMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TEMP_DIR"' EXIT

# Isolate the merge fixture from the user's Git configuration.
export LC_ALL=C
export GIT_CONFIG_NOSYSTEM=1
export GIT_CONFIG_GLOBAL="$ROOT_DIR/src/settings/.config/git/config"

git init -q -b main "$TEMP_DIR/repo"
cd "$TEMP_DIR/repo"
git config user.name "EC Test"
git config user.email "ec@example.invalid"

[[ "$(git config --get diff.tool)" == nvimdiff ]]
[[ "$(git config --get merge.tool)" == nvimdiff ]]
[[ "$(git config --bool --get mergetool.nvimdiff.trustExitCode)" == false ]]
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

mkdir "$TEMP_DIR/bin"

# Quit the real Neovim without saving; decline Git's acceptance prompt.
cat > "$TEMP_DIR/bin/nvim" <<'WRAPPER'
#!/usr/bin/env bash
set -euo pipefail
exec "$NVIM_BIN" --headless -u NONE -i NONE -n "$@" -c 'qa!'
WRAPPER
chmod +x "$TEMP_DIR/bin/nvim"
export PATH="$TEMP_DIR/bin:$PATH"

if printf 'n\n' | git vm -- "$FILE" > "$TEMP_DIR/nvimdiff.log" 2>&1; then
  echo "Expected nvimdiff cancellation to leave the conflict unresolved"
  exit 1
fi
grep -F 'Was the merge successful' "$TEMP_DIR/nvimdiff.log"
[[ -n "$(git ls-files -u)" ]]
cmp "$FILE" "$TEMP_DIR/conflicted"

# Use the real EC binary in non-interactive mode instead of requiring a TUI.
# Git still invokes the exact mergetool command configured by personal-setup.
cat > "$TEMP_DIR/bin/ec" <<'WRAPPER'
#!/usr/bin/env bash
set -euo pipefail
[[ $# -eq 4 ]]
case "$EC_ACTION" in
  check)
    exec "$EC_BIN" --check --merged "$4"
    ;;
  partial)
    printf '\npartial merge result\n' >> "$4"
    echo "Wrote partial merge result"
    exec "$EC_BIN" --check --merged "$4"
    ;;
  resolve)
    exec "$EC_BIN" --apply-all ours "$@"
    ;;
  *)
    exit 2
    ;;
esac
WRAPPER
chmod +x "$TEMP_DIR/bin/ec"

# EC must not cause Git to stage an unresolved file.
if EC_ACTION=check git vm -t ec -- "$FILE" </dev/null; then
  echo "Expected EC to report unresolved conflicts"
  exit 1
fi
[[ -n "$(git ls-files -u)" ]]
cmp "$FILE" "$TEMP_DIR/conflicted"

# An unsuccessful EC session that wrote changes must restore the original file.
if EC_ACTION=partial git vm -t ec -- "$FILE" > "$TEMP_DIR/ec-partial.log" 2>&1; then
  echo "Expected EC to reject a partially resolved file"
  exit 1
fi
grep -F 'Wrote partial merge result' "$TEMP_DIR/ec-partial.log"
[[ -n "$(git ls-files -u)" ]]
cmp "$FILE" "$TEMP_DIR/conflicted"

# On success, Git should stage the result selected by EC.
EC_ACTION=resolve git vm -t ec -- "$FILE" </dev/null
[[ -z "$(git ls-files -u)" ]]
[[ "$(git show ":$FILE")" == ours ]]
"$EC_BIN" --check --merged "$FILE"
