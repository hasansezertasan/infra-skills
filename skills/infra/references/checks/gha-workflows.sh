#!/bin/sh
# Verify the supported template shape before setup can skip workflow creation.
# This is conservative textual evidence, not a general YAML/expression parser.
set -eu
[ "$#" -le 1 ] || exit 2
required_leaf=${1:-}
[ "$#" = 0 ] || [ -n "$required_leaf" ] || {
  echo 'CANNOT VERIFY: the requested provider is empty' >&2
  exit 2
}
case "$required_leaf" in
  *[!a-z0-9-]*) echo 'CANNOT VERIFY: invalid requested provider' >&2; exit 2 ;;
esac
[ -n "${INFRA_REFERENCES:-}" ] &&
  [ -r "$INFRA_REFERENCES/templates/terraform-apply.yml" ] || {
    echo 'CANNOT VERIFY: export INFRA_REFERENCES per references/config.md' >&2
    exit 2
  }
root=$(git --no-optional-locks rev-parse --show-toplevel) || exit 2
cd "$root"
plan=.github/workflows/terraform-plan.yml
apply=.github/workflows/terraform-apply.yml
helper=.github/scripts/terraform-destroy.cjs
[ -r "$INFRA_REFERENCES/templates/terraform-destroy.cjs" ] || exit 2
git cat-file -e "HEAD:$helper" 2>/dev/null || exit 1
dirty=$(git --no-optional-locks status --porcelain -- "$helper") || exit 2
[ -z "$dirty" ] || exit 1
cmp -s "$helper" "$INFRA_REFERENCES/templates/terraform-destroy.cjs" || exit 1
for file in "$plan" "$apply"; do
  git cat-file -e "HEAD:$file" 2>/dev/null || exit 1
  dirty=$(git --no-optional-locks status --porcelain -- "$file") || exit 2
  [ -z "$dirty" ] || exit 1
  # Only the templates' block layout is supported; aliases and duplicate roots
  # cannot borrow evidence from an inactive declaration.
  awk '
    /^[[:space:]]*#/ {next}
    /^[[:space:]]*["\047].*["\047]:/ {exit 1}
    /TF_CLI_ARGS/ {exit 1}
    /(^|[[:space:]:,{\[])[&*][^[:space:]&*]/ {exit 1}
    /^[^[:space:]#]/ {key=$0; sub(/:.*/, "", key); if (++seen[key] > 1) exit 1}
  ' "$file" || exit 1
  [ "$(grep -Ec '^on:[[:space:]]*$' "$file" || true)" = 1 ] || exit 1
  [ "$(grep -Ec '^jobs:[[:space:]]*$' "$file" || true)" = 1 ] || exit 1
done
sh "$INFRA_REFERENCES/checks/workflow-routing.sh" || exit $?
# With no HCP leaf and no route step (any key order) a workflow is unrouted: workflow-routing.sh
# has verified its filter outputs and plan guards exactly, and every leaf runs without a gate.
has_hcp=$(sh "$INFRA_REFERENCES/checks/leaf-routing.sh" | jq -r '.has_hcp') || exit 2
unrouted() {
  [ "$has_hcp" = false ] || return 1
  ! tr -d '\r' < "$1" | sed 's/^      - /        /' | grep -Eq '^        id: route[[:space:]]*$'
}
plan_unrouted=false; apply_unrouted=false
! unrouted "$plan" || plan_unrouted=true
! unrouted "$apply" || apply_unrouted=true
section() {
  awk -v key="$2" '
    {sub(/\r$/, "")}
    /^[^[:space:]#]/ {inside=($0 == key ":")}
    inside && $0 !~ /^[[:space:]]*#/ {print}
  ' "$1"
}
job() {
  section "$1" jobs | awk -v name="$2" '
    /^  [^[:space:]#]/ {inside=($0 == "  " name ":")}
    inside {print}
  '
}
step() {
  awk -v name="$1" '
    /^      - / {inside=($0 == "      - name: " name)}
    inside && NF {sub(/[[:space:]]+$/, ""); print}
  '
}
run_body() {
  awk '
    /^        run:/ {inside=1}
    inside {print}
  '
}
active_yaml() {
  # Supported single-line scalars: retain hashes in quoted values, omit inline comments.
  awk '
    /^[[:space:]]*#/ {next}
    {
      single=0; double=0; escaped=0
      for (i=1; i<=length($0); i++) {
        char=substr($0, i, 1)
        if (double && escaped) {escaped=0; continue}
        if (double && char == "\\") {escaped=1; continue}
        if (!double && char == "\047") {
          if (single && substr($0, i+1, 1) == "\047") {i++; continue}
          single=!single; continue
        }
        if (!single && char == "\"") {double=!double; continue}
        if (!single && !double && char == "#" && (i == 1 || substr($0, i-1, 1) ~ /[[:space:]]/)) {
          $0=substr($0, 1, i-1); break
        }
      }
      print
    }
  '
}
apply_events=$(section "$apply" on)
dispatch_gate=false
if awk -F '|' '
  function clean(v) { gsub(/^[[:space:]`]+|[[:space:]`]+$/, "", v); return tolower(v) }
  /^<!-- infra:decisions start -->[[:space:]]*$/ { if (in_table || ++starts > 1) bad=1; in_table=1; next }
  /^<!-- infra:decisions end -->[[:space:]]*$/ { if (!in_table || ++ends > 1) bad=1; in_table=0; next }
  !in_table { next }
  clean($2) == "apply gate" && clean($3) == "dispatch" && clean($4) == "locked" {found=1}
  END {exit !(found && !bad && !in_table && starts == 1 && ends == 1)}
' README.md 2>/dev/null; then
  dispatch_gate=true
fi
if [ "$dispatch_gate" = true ]; then
  printf '%s\n' "$apply_events" | grep -q '^  push:$' && exit 1
else
  printf '%s\n' "$apply_events" | grep -q '^  push:$' || exit 1
  printf '%s\n' "$apply_events" | grep -Fxq '    branches: [main]' || exit 1
fi
printf '%s\n' "$apply_events" | grep -q '^  workflow_dispatch:$' || exit 1
printf '%s\n' "$apply_events" | awk '
  /^  [^[:space:]]/ && $0 != "  push:" && $0 != "  workflow_dispatch:" {exit 1}
  /^  [^[:space:]]/ {event=$0}
  /^    [^[:space:]]/ && ($0 != "    branches: [main]" || event != "  push:") {exit 1}
  /^      [^[:space:]]/ {exit 1}
' || exit 1
concurrency=$(section "$apply" concurrency)
printf '%s\n' "$concurrency" | grep -Fxq '  group: terraform-apply-${{ github.ref }}' || exit 1
printf '%s\n' "$concurrency" | grep -Fxq '  cancel-in-progress: false' || exit 1
# Duplicate nested declarations must not override the lines checked above.
for block in "$apply_events" "$concurrency"; do
  printf '%s\n' "$block" | awk '
    /^[[:space:]]*$/ {next}
    {key=$0; sub(/:.*/, "", key); if (++seen[key] > 1) exit 1}
  ' || exit 1
done
plan_events=$(section "$plan" on)
printf '%s\n' "$plan_events" | grep -q '^  pull_request:$' || exit 1
printf '%s\n' "$plan_events" | grep -q '^  workflow_dispatch:$' || exit 1
changes=$(job "$plan" changes)
printf '%s\n' "$changes" | grep -Eq "^    (\\?|[\"']?(if|needs|continue-on-error)[\"']?[[:space:]]*:)" && exit 1
# A step's keys may come in any order: print the step's block with the dash turned to indent.
filter=$(printf '%s\n' "$changes" | awk '
  function flush() { if (block ~ /(^|\n)        uses: dorny\/paths-filter@/) printf "%s", block }
  /^      - / {flush(); block=""; sub(/^      - /, "        ")}
  /^      - |^        |^          / {block=block $0 "\n"}
  END {flush()}
')
[ "$(printf '%s\n' "$filter" | grep -c '^        id: filter$' || true)" = 1 ] || exit 1
[ "$(printf '%s\n' "$filter" | grep -c '^        if:' || true)" = 1 ] || exit 1
printf '%s\n' "$filter" | grep -Fxq "        if: github.event_name == 'pull_request'" || exit 1
expected_guard=$(job "$INFRA_REFERENCES/templates/terraform-apply.yml" apply-cloudflare |
  step "Refuse to apply a commit that is not main's tip")
[ -n "$expected_guard" ] || exit 2
expected_destroy=$(job "$INFRA_REFERENCES/templates/terraform-apply.yml" apply-cloudflare |
  step 'Refuse destructive apply without opt-in')
[ -n "$expected_destroy" ] || exit 2
expected_apply_run=$(job "$INFRA_REFERENCES/templates/terraform-apply.yml" apply-cloudflare |
  step 'Terraform Apply' | run_body)
[ -n "$expected_apply_run" ] || exit 2
section "$apply" jobs | awk '
  /^  [^[:space:]]/ {key=$0; sub(/:.*/, "", key); if (++seen[key] > 1) exit 1}
' || exit 1
names=$(section "$apply" jobs | sed -n 's/^  \(apply-[a-z0-9-]*\):$/\1/p')
for leaf in cloudflare github $required_leaf; do
  printf '%s\n' "$names" | grep -Fxq "apply-$leaf" || exit 1
done
for name in $names; do
  leaf=${name#apply-}
  block=$(job "$apply" "$name")
  [ "$(printf '%s\n' "$block" | grep -c '^    environment:' || true)" = 1 ] || exit 1
  apply_env=$(sh "$INFRA_REFERENCES/checks/apply-environment.sh" "$leaf") || exit 2
  printf '%s\n' "$block" | grep -Fxq "    environment: $apply_env" || exit 1
  apply_step=$(printf '%s\n' "$block" | step 'Terraform Apply')
  printf '%s\n' "$block" | grep -Eq '^    continue-on-error:' && exit 1
  if [ "$apply_unrouted" = true ]; then
    # Every push to main applies every leaf: no job-level needs or if may skip one.
    printf '%s\n' "$block" | grep -Eq "^    (\\?|[\"']?(needs|if)[\"']?[[:space:]]*:)" && exit 1
    # A flow mapping or an explicit, quoted or merge key could carry a guard unseen here.
    printf '%s\n' "$block" | awk 'NR == 1 || /^[[:space:]]*(#|$)/ {next} !seen++ && !/^    [A-Za-z][A-Za-z0-9_-]*:([[:space:]]|$)/ {bad=1} !/^(     |    - )/ && !/^    [A-Za-z][A-Za-z0-9_-]*:([[:space:]]|$)/ {bad=1} END {exit !bad}' && exit 1
  else
    [ "$(printf '%s\n' "$block" | grep -c '^    needs:' || true)" = 1 ] || exit 1
    printf '%s\n' "$block" | grep -Fxq '    needs: changes' || exit 1
    condition="    if: needs.changes.outputs.$leaf == 'true'"
    bracket="    if: needs.changes.outputs['$leaf'] == 'true'"
    printf '%s\n' "$block" | grep -Fxq "$condition" ||
      printf '%s\n' "$block" | grep -Fxq "$bracket" || exit 1
  fi
  printf '%s\n' "$apply_step" | grep -Eq '^        (if|continue-on-error):' && exit 1
  [ "$(printf '%s\n' "$block" | grep -Fc '      - name: Terraform Apply')" = 1 ] || exit 1
  guard=$(printf '%s\n' "$block" | step "Refuse to apply a commit that is not main's tip")
  [ "$guard" = "$expected_guard" ] || exit 1
  destroy=$(printf '%s\n' "$block" | step 'Refuse destructive apply without opt-in')
  wanted_destroy=$(printf '%s\n' "$expected_destroy" | sed "s/leaf: 'cloudflare'/leaf: '$leaf'/")
  [ "$destroy" = "$wanted_destroy" ] || exit 1
  saved_plan=$(printf '%s\n' "$block" | step 'Terraform Plan')
  printf '%s\n' "$saved_plan" | grep -Fxq "        working-directory: terraform/$leaf" || exit 1
  printf '%s\n' "$saved_plan" | grep -Fxq '        run: terraform plan -lock=true -refresh=true -no-color -out=tfplan' || exit 1
  expected_saved_plan=$(job "$INFRA_REFERENCES/templates/terraform-apply.yml" apply-cloudflare |
    step 'Terraform Plan' | run_body)
  actual_saved_plan=$(printf '%s\n' "$saved_plan" | run_body)
  [ "$actual_saved_plan" = "$expected_saved_plan" ] || exit 1
  printf '%s\n' "$saved_plan" | grep -Eq '^        (if|continue-on-error):' && exit 1
  printf '%s\n' "$apply_step" | grep -Fxq "        working-directory: terraform/$leaf" || exit 1
  actual_apply_run=$(printf '%s\n' "$apply_step" | run_body)
  [ "$actual_apply_run" = "$expected_apply_run" ] || exit 1
  printf '%s\n' "$block" | grep -Fxq '      pull-requests: read' || exit 1
  printf '%s\n' "$block" | awk '
    /^      - / {
      if (state == 1 && $0 != "      - name: Refuse destructive apply without opt-in") exit 1
      if (state == 2 && $0 != "      - name: Refuse to apply a commit that is not main\047s tip") exit 1
      if (state == 3 && $0 != "      - name: Terraform Apply") exit 1
    }
    /      - name: Terraform Plan/ {if (++plan != 1) exit 1; state=1}
    /      - name: Refuse destructive apply without opt-in/ {if (state != 1 || ++destroy != 1) exit 1; state=2}
    /      - name: Refuse to apply a commit that is not main/ {if (state != 2 || ++guard != 1) exit 1; state=3}
    /      - name: Terraform Apply/ {if (state != 3) exit 1; state=4}
    END {if (guard != 1 || plan != 1 || destroy != 1 || state != 4) exit 1}
  ' || exit 1
  plan_job=$(job "$plan" "plan-$leaf")
  [ -n "$plan_job" ] || exit 1
  # Only read-only credentials may reach branch plans. No environment is allowed.
  printf '%s\n' "$plan_job" | grep -Eq '^    environment:' && exit 1
  # Only dot-form secret access is supported; bracket/whole-context forms are ambiguous.
  printf '%s\n' "$plan_job" | sed -E 's/secrets\.[A-Za-z_][A-Za-z0-9_]*//g' |
    grep -Eq '(^|[^A-Za-z0-9_])secrets([^A-Za-z0-9_]|$)' && exit 1
  printf '%s\n' "$plan_job" | grep -Eq 'secrets[[:space:]]*\[' && exit 1
  # The write credentials' names come from the README secret_names map (defaults otherwise).
  cf_read=$(sh "$INFRA_REFERENCES/checks/secret-name.sh" cloudflare_read_token) || exit 2
  cf_write=$(sh "$INFRA_REFERENCES/checks/secret-name.sh" cloudflare_write_token) || exit 2
  gh_read_id=$(sh "$INFRA_REFERENCES/checks/secret-name.sh" github_read_app_id) || exit 2
  gh_read_installation=$(sh "$INFRA_REFERENCES/checks/secret-name.sh" github_read_installation_id) || exit 2
  gh_read_pem=$(sh "$INFRA_REFERENCES/checks/secret-name.sh" github_read_pem) || exit 2
  gh_write_id=$(sh "$INFRA_REFERENCES/checks/secret-name.sh" github_write_app_id) || exit 2
  gh_write_installation=$(sh "$INFRA_REFERENCES/checks/secret-name.sh" github_write_installation_id) || exit 2
  gh_write_pem=$(sh "$INFRA_REFERENCES/checks/secret-name.sh" github_write_pem) || exit 2
  printf '%s\n' "$plan_job" | grep -Eiq "secrets\\.($cf_write|$gh_write_id|$gh_write_installation|$gh_write_pem)([^A-Za-z0-9_]|\$)" && exit 1
  plan_step=$(printf '%s\n' "$plan_job" | step 'Terraform Plan')
  flags='-lock=false'
  [ "$leaf" != github ] || flags='-lock=false -refresh=false'
  printf '%s\n' "$plan_step" | grep -Fxq "          terraform plan $flags -no-color -out=tfplan 2>&1 | tee plan.txt" || exit 1
  # Cross-check provider credentials against their tier. Public backend coordinates
  # intentionally use environment overrides; effective IAM/trust is reviewed by HUMAN.
  case "$leaf" in
    cloudflare)
      inventory=$(jq -nc --arg read "$cf_read" --arg write "$cf_write" \
        '[{name: $read, scope: "plan"}, {name: $write, scope: "apply"}]') || exit 2 ;;
    github)
      # The App ID and installation ID are public: a job may take them from `vars.` instead.
      inventory=$(jq -nc --arg rid "$gh_read_id" --arg rin "$gh_read_installation" --arg rpem "$gh_read_pem" \
        --arg wid "$gh_write_id" --arg win "$gh_write_installation" --arg wpem "$gh_write_pem" \
        '[{name: $rid, scope: "plan", var_ok: true}, {name: $rin, scope: "plan", var_ok: true},
          {name: $rpem, scope: "plan"}, {name: $wid, scope: "apply", var_ok: true},
          {name: $win, scope: "apply", var_ok: true}, {name: $wpem, scope: "apply"}]') || exit 2 ;;
    *)
      if [ "${NEW_PROVIDER:-}" = "$leaf" ] && [ -n "${NEW_PROVIDER_SECRETS:-}" ]; then
        inventory=$NEW_PROVIDER_SECRETS
      else
        inventory=$(printf '%s' "${ADDITIONAL_PROVIDER_SECRETS:-[]}" | jq -ce --arg leaf "$leaf" '
          [.[] | select(.name == $leaf)] | select(length == 1) | .[0].credential_secrets') || {
          echo "CANNOT VERIFY: missing credential inventory for $leaf" >&2; exit 2;
        }
      fi
      ;;
  esac
  case "$leaf" in
    cloudflare|github) inventory=$(printf '%s' "$inventory" | jq -c 'map(. + {required: true})') || exit 2 ;;
  esac
  printf '%s' "$inventory" | jq -e '
    type == "array" and all(.[];
      (.name | type == "string" and test("^[A-Za-z_][A-Za-z0-9_]*$"))
      and (.scope == "plan" or .scope == "apply") and (.required | type == "boolean"))
    and length == (map(.name | ascii_upcase) | unique | length)' >/dev/null || exit 1
  for tier in plan apply; do
    tier_job=$(job "$([ "$tier" = plan ] && printf '%s' "$plan" || printf '%s' "$apply")" "$tier-$leaf" | active_yaml)
    # Credential expressions must be direct references, as in the shipped templates.
    # Reject wrappers/fallbacks rather than partially parse format strings or nested braces.
    printf '%s\n' "$tier_job" | sed -E 's/\$\{\{[[:space:]]*secrets\.[A-Za-z_][A-Za-z0-9_]*[[:space:]]*\}\}//g' |
      grep -Eq '(^|[^A-Za-z0-9_])secrets([^A-Za-z0-9_]|$)' && exit 1
    references=$(printf '%s\n' "$tier_job" | grep -Eo 'secrets\.[A-Za-z_][A-Za-z0-9_]*' |
      cut -d . -f 2 | tr '[:lower:]' '[:upper:]' || true)
    printf '%s\n' "$references" | while IFS= read -r secret; do
      [ -n "$secret" ] || continue
      case "$secret" in
        GCP_WORKLOAD_IDENTITY_PROVIDER|GCP_SERVICE_ACCOUNT|AWS_ROLE_ARN|AZURE_CLIENT_ID|AZURE_TENANT_ID|AZURE_SUBSCRIPTION_ID) continue ;;
        # The state keys are the backend credential only for an S3-compatible store; anywhere
        # else they must match a declared inventory secret of the right tier.
        STATE_ACCESS_KEY_ID|STATE_SECRET_ACCESS_KEY)
          if [ "${STATE_BACKEND:-}" = s3 ] && [ -n "${STATE_ENDPOINT:-}" ]; then continue; fi ;;
      esac
      printf '%s' "$inventory" | jq -e --arg name "$secret" --arg tier "$tier" '
        any(.[]; (.name | ascii_upcase) == $name and .scope == $tier)' >/dev/null || exit 1
    done || exit 1
    # An S3-compatible state store has no OIDC. The state keys go to `terraform init` explicitly,
    # which beats any AWS_* environment, so an AWS provider in the same job keeps its own
    # credentials. Accept exactly the prescribed form: one init step, one env mapping, each key
    # once, and the one run line that passes both.
    if [ "${STATE_BACKEND:-}" = s3 ] && [ -n "${STATE_ENDPOINT:-}" ]; then
      [ "$(printf '%s\n' "$tier_job" | grep -c '^      - name: Terraform Init$' || true)" = 1 ] || exit 1
      init=$(printf '%s\n' "$tier_job" | step 'Terraform Init')
      [ "$(printf '%s\n' "$init" | grep -c '^        env:$' || true)" = 1 ] || exit 1
      [ "$(printf '%s\n' "$init" | grep -c '^        run:' || true)" = 1 ] || exit 1
      for key in STATE_ACCESS_KEY_ID STATE_SECRET_ACCESS_KEY; do
        [ "$(printf '%s\n' "$init" | grep -c "^          $key:" || true)" = 1 ] || exit 1
        printf '%s\n' "$init" | grep -Fxq "          $key: \${{ secrets.$key }}" || exit 1
      done
      printf '%s\n' "$init" | grep -Fxq '        run: terraform init -backend-config="access_key=$STATE_ACCESS_KEY_ID" -backend-config="secret_key=$STATE_SECRET_ACCESS_KEY"' || exit 1
      # `-backend-config` values are written into `.terraform/` and into every saved plan
      # (`tfplan`), so a job that holds the state keys must not upload any artifact.
      printf '%s\n' "$tier_job" | grep -Fq 'upload-artifact' && exit 1
    fi
    # Variables count only as a direct `${{ vars.NAME }}`. Unlike secrets, other uses stay legal
    # (the templates write `vars.TF_GITHUB_OWNER || ...`) but never satisfy a credential, so a
    # quoted string such as `${{ 'vars.NAME' }}` or an unbraced `if:` is no reference. Names
    # compare uppercased, since GitHub contexts are case-insensitive.
    variables=$(printf '%s\n' "$tier_job" |
      grep -Eo '\$\{\{[[:space:]]*vars\.[A-Za-z_][A-Za-z0-9_]*[[:space:]]*\}\}' |
      sed -E 's/^.*vars\.([A-Za-z0-9_]+)[[:space:]]*\}\}$/\1/' | tr '[:lower:]' '[:upper:]' || true)
    printf '%s' "$inventory" | jq -r --arg tier "$tier" '
      .[] | select(.scope == $tier and .required == true)
      | "\(.name | ascii_upcase) \(.var_ok // false)"' |
      while IFS=' ' read -r secret var_ok; do
        printf '%s\n' "$references" | grep -Fxq "$secret" && continue
        [ "$var_ok" = true ] && printf '%s\n' "$variables" | grep -Fxq "$secret" && continue
        exit 1
      done || exit 1
  done
  [ "$(printf '%s\n' "$plan_job" | grep -c '^    needs:' || true)" = 1 ] || exit 1
  printf '%s\n' "$plan_job" | grep -Fxq '    needs: changes' || exit 1
  fork_guard=" && (github.event_name != 'pull_request' || github.event.pull_request.head.repo.full_name == github.repository)"
  # The expression may be written on one line or as a folded or literal block scalar.
  condition=$(printf '%s\n' "$plan_job" | awk -f "$INFRA_REFERENCES/checks/job-if.awk")
  [ "$condition" = "needs.changes.outputs.$leaf == 'true'$fork_guard" ] ||
    [ "$condition" = "needs.changes.outputs['$leaf'] == 'true'$fork_guard" ] || exit 1
  [ "$(printf '%s\n' "$plan_job" | grep -c '^    if:' || true)" = 1 ] || exit 1
  case "$leaf" in [0-9]*) accessor="['$leaf']" ;; *) accessor=.$leaf ;; esac
  if [ "$plan_unrouted" = true ]; then
    # No path filter runs on workflow_dispatch, so the output must plan every leaf then.
    output="      $leaf: \${{ github.event_name == 'workflow_dispatch' || steps.filter.outputs$accessor == 'true' }}"
    bracket="      $leaf: \${{ github.event_name == 'workflow_dispatch' || steps.filter.outputs['$leaf'] == 'true' }}"
    printf '%s\n' "$changes" | grep -Fxq "$output" ||
      printf '%s\n' "$changes" | grep -Fxq "$bracket" || exit 1
  else
    output="      $leaf: \${{ steps.route.outputs$accessor }}"
    printf '%s\n' "$changes" | grep -Fxq "$output" || exit 1
  fi
  [ "$(printf '%s\n' "$changes" | grep -c "^      $leaf:" || true)" = 1 ] || exit 1
  leaf_filter=$(printf '%s\n' "$filter" | awk -v name="$leaf" '
    /^            [^[:space:]]/ {inside=($0 == "            " name ":")}
    inside {print}
  ')
  printf '%s\n' "$leaf_filter" | grep -Fxq "              - '.github/workflows/terraform-*.yml'" || exit 1
  printf '%s\n' "$leaf_filter" | grep -Fxq "              - '.github/scripts/terraform-destroy.cjs'" || exit 1
  pr_plan=$(printf '%s\n' "$plan_job" | step 'Terraform Plan')
  printf '%s\n' "$pr_plan" | grep -Fxq '        id: plan' || exit 1
  printf '%s\n' "$pr_plan" | grep -Fxq "        working-directory: terraform/$leaf" || exit 1
  printf '%s\n' "$pr_plan" | grep -Eq '^        (if|continue-on-error):' && exit 1
  template_leaf=cloudflare
  [ "$leaf" != github ] || template_leaf=github
  expected_plan_body=$(job "$INFRA_REFERENCES/templates/terraform-plan.yml" "plan-$template_leaf" |
    step 'Terraform Plan' | run_body)
  actual_plan_body=$(printf '%s\n' "$pr_plan" | run_body)
  [ "$actual_plan_body" = "$expected_plan_body" ] || exit 1
  inventory=$(printf '%s\n' "$plan_job" | step 'Summarize Destructive Changes')
  expected_inventory=$(job "$INFRA_REFERENCES/templates/terraform-plan.yml" plan-cloudflare |
    step 'Summarize Destructive Changes' | sed "s/cloudflare/$leaf/g")
  [ "$inventory" = "$expected_inventory" ] || exit 1
  report=$(printf '%s\n' "$plan_job" | step 'Post Plan to PR')
  expected_report=$(job "$INFRA_REFERENCES/templates/terraform-plan.yml" plan-cloudflare |
    step 'Post Plan to PR' | sed "s/cloudflare/$leaf/g")
  [ "$report" = "$expected_report" ] || exit 1
  status=$(printf '%s\n' "$plan_job" | step 'Check Plan Status')
  expected_status=$(job "$INFRA_REFERENCES/templates/terraform-plan.yml" plan-cloudflare |
    step 'Check Plan Status')
  [ "$status" = "$expected_status" ] || exit 1
  printf '%s\n' "$plan_job" | awk '
    /^      - / {
      if (state == 1 && $0 != "      - name: Summarize Destructive Changes") exit 1
      if (state == 2 && $0 != "      - name: Post Plan to PR") exit 1
      if (state == 3 && $0 != "      - name: Check Plan Status") exit 1
    }
    /      - name: Terraform Plan/ {if (++plan != 1) exit 1; state=1}
    /      - name: Summarize Destructive Changes/ {if (state != 1 || ++inventory != 1) exit 1; state=2}
    /      - name: Post Plan to PR/ {if (state != 2 || ++report != 1) exit 1; state=3}
    /      - name: Check Plan Status/ {if (state != 3 || ++status != 1) exit 1; state=4}
    END {if (plan != 1 || inventory != 1 || report != 1 || status != 1 || state != 4) exit 1}
  ' || exit 1
done
echo 'READY: read-tier unlocked plans and production applies converge every leaf with destructive opt-in; HUMAN IAM review is still required'
