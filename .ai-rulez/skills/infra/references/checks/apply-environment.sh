#!/bin/sh
# Print the GitHub environment a leaf's apply job runs in: the leaf's entry in the
# README `apply_environments` map (exported as APPLY_ENVIRONMENTS), else `production`.
# Usage: apply-environment.sh <leaf>, or --all for the distinct environments of every
# object-storage leaf (one per line; needs INFRA_REFERENCES). Exit 2 = invalid input
# or unreadable routing; public values only.
set -eu
LC_ALL=C; export LC_ALL  # byte-wise [a-z] ranges, so uppercase never matches
fail() { echo "CANNOT VERIFY apply environment: $1" >&2; exit 2; }
command -v jq >/dev/null 2>&1 || fail 'jq is required'
leaf=${1:-}
if [ "$leaf" = --all ]; then
    [ -n "${INFRA_REFERENCES:-}" ] || fail 'INFRA_REFERENCES is required for --all'
    routing=$(sh "$INFRA_REFERENCES/checks/leaf-routing.sh") || fail 'cannot read leaf routing'
    leaves=$(printf '%s' "$routing" |
        jq -r '.effective | to_entries[] | select(.value == "object-storage") | .key') ||
        fail 'cannot read leaf routing'
    [ -n "$leaves" ] || fail 'no object-storage leaves'
    for each in $leaves; do
        sh "$0" "$each" || exit 2
    done | sort -u
    exit 0
fi
case "$leaf" in ''|*[!a-z0-9-]*) fail 'a declared leaf slug is required' ;; esac
environments=${APPLY_ENVIRONMENTS-'{}'}
printf '%s' "$environments" | jq -e '
    type == "object" and
    all(to_entries[];
      (.key | test("^[a-z0-9-]+$")) and
      (.value | type == "string" and test("^[A-Za-z0-9._-]{1,255}$")))
  ' >/dev/null 2>&1 || fail 'apply_environments must map leaf slugs to environment names'
printf '%s' "$environments" | jq -r --arg leaf "$leaf" '.[$leaf] // "production"'
