#!/bin/sh
# Verify the apply environments gate object-storage applies.
# Usage: gha-apply-gate.sh [leaf]. With a leaf, checks only that leaf's apply
# environment; without one, checks every distinct environment used by the
# object-storage leaves. A leaf's environment is `production` unless the README
# `apply_environments` map (APPLY_ENVIRONMENTS) names another. Without a map, only
# `production` is checked and no routing is read.
# Exit 0 = gated, 1 = not gated, 2 = cannot verify. Run from the repository root.
#
# A main-only deployment branch policy is required on every plan: it stops other
# branches from running a job in the environment. Required reviewers are required where
# GitHub offers them to this repository (public repos, Enterprise orgs). Elsewhere the
# API rejects them, so a locked `Apply gate` row in the README Decisions table naming
# `merge-approval` or `dispatch` records the human gate instead.
set -eu
[ -n "${REPO:-}" ] || { echo 'CANNOT VERIFY: REPO is required' >&2; exit 2; }
leaf=${1:-}
no_map=false
case ${APPLY_ENVIRONMENTS-'{}'} in '{}'|'') no_map=true ;; esac
if [ "$no_map" = false ]; then
  [ -n "${INFRA_REFERENCES:-}" ] || { echo 'CANNOT VERIFY: INFRA_REFERENCES is required' >&2; exit 2; }
fi

# Check one environment; exits with the gate status, so callers run it in a subshell.
check_environment() {
  env=$1
  env_err=$(mktemp)
  env_json=$(gh api "repos/$REPO/environments/$env" 2>"$env_err") || {
    if grep -Eq "HTTP 404|Not Found" "$env_err"; then
      rm -f "$env_err"
      echo "UNSAFE: $env environment does not exist" >&2
      exit 1
    fi
    rm -f "$env_err"
    echo "CANNOT VERIFY: $env environment could not be read" >&2
    exit 2
  }
  rm -f "$env_err"
  printf '%s\n' "$env_json" | jq -e '.protection_rules | type == "array"' >/dev/null 2>&1 || {
    echo 'CANNOT VERIFY: malformed environment response' >&2
    exit 2
  }
  printf '%s\n' "$env_json" | jq -e '
    .deployment_branch_policy.custom_branch_policies == true and
    .deployment_branch_policy.protected_branches == false
  ' >/dev/null || {
    echo "UNSAFE: $env environment needs a custom deployment branch policy" >&2
    exit 1
  }
  policies=$(gh api "repos/$REPO/environments/$env/deployment-branch-policies" 2>/dev/null) || {
    echo 'CANNOT VERIFY: deployment branch policies could not be read' >&2
    exit 2
  }
  printf '%s\n' "$policies" | jq -e '
    [.branch_policies[]? | {name, type: (.type // "branch")}] == [{name: "main", type: "branch"}]
  ' >/dev/null 2>&1 || {
    echo "UNSAFE: $env deployment branch policy must allow exactly main" >&2
    exit 1
  }
  if printf '%s\n' "$env_json" | jq -e '
    any(.protection_rules[]; .type == "required_reviewers" and ((.reviewers // []) | length > 0))
  ' >/dev/null; then
    echo "GATED: main-only $env environment with required reviewers"
    exit 0
  fi
  visibility=$(gh api "repos/$REPO" -q .visibility 2>/dev/null) || {
    echo 'CANNOT VERIFY: repository visibility could not be read' >&2
    exit 2
  }
  # User-owned repositories have no org endpoint (404) and cannot be on Enterprise.
  org_err=$(mktemp)
  plan_raw=$(gh api "orgs/${REPO%%/*}" -q '.plan.name // empty' 2>"$org_err") || {
    if grep -Eq "HTTP 404|Not Found" "$org_err"; then
      plan_raw=unknown
    else
      rm -f "$org_err"
      echo 'CANNOT VERIFY: organization plan could not be read' >&2
      exit 2
    fi
  }
  rm -f "$org_err"
  plan=$(printf '%s' "$plan_raw" | tr '[:upper:]' '[:lower:]')
  [ -n "$plan" ] || plan=unknown
  if [ "$visibility" = public ] || [ "$plan" = enterprise ]; then
    echo "UNSAFE: required reviewers are available here; add them to the $env environment" >&2
    exit 1
  fi
  awk -F '|' '
    function clean(v) { gsub(/^[[:space:]`]+|[[:space:]`]+$/, "", v); return tolower(v) }
    /^<!-- infra:decisions start -->[[:space:]]*$/ { if (in_table || ++starts > 1) bad=1; in_table=1; next }
    /^<!-- infra:decisions end -->[[:space:]]*$/ { if (!in_table || ++ends > 1) bad=1; in_table=0; next }
    !in_table { next }
    clean($2) == "apply gate" && (clean($3) == "merge-approval" || clean($3) == "dispatch") &&
      clean($4) == "locked" { found=1 }
    END { exit !(found && !bad && !in_table && starts == 1 && ends == 1) }' README.md 2>/dev/null || {
    echo 'UNSAFE: no required reviewers and no locked "Apply gate" decision (merge-approval or dispatch)' >&2
    exit 1
  }
  echo "GATED: main-only $env environment with a recorded apply gate"
}

if [ -n "$leaf" ]; then
  if [ "$no_map" = true ]; then
    environments=production
  else
    environments=$(sh "$INFRA_REFERENCES/checks/apply-environment.sh" "$leaf") || exit 2
  fi
elif [ "$no_map" = true ]; then
  environments=production
else
  routing=$(sh "$INFRA_REFERENCES/checks/leaf-routing.sh") || exit 2
  leaves=$(printf '%s' "$routing" | jq -r '.effective | to_entries[] | select(.value == "object-storage") | .key') || exit 2
  environments=
  for each in $leaves; do
    name=$(sh "$INFRA_REFERENCES/checks/apply-environment.sh" "$each") || exit 2
    environments="$environments $name"
  done
  environments=$(printf '%s\n' $environments | sort -u)
  [ -n "$environments" ] || { echo 'CANNOT VERIFY: no object-storage leaves to check' >&2; exit 2; }
fi
status=0
for each in $environments; do
  code=0
  (check_environment "$each") || code=$?
  case $code in
    0) ;;
    1) status=1 ;;
    *) [ "$status" = 1 ] || status=2 ;;
  esac
done
exit "$status"
