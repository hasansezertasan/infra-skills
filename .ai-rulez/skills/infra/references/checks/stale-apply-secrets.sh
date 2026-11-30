#!/bin/sh
# Fail while a leaf that moved to its own apply environment still has a write secret
# in `production`, the shared environment it used before. Names only, never values.
# Usage: stale-apply-secrets.sh <apply environment> <secret name>...
# Exit 0 = none left (or the leaf still uses production), 1 = one remains, 2 = unreadable.
set -eu
[ -n "${REPO:-}" ] || { echo 'CANNOT VERIFY: REPO is required' >&2; exit 2; }
apply_env=${1:-}
[ -n "$apply_env" ] || { echo 'CANNOT VERIFY: an apply environment is required' >&2; exit 2; }
shift
[ "$apply_env" != production ] || exit 0
[ "$#" -gt 0 ] || exit 0
environments=$(gh api --paginate "repos/$REPO/environments" --jq '.environments[].name' 2>/dev/null) || {
  echo 'CANNOT VERIFY: environments could not be read' >&2
  exit 2
}
printf '%s\n' "$environments" | grep -Fxq production || exit 0
left=$(gh secret list --repo "$REPO" --env production --json name -q '.[].name' 2>/dev/null) || {
  echo 'CANNOT VERIFY: production secrets could not be read' >&2
  exit 2
}
status=0
for name do
  if printf '%s\n' "$left" | grep -Fxq "$name"; then
    echo "UNSAFE: $name still exists in production; this leaf applies from $apply_env. Run: gh secret delete $name --repo $REPO --env production" >&2
    status=1
  fi
done
exit "$status"
