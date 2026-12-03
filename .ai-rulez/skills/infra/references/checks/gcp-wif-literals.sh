#!/bin/sh
# Decide whether the GCS backend identity is keyless with literal coordinates: every
# google-github-actions/auth step in the plan and apply workflows gives a literal
# workload_identity_provider and service_account (no `${{ ... }}`), and no plan step
# shares a provider or service account with an apply step. Public values only.
# Usage: gcp-wif-literals.sh [<plan workflow> <apply workflow>]; the default is
# .github/workflows/terraform-plan.yml and terraform-apply.yml at the repository root.
# Exit 0 = literal keyless setup, 1 = not (secret-backed, mixed, or invalid), 2 = unreadable.
# With --has-literals as the first argument (then the same optional paths), exit 0 when ANY
# auth step has a literal workload_identity_provider or service_account (the literal path is
# then authoritative: a caller must run the plain check and fail on exit 1, never fall back
# to the GCP_* secrets), 1 when no coordinate is a literal, 2 when unreadable.
# With --mixed as the first argument, exit 0 only when some coordinates are literals and
# others are `${{ ... }}` (each coordinate is classified separately, so one step may be
# hybrid); exit 1 when not mixed, 2 when unreadable.
# An auth step whose `with` is not a block map (flow style `with: {...}` or an expression) is
# not parsed: every mode exits 2, so no caller falls back to the GCP_* secrets.
set -eu
LC_ALL=C; export LC_ALL
fail() { echo "CANNOT VERIFY WIF literals: $1" >&2; exit 2; }
no() { echo "NOT KEYLESS: $1" >&2; exit 1; }
mode=check
case "${1:-}" in
  --mixed) mode=mixed; shift ;;
  --has-literals) mode=literals; shift ;;
esac
if [ "$#" = 2 ]; then
  plan=$1
  apply=$2
elif [ "$#" = 0 ]; then
  root=$(git --no-optional-locks rev-parse --show-toplevel 2>/dev/null) || root=.
  plan=$root/.github/workflows/terraform-plan.yml
  apply=$root/.github/workflows/terraform-apply.yml
else
  fail 'usage: gcp-wif-literals.sh [<plan workflow> <apply workflow>]'
fi
[ -r "$plan" ] && [ -r "$apply" ] || fail 'the plan and apply workflows are not readable'

# One line per auth step: job|provider|service account. Indentation-agnostic:
# step dashes are those at the indent of the first dash under `steps:`; the `with:` map
# is the key at step indent + 2; comments and quotes are dropped.
steps() {
  awk '
    function indent(s) { match(s, /^ */); return RLENGTH }
    function trim(s) { sub(/^[ \t]+/, "", s); sub(/[ \t]+$/, "", s); return s }
    function value(s) {
      sub(/^[^:]*:/, "", s); sub(/[ \t]+#.*$/, "", s); s = trim(s)
      if (s ~ /^".*"$/ || s ~ /^\047.*\047$/) s = substr(s, 2, length(s) - 2)
      return s
    }
    function finish() {
      # A whole step in flow style (`- {uses: ..., with: {...}}`) cannot be read: report it.
      if (inStep && flowStep && stepText ~ /google-github-actions\/auth@/) printf "@flow|%s||\n", job
      else if (inStep && uses ~ /^google-github-actions\/auth@/) {
        if (flow) printf "@flow|%s||\n", job
        else printf "%s|%s|%s\n", job, wip, sa
      }
      inStep = 0; uses = ""; wip = ""; sa = ""; inWith = 0; flow = 0; flowStep = 0; stepText = ""
    }
    # CRLF and LF line endings are equivalent YAML.
    { sub(/\r$/, "") }
    /^[ \t]*#/ || /^[ \t]*$/ { next }
    /^jobs:/ { injobs = 1; next }
    !injobs { next }
    /^[^ ]/ { finish(); injobs = 0; next }
    {
      line = $0; ind = indent(line); body = trim(line)
      if (ind == 2 && body ~ /^[A-Za-z0-9_-]+:/) { finish(); job = body; sub(/:.*/, "", job); stepsInd = -1; stepInd = -1; next }
      if (body ~ /^steps:/) { stepsInd = ind; stepInd = -1; next }
      if (stepsInd < 0) next
      # YAML allows the sequence at the indent of `steps:` itself.
      if (ind < stepsInd || (ind == stepsInd && body !~ /^- /)) { finish(); stepsInd = -1; next }
      if (body ~ /^- /) {
        if (stepInd < 0) stepInd = ind
        if (ind == stepInd) {
          finish(); inStep = 1; body = trim(substr(body, 2)); ind += 2
          if (body ~ /^\{/) flowStep = 1
        }
      }
      if (!inStep) next
      stepText = stepText " " body
      if (ind == stepInd + 2) {
        inWith = 0
        if (body ~ /^uses:/) uses = value(body)
        else if (body ~ /^with:[ \t]*(#.*)?$/) inWith = 1
        else if (body ~ /^with:/) flow = 1
        next
      }
      if (inWith && ind > stepInd + 2) {
        if (body ~ /^workload_identity_provider:/) wip = value(body)
        else if (body ~ /^service_account:/) sa = value(body)
      }
    }
    END { finish() }
  ' "$1"
}

plan_steps=$(steps "$plan") || fail 'cannot parse the plan workflow'
apply_steps=$(steps "$apply") || fail 'cannot parse the apply workflow'
# Flow-style `with` is not parsed here; refuse rather than read empty coordinates.
case "
$plan_steps
$apply_steps" in *'
@flow|'*) fail 'an auth step has a flow-style or inline `with`; write it as a block map' ;; esac
if [ "$mode" != check ]; then
  literal=0; expression=0
  while IFS='|' read -r job wip sa; do
    for coordinate in "$wip" "$sa"; do
      case "$coordinate" in
        '') ;;
        *'${{'*) expression=1 ;;
        *) literal=1 ;;
      esac
    done
  done <<LIST
$plan_steps
$apply_steps
LIST
  if [ "$mode" = literals ]; then [ "$literal" = 1 ]; else [ "$literal$expression" = 11 ]; fi
  exit $?
fi
[ -n "$plan_steps" ] || no 'the plan workflow has no google-github-actions/auth step'
[ -n "$apply_steps" ] || no 'the apply workflow has no google-github-actions/auth step'

for kind in plan apply; do
  eval "list=\$${kind}_steps"
  while IFS="|" read -r job wip sa; do
    [ -n "$wip" ] && [ -n "$sa" ] || no "$kind job $job has an auth step without a literal workload_identity_provider and service_account"
    case "$wip$sa" in *'${{'*) no "$kind job $job passes a workflow expression, not a literal" ;; esac
    printf '%s' "$wip" | grep -Eq '^projects/[^/[:space:]]+/locations/global/workloadIdentityPools/[^/[:space:]]+/providers/[^/[:space:]]+$' ||
      no "$kind job $job has a workload_identity_provider that is not a full provider path"
    printf '%s' "$sa" | grep -Eq '^[^@[:space:]]+@[^@[:space:]]+$' ||
      no "$kind job $job has a service_account that is not an email address"
  done <<LIST
$list
LIST
done

# Plan must never authenticate as apply: no shared provider or service account.
plan_ids=$(printf '%s\n' "$plan_steps" | awk -F '|' '{print $2; print $3}')
apply_ids=$(printf '%s\n' "$apply_steps" | awk -F '|' '{print $2; print $3}')
for id in $plan_ids; do
  printf '%s\n' "$apply_ids" | grep -Fxq -- "$id" &&
    no 'a plan job authenticates with a provider or service account an apply job also uses'
done
exit 0
