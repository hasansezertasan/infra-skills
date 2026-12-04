#!/bin/sh
# Print the Actions secret (or variable) name behind a logical credential key: the key's
# entry in the README `secret_names` map (exported as SECRET_NAMES), else the default.
# Usage: secret-name.sh <key>, or --all for every resolved name (one per line).
# GitHub stores names uppercased, so every resolved name is printed uppercased.
# Keys: cloudflare_read_token cloudflare_write_token github_read_app_id
# github_read_installation_id github_read_pem github_write_app_id
# github_write_installation_id github_write_pem. Exit 2 = invalid config or unknown key;
# public names only.
set -eu
LC_ALL=C; export LC_ALL  # byte-wise ranges, so only ASCII letters match
fail() { echo "CANNOT VERIFY secret names: $1" >&2; exit 2; }
command -v jq >/dev/null 2>&1 || fail 'jq is required'
want=${1:-}
[ -n "$want" ] || fail 'a key or --all is required'
defaults='{"cloudflare_read_token":"CLOUDFLARE_API_TOKEN_READ","cloudflare_write_token":"CLOUDFLARE_API_TOKEN","github_read_app_id":"GH_APP_READ_ID","github_read_installation_id":"GH_APP_READ_INSTALLATION_ID","github_read_pem":"GH_APP_READ_PEM","github_write_app_id":"GH_APP_ID","github_write_installation_id":"GH_APP_INSTALLATION_ID","github_write_pem":"GH_APP_PEM"}'
names=${SECRET_NAMES-'{}'}
[ -n "$names" ] || names='{}'
resolved=$(printf '%s' "$names" | jq -ce --argjson defaults "$defaults" '
    select(type == "object"
      and all(to_entries[];
        (.key as $k | $defaults | has($k))
        and (.value | type == "string" and test("\\A[A-Za-z_][A-Za-z0-9_]*\\z")
          # GitHub refuses secret and variable names that start with GITHUB_.
          and (ascii_upcase | test("\\AGITHUB_") | not))))
    | ($defaults + .) | map_values(ascii_upcase)' 2>/dev/null) ||
    fail 'secret_names must map known keys to names matching [A-Za-z_][A-Za-z0-9_]* and not starting with GITHUB_'
[ -n "$resolved" ] ||
    fail 'secret_names must map known keys to names matching [A-Za-z_][A-Za-z0-9_]* and not starting with GITHUB_'
printf '%s' "$resolved" | jq -e '[.[] | ascii_upcase] | length == (unique | length)' >/dev/null ||
    fail 'secret_names resolve two credentials to the same name'
# The state backends' credential names are taken: one secret cannot be both.
backend_names='["GCP_WORKLOAD_IDENTITY_PROVIDER","GCP_SERVICE_ACCOUNT","AWS_ROLE_ARN","STATE_ACCESS_KEY_ID","STATE_SECRET_ACCESS_KEY","AZURE_CLIENT_ID","AZURE_TENANT_ID","AZURE_SUBSCRIPTION_ID"]'
printf '%s' "$resolved" | jq -e --argjson taken "$backend_names" \
    '[.[] | ascii_upcase] | all(. as $n | any($taken[]; . == $n) | not)' >/dev/null ||
    fail 'secret_names may not reuse a state backend credential name'
# The workflow templates read these Actions variables for non-credential values (for example
# TF_GITHUB_OWNER also feeds TF_VAR_github_owner), so a credential cannot share their names.
template_vars='["TF_GITHUB_OWNER","TF_ALLOW_EMPTY_STATE_CLOUDFLARE","TF_ALLOW_EMPTY_STATE_GITHUB"]'
printf '%s' "$resolved" | jq -e --argjson taken "$template_vars" \
    '[.[] | ascii_upcase] | all(. as $n | any($taken[]; . == $n) | not)' >/dev/null ||
    fail 'secret_names may not reuse a variable name the workflow templates already read (template variable)'
if [ "$want" = --all ]; then
    printf '%s' "$resolved" | jq -r '.[]'
    exit 0
fi
printf '%s' "$resolved" | jq -e --arg key "$want" 'has($key)' >/dev/null 2>&1 || fail "unknown key: $want"
printf '%s' "$resolved" | jq -r --arg key "$want" '.[$key]'
