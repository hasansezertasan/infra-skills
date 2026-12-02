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
    # A mapped leaf the routing does not declare is a typo, not a choice: fail
    # rather than let its intended leaf fall back to production unnoticed.
    map_json=${APPLY_ENVIRONMENTS:-'{}'}
    unknown=$(printf '%s' "$routing" | jq -r --argjson map "$map_json" '
        (.effective | keys) as $declared
        | $map | keys[] | select(. as $k | $declared | index($k) | not)') 2>/dev/null ||
        fail 'apply_environments must map leaf slugs to environment names'
    [ -z "$unknown" ] || fail "apply_environments names undeclared leaves: $(echo $unknown)"
    # Collect before sorting: a pipeline would return sort's status and hide a
    # failed lookup behind an empty or partial list.
    list=''
    for each in $leaves; do
        name=$(sh "$0" "$each") || exit 2
        list="$list $name"
    done
    printf '%s\n' $list | sort -u
    exit 0
fi
case "$leaf" in ''|*[!a-z0-9-]*) fail 'a declared leaf slug is required' ;; esac
environments=${APPLY_ENVIRONMENTS-'{}'}
printf '%s' "$environments" | jq -e '
    type == "object" and
    all(to_entries[];
      (.key | test("^[a-z0-9-]+$")) and
      # A leading letter rules out every YAML number form (0x10, 1e3, .inf);
      # the list below rules out the 1.1 booleans and null. Unquoted in
      # `environment:`, any of those would make the job run somewhere else.
      (.value | type == "string" and test("^[A-Za-z][A-Za-z0-9._-]{0,254}$")
        and (test("^(true|false|yes|no|on|off|y|n|null)$"; "i") | not)))
  ' >/dev/null 2>&1 || fail 'apply_environments must map leaf slugs to environment names'
printf '%s' "$environments" | jq -r --arg leaf "$leaf" '.[$leaf] // "production"'
