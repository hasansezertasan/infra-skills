#!/bin/sh
# Fail while an apply write secret is still stored in an environment the leaf no longer
# applies from: `production` after a move to its own environment, or a former custom
# environment after a remap. Names only, never values.
# Usage: stale-apply-secrets.sh "<current environment(s), space-separated>" <secret name>...
# Exit 0 = none left, 1 = one remains elsewhere, 2 = unreadable.
set -eu
[ -n "${REPO:-}" ] || { echo 'CANNOT VERIFY: REPO is required' >&2; exit 2; }
current=${1:-}
[ -n "$current" ] || { echo 'CANNOT VERIFY: the current apply environment is required' >&2; exit 2; }
shift
[ "$#" -gt 0 ] || exit 0
environments=$(gh api --paginate "repos/$REPO/environments" --jq '.environments[].name' 2>/dev/null) || {
  echo 'CANNOT VERIFY: environments could not be read' >&2
  exit 2
}
# GitHub environment names ignore case, so compare lower-cased and keep the real name
# for API calls. Read one whole name per line: names may contain spaces. Current names
# never do (apply-environment.sh rejects them), so they split safely into one per line.
# shellcheck disable=SC2086
current_lower=$(printf '%s\n' $current | tr '[:upper:]' '[:lower:]')
status=0
while IFS= read -r environment; do
  [ -n "$environment" ] || continue
  lower=$(printf '%s' "$environment" | tr '[:upper:]' '[:lower:]')
  if printf '%s\n' "$current_lower" | grep -Fxq -- "$lower"; then continue; fi
  left=$(gh secret list --repo "$REPO" --env "$environment" --json name -q '.[].name' 2>/dev/null) || {
    echo "CANNOT VERIFY: $environment secrets could not be read" >&2
    exit 2
  }
  for name do
    if printf '%s\n' "$left" | grep -Fxq "$name"; then
      echo "UNSAFE: $name still exists in $environment; it applies from $(echo $current) now. Run: gh secret delete $name --repo $REPO --env \"$environment\"" >&2
      status=1
    fi
  done
done <<ENVIRONMENTS
$environments
ENVIRONMENTS
exit "$status"
