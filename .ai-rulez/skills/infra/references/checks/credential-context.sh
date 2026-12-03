#!/bin/sh
# Print the Actions context(s) a leaf's plan or apply job reads a credential through:
# `vars` for a direct `${{ vars.NAME }}` reference, `secrets` for `${{ secrets.NAME }}`,
# one per line. A setup check must then look for NAME in the matching store (variable or
# secret) at the job's scope: a `vars.` reference to a secret-only name resolves empty at
# runtime, and the other way round. Names compare case-insensitively (GitHub contexts do).
# Usage: credential-context.sh <leaf> <plan|apply> <name>
# Exit 0 = at least one direct reference, 1 = the job has none, 2 = unreadable or bad usage.
set -eu
LC_ALL=C; export LC_ALL
fail() { echo "CANNOT VERIFY credential context: $1" >&2; exit 2; }
[ "$#" = 3 ] || fail 'usage: credential-context.sh <leaf> <plan|apply> <name>'
leaf=$1; tier=$2; name=$3
case "$leaf" in *[!a-z0-9-]*|'') fail 'invalid leaf' ;; esac
case "$name" in [A-Za-z_]*) ;; *) fail 'invalid name' ;; esac
case "$name" in *[!A-Za-z0-9_]*) fail 'invalid name' ;; esac
case "$tier" in plan|apply) ;; *) fail 'the tier must be plan or apply' ;; esac
root=$(git --no-optional-locks rev-parse --show-toplevel 2>/dev/null) || root=.
file=$root/.github/workflows/terraform-$tier.yml
[ -r "$file" ] || fail "$file is not readable"
upper=$(printf '%s' "$name" | tr '[:lower:]' '[:upper:]')
# The job's lines without full-line and inline comments.
body=$(awk -v job="  $tier-$leaf:" '
  { sub(/\r$/, "") }  # CRLF and LF line endings are equivalent YAML
  /^[^[:space:]#]/ {inside=0}
  /^  [^[:space:]#]/ {inside=($0 == job)}
  inside && $0 !~ /^[[:space:]]*#/ {sub(/[[:space:]]+#.*$/, ""); print}
' "$file")
[ -n "$body" ] || fail "no $tier-$leaf job in $file"
found=1
for context in vars secrets; do
  if printf '%s\n' "$body" | grep -Eo '\$\{\{[[:space:]]*'"$context"'\.[A-Za-z_][A-Za-z0-9_]*[[:space:]]*\}\}' |
    sed -E 's/^.*\.([A-Za-z0-9_]+)[[:space:]]*\}\}$/\1/' | tr '[:lower:]' '[:upper:]' |
    grep -Fxq -- "$upper"; then
    echo "$context"
    found=0
  fi
done
exit $found
