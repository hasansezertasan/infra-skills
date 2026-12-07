<!--
AI-RULEZ :: GENERATED FILE — DO NOT EDIT
Content-Hash: blake3:7db9d56b78cf0ceb56811b1f787cba6b63128cfdcb35426ce2c18e41e74e53e6
Source-Hash: blake3:9c8c17b25da9d8405921336e009ef36557f04fd49c37ec395ac723f4931bfec0
Schema-Version: v1
-->

# Object-storage CI

## GitHub Actions

For leaves whose effective backend is `object-storage` in [`../config.md`](../config.md), CI runs in GitHub Actions instead of HCP's VCS integration. Other leaves can continue using HCP during a staged cutover.

## Trust boundary (object-storage mode)

| Surface | Visibility | Holds secrets? | Reachable from |
|---|---|---|---|
| Repo source, Issues, PRs, Actions logs | Public | no | Anyone |
| Read-only repository secrets | Private settings | yes — plan token and read App | Any same-repository branch; forks excluded by workflow |
| Write production environment secrets | Private settings | yes — apply token and write App | Only `main` jobs in `production` |
| Backend state | Private bucket | potentially secret values | Plan and apply identities |
| `terraform plan` output | PR comment | **sensitive values shown** unless marked `sensitive = true` | Anyone viewing the PR |

Unlike HCP mode, plan output appears directly in PR comments. Mark all sensitive outputs with `sensitive = true` in your Terraform code.
Read-only credentials still expose readable data and state to branch code. They must not grant
resource/state writes, secret-value reads outside state, or impersonation of apply. Do not
put apply credentials in repository secrets or organization secrets accessible to this repo.

## Workflows

Two workflows handle the Terraform lifecycle. See the templates for full implementations:

- [`../templates/terraform-plan.yml`](../templates/terraform-plan.yml) — runs on every PR that touches `terraform/**`
- [`../templates/terraform-apply.yml`](../templates/terraform-apply.yml) — runs on every push to `main` or manual dispatch in the `main`-only `production` environment
- [`../templates/terraform-destroy.cjs`](../templates/terraform-destroy.cjs) — copy to `.github/scripts/terraform-destroy.cjs` with both workflows

The plan workflow uses `dorny/paths-filter` to detect changed object-storage leaves, runs `terraform plan` for each, and posts the output as a PR comment. Manual plan dispatch skips the PR path filter and plans every object-storage leaf.
The apply workflow applies every object-storage leaf on each push, including unchanged leaves, so a newer run catches up changes from superseded or failed runs. Its routing job selects by backend only, never by changed paths; HCP leaves remain excluded.
To retry an apply, dispatch the workflow on `main`; each apply job refuses a ref other than `main` or a commit that is no longer its tip.
Concurrency is scoped by ref so a dispatch from another branch cannot replace a pending `main` run.
Setup checks committed workflows against the supported template layout before skipping creation.
Legacy filters, conditional applies, missing dispatch support, or missing main-tip guards make the step incomplete.
Missing, dirty or outdated helpers and missing destructive guards also make setup incomplete.
A locked dispatch-only Apply gate is supported; it must omit the push trigger.
Keep the templates' guard and expression layout when customizing provider authentication.
The workflow check verifies credential scope in both directions: each reference belongs
to its job's tier and every required credential is referenced there. Credential expressions
must be direct `${{ secrets.NAME }}` references; wrappers such as `format()` or fallbacks
are unsupported and rejected rather than partially interpreted. Preserve explicit
`-lock=true -refresh=true` on production planning and `-lock=true` on application of that
production-generated saved plan. The supported workflow shape rejects
`TF_CLI_ARGS*` overrides at workflow, job or step scope, including writes to `GITHUB_ENV`;
do not inject command behavior through Terraform's argument environment variables.
The apply workflow references a GitHub Environment (`production`) restricted to `main`, with required reviewers where GitHub offers them (see [GitHub Environments](#github-environments)).
GitHub owner inputs default to the repository owner; override with the Actions variable
`TF_GITHUB_OWNER`. Actions configuration variable names cannot start with `GITHUB_`.

## Destructive apply opt-in

Each apply job computes `terraform plan -out=tfplan`, inspects that saved plan's JSON,
then runs `terraform apply tfplan`. It refuses any resource action containing `delete`,
including both replacement orders, unless the merged PR producing the exact commit
carries `allow-destroy`. An associated open PR or an older merged PR cannot authorize it.
Direct pushes without a producing PR cannot opt in. Inspection or API errors fail closed.
Forget-only removals (`removed { lifecycle { destroy = false } }`) remain allowed.

The label is an intent marker, not authorization: any writer can add it, and a determined
administrator can edit the guard. It opts into every delete in the refreshed apply plan,
including drift, not just the addresses in the reviewed PR plan. The environment gate
still occurs before planning; this guard complements that approval rather than moving it.

Setup asks for explicit approval to create the label and records a locked
`Destructive apply` / `allow-destroy` decision. Apply jobs need `pull-requests: read` for
the exact-commit PR lookup. Keep every added leaf's saved-plan guard and the helper intact.

PR comments list deletes/replacements above the collapsed plan. Only addresses/actions
are written to `destroys.json`; full plan JSON stays in memory or a pipe and is never
published. Complete inventories appear in the run summary, with bounded comments linking
to it. Inspection supports JSON up to 128 MiB; inventories over 900,000 UTF-8 bytes fail
explicitly before GitHub's 1 MiB summary limit. Split oversized destructive changes.

If the guard refuses reviewed destructive changes, add the label to the producing PR
and dispatch the workflow on `main` while that commit remains the tip. If `main` advanced,
review the outstanding deletes and merge a new deliberately labeled PR; an older label
does not carry forward. Do not add the label to remedy unrelated apply failures.

For live acceptance, create a throwaway resource through a PR, merge its deletion without
the label, and confirm apply refuses before deletion. Label the producing PR and dispatch
on the same `main` tip to confirm deletion succeeds. Keep that plan limited to the
throwaway resource, and obtain approval for every live mutation.

Set the static `<LEAF>_BACKEND` literals in both workflows to each leaf's effective config
backend; credentialed plan/apply outputs exclude HCP leaves. Update these literals in the
same PR as `leaf_backends`. Plan comments carry a per-leaf hidden marker and update the
existing Actions-bot comment, including when the PR already has many comments.

## GitHub Environments

The apply workflow runs in a GitHub Environment named `production`:

1. Go to repo **Settings → Environments** and create environment `production`
2. Under **Deployment branches and tags**, choose **Selected branches and tags** and add
   exactly `main`. This is required on every plan: it is what stops a pushed branch from
   running a job in `production` and receiving the apply credentials.
3. Enable **Required reviewers** and add approvers *if GitHub offers them to this repo*.
   For private repositories they exist only on GitHub Enterprise; Free, Pro and Team reject
   the rule with `422 … ensure the billing plan supports the required reviewers protection rule`.
   Public repositories get them on every plan.

As Terraform:

```hcl
resource "github_repository_environment" "production" {
  repository  = "infra"
  environment = "production"
  deployment_branch_policy {
    protected_branches     = false
    custom_branch_policies = true
  }
}

resource "github_repository_environment_deployment_policy" "main" {
  repository     = "infra"
  environment    = github_repository_environment.production.environment
  branch_pattern = "main"
}
```

With reviewers, an apply waits for environment approval, like HCP's "confirm apply".
Where reviewers are available the `gha-environments` check requires them.

Where they are not, pick one of these human gates and lock it as an `Apply gate` row in
`the README Decisions table` (choice `merge-approval` or `dispatch`, status `locked`):

- **Merge is the approval** (`merge-approval`). Apply runs automatically on push to `main`.
  The human gate is the reviewed PR plan plus the required review in `main`'s branch
  protection. The apply recomputes its plan, so it can differ from the reviewed one if state
  or `main` moved in between (see the header of
  [`../templates/terraform-apply.yml`](../templates/terraform-apply.yml)).
- **Dispatch gate** (`dispatch`). Apply runs only on `workflow_dispatch`, and the apply
  identity's WIF/OIDC trust pins `assertion.actor_id` (or the triggering actor) to named
  maintainers, so nobody else's run can obtain the apply identity. That trust condition is
  a HUMAN IAM review; the check cannot see it.

The `gha-environments` check (`checks/gha-apply-gate.sh`) verifies the main-only branch
policy, then either live required reviewers or, where GitHub cannot offer them, the locked
decision.

### One environment per leaf

By default every `apply-<leaf>` job runs in `production`, which holds every apply
credential. A repository can instead give each leaf its own environment, so an
environment holds only that leaf's write secret and an OIDC/WIF condition can bind to the
environment name. Record the map in the README Config block; a leaf it does not list
keeps `production`:

```yaml
apply_environments:
  cloudflare: terraform-cloudflare
  github: terraform-github
  gcp: terraform-gcp
```

Export it as `APPLY_ENVIRONMENTS` (compact JSON) and name the same environment on each
`apply-<leaf>` job (`environment: terraform-cloudflare`). Every environment in the map
needs the same main-only branch policy and the same gate as `production`; the
`gha-environments` check verifies each one, `gha-workflows` requires the mapped name on
each job, and each leaf's apply secrets belong in its own environment. A WIF/OIDC apply
condition must admit every environment in use, or be split per leaf: the GCS examples
below take the list from `apply-environment.sh --all`, and an AWS or Azure trust policy
needs one `repo:<owner>/<repo>:environment:<name>` subject per environment. Moving a leaf
to another environment is not finished until its write secrets are deleted from the one
it left; the secret checks fail while one remains in any other environment. The exception
is a name another object-storage provider also declares for apply and still uses there:
keep it, and the check does not count it.

## Apply state guard and timeouts

The apply template reads `terraform state list` after initialization and refuses empty state or any read error before applying, unless first creation is explicitly authorized.
For a truly new leaf's first creation only, set, in the leaf's apply environment (`production` unless `apply_environments` names another), the variable `TF_ALLOW_EMPTY_STATE_CLOUDFLARE` or `TF_ALLOW_EMPTY_STATE_GITHUB` to the exact string `true`, review the expected creates, then remove it after the first successful apply.
Keep the guard and use a separate variable for each additional leaf.
The opt-out bypasses the state-list guard because a new S3 leaf can have no state file at all; Terraform apply must still authenticate to and read its backend successfully.
Never enable this opt-out to fix a migration or authentication failure.

The template sets `timeout-minutes: 120` on apply jobs; size it for the leaf's longest provider operation plus the rest of the apply. [Cloud SQL instance operations](https://github.com/hashicorp/terraform-provider-google/blob/main/website/docs/r/sql_database_instance.html.markdown#timeouts) have a default provider timeout of 90 minutes, and GKE node-pool updates can also exceed 30 minutes.
Adjust provider `timeouts` and job timeouts together for larger leaves.
A killed apply can leave a lock held and omit the final state write.

If an apply times out, first confirm its runner/process and provider operation have stopped and no other writer is active.
Inspect live resources and the latest state before retrying; do not assume the timeout rolled changes back.
Using authorized backend credentials in the correct leaf/backend, a human may run `terraform force-unlock <LOCK_ID>` only for the abandoned lock reported by Terraform. [Force-unlock](https://developer.hashicorp.com/terraform/cli/commands/force-unlock) removes the lock; it does not repair state or undo infrastructure changes.
Reconcile any missing state/resources and review a fresh plan before the next apply.

## Authentication

### Cloud provider (GCS/S3/Azure)

Use Workload Identity Federation / OIDC — no stored credentials:

**GCS:**

```yaml
- uses: google-github-actions/auth@v2
  with:
    workload_identity_provider: ${{ secrets.GCP_WORKLOAD_IDENTITY_PROVIDER }}
    service_account: ${{ secrets.GCP_SERVICE_ACCOUNT }}
```

A keyless repository may instead write the two public values literally in the workflows
(see [Literal keyless coordinates](#literal-keyless-coordinates)). See [GCP Workload Identity Federation](#gcp-workload-identity-federation) below for the complete pool and provider setup, attribute conditions, and IAM bindings.

### GCP Workload Identity Federation

When using GCS as the state backend (or managing GCP infrastructure in GitHub Actions), use
Workload Identity Federation (WIF) instead of storing long-lived service account keys in
repository secrets.

#### Trust hazards

Without strict attribute conditions, naive GitHub Actions OIDC configurations introduce
severe vulnerabilities:

1. **Pool-wide bindings leak across repositories.** `principalSet://…/workloadIdentityPools/<pool>/attribute.X/Y`
   matches tokens admitted by **any** provider in that pool. If another repository's provider
   shares the pool and its service account binding matches an attribute (such as `attribute.environment/dev`),
   any token admitted into the pool with that attribute can impersonate that repository's service account.
2. **Branch tokens get apply credentials.** A condition that checks only the repository name admits every
   branch, pull request, workflow file, and event. Untrusted feature branches can mint apply-grade credentials.
3. **Target events run fork code with base-repo tokens.** Workflows triggered by `pull_request_target` or
   `workflow_run` run in the context of the base repository and mint base-repo OIDC tokens while having access
   to checkout untrusted fork code.

#### Security rules

- **One dedicated pool per repository.** Never add a provider to a pool shared with another repository.
- **Pin immutable repository and owner IDs.** Match `assertion.repository_id` and
  `assertion.repository_owner_id`, not names. Repository and organization renames or re-creations preserve
  names but generate new immutable IDs. Obtain these with:

  ```sh
  gh api repos/<owner>/<repo> -q '.id, .owner.id'
  ```

- **Split plan and apply providers:**
  - **Apply provider (`apply`):** Constrained to `assertion.ref == 'refs/heads/main'`,
    `assertion.workflow_ref` pinned to the apply workflow on `main` (or `assertion.job_workflow_ref` if invoked as a reusable workflow), and
    `has(assertion.environment) && assertion.environment == 'production'`, or
    `assertion.environment in [...]` listing every apply environment when
    [one environment per leaf](#one-environment-per-leaf) is in use.
  - **Plan provider (`plan`):** Allowed only on safe plan events (`assertion.event_name in ['pull_request', 'push', 'workflow_dispatch']`)
    and explicitly requires `!has(assertion.environment)`, ensuring plan tokens can never pass as apply tokens
    and target events are refused.
- **Plan workflow provenance:** Direct workflows on pull requests carry a dynamic ref suffix
  (such as `@refs/pull/<pr>/merge`), so checking `startsWith('<owner>/<repo>/.github/workflows/terraform-plan.yml@')`
  restricts tokens to the plan workflow file while admitting branch PR runs. To protect against
  branch authors altering the plan workflow on feature branches to misuse state locking permissions,
  delegate plan execution to a reusable workflow pinned to `main` (for example,
  `<owner>/<repo>/.github/workflows/reusable-plan.yml@refs/heads/main`) and condition on the exact
  `assertion.job_workflow_ref == '<owner>/<repo>/.github/workflows/reusable-plan.yml@refs/heads/main'`.
- **Avoid mapping claims omitted by workflows:** GitHub only supplies `environment` to jobs bound
  to an environment, and only supplies `job_workflow_ref` to jobs invoked as reusable workflows. Because
  Google evaluates every attribute-mapping CEL expression during token exchange, referencing absent claims
  causes token exchange to fail before attribute conditions run. Define separate attribute mappings: the
  `plan` provider maps claims present in plan runs (`sub`, `repository_id`, `repository_owner_id`, `ref`,
  `event_name`, `workflow_ref`), while the `apply` provider additionally maps `environment`.
- **Map a bounded WIF subject:** Google STS limits `google.subject` to 127 bytes. GitHub's
  default `assertion.sub` can exceed this limit on repositories with long names or ref paths (producing
  >127 bytes), failing token exchange before conditions run. Map `google.subject` to the compact,
  immutable `assertion.repository_id` instead.
- **Differentiate service account bindings:** Because both providers feed the same pool, do not use the
  pool-wide `/*` principal set. Bind the apply service account to the specific principal attribute that only
  apply tokens carry (for example, `principalSet://iam.googleapis.com/projects/<project-number>/locations/global/workloadIdentityPools/<pool>/attribute.environment/production`),
  and bind the plan service account to `principalSet://iam.googleapis.com/projects/<project-number>/locations/global/workloadIdentityPools/<pool>/attribute.repository_id/<repo-id>`.
  Because the pool is dedicated to this repository and only the apply provider admits `assertion.environment == 'production'`,
  binding to `attribute.environment/production` avoids depending on mutable or format-changing subject (`sub`) claims.
  With one environment per leaf, add one such binding per apply environment.

#### Terraform HCL configuration

```hcl
resource "google_iam_workload_identity_pool" "infra" {
  workload_identity_pool_id = "gha-infra" # dedicated to this repository
  display_name              = "GitHub Actions (infra)"
}

locals {
  gha_mapping_plan = {
    "google.subject"                = "assertion.repository_id"
    "attribute.repository_id"       = "assertion.repository_id"
    "attribute.repository_owner_id" = "assertion.repository_owner_id"
    "attribute.ref"                 = "assertion.ref"
    "attribute.event_name"          = "assertion.event_name"
    "attribute.workflow_ref"        = "assertion.workflow_ref"
  }
  gha_mapping_apply = {
    "google.subject"                = "assertion.repository_id"
    "attribute.repository_id"       = "assertion.repository_id"
    "attribute.repository_owner_id" = "assertion.repository_owner_id"
    "attribute.ref"                 = "assertion.ref"
    "attribute.event_name"          = "assertion.event_name"
    "attribute.workflow_ref"        = "assertion.workflow_ref"
    "attribute.environment"         = "assertion.environment"
  }
  repo_pin = "assertion.repository_id == '<repo-id>' && assertion.repository_owner_id == '<owner-id>'"
}

resource "google_iam_workload_identity_pool_provider" "apply" {
  workload_identity_pool_id          = google_iam_workload_identity_pool.infra.workload_identity_pool_id
  workload_identity_pool_provider_id = "apply"
  display_name                       = "GitHub Actions apply"
  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }
  attribute_mapping = local.gha_mapping_apply
  attribute_condition = join(" && ", [
    local.repo_pin,
    "assertion.ref == 'refs/heads/main'",
    "assertion.workflow_ref == '<owner>/<repo>/.github/workflows/terraform-apply.yml@refs/heads/main'",
    # Every apply environment: the output of apply-environment.sh --all.
    "has(assertion.environment) && assertion.environment in [${join(", ", [for e in local.apply_environments : "'${e}'"])}]",
  ])
}

resource "google_iam_workload_identity_pool_provider" "plan" {
  workload_identity_pool_id          = google_iam_workload_identity_pool.infra.workload_identity_pool_id
  workload_identity_pool_provider_id = "plan"
  display_name                       = "GitHub Actions plan"
  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }
  attribute_mapping = local.gha_mapping_plan
  # For direct workflows: startsWith admits PR merge refs while pinning the workflow path.
  # For reusable workflows: replace startsWith with exact pinning to refs/heads/main:
  #   "has(assertion.job_workflow_ref) && assertion.job_workflow_ref == '<owner>/<repo>/.github/workflows/reusable-plan.yml@refs/heads/main'"
  attribute_condition = join(" && ", [
    local.repo_pin,
    "assertion.event_name in ['pull_request', 'push', 'workflow_dispatch']",
    "assertion.workflow_ref.startsWith('<owner>/<repo>/.github/workflows/terraform-plan.yml@')",
    "!has(assertion.environment)",
  ])
}

data "google_project" "current" {}

# Service account for plan runs (state reading only)
resource "google_service_account" "plan" {
  account_id   = "tf-plan"
  display_name = "Terraform Plan runner"
}

resource "google_service_account_iam_member" "plan_wif" {
  service_account_id = google_service_account.plan.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/projects/${data.google_project.current.number}/locations/global/workloadIdentityPools/${google_iam_workload_identity_pool.infra.workload_identity_pool_id}/attribute.repository_id/<repo-id>"
}

# Plans use -lock=false: this identity cannot create or release locks or write state.
resource "google_storage_bucket_iam_member" "plan_state" {
  bucket = "<state-bucket>"
  role   = "roles/storage.objectViewer"
  member = "serviceAccount:${google_service_account.plan.email}"
}

# Service account for apply runs (state bucket access plus infrastructure permissions)
resource "google_service_account" "apply" {
  account_id   = "tf-apply"
  display_name = "Terraform Apply runner"
}

locals {
  apply_environments = ["production"] # or the output of apply-environment.sh --all
}

resource "google_service_account_iam_member" "apply_wif" {
  for_each           = toset(local.apply_environments)
  service_account_id = google_service_account.apply.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/projects/${data.google_project.current.number}/locations/global/workloadIdentityPools/${google_iam_workload_identity_pool.infra.workload_identity_pool_id}/attribute.environment/${each.value}"
}

resource "google_storage_bucket_iam_member" "apply_state" {
  bucket = "<state-bucket>"
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.apply.email}"
}
```

#### gcloud setup commands

To configure the pool, providers, and service accounts using `gcloud`:

```sh
PROJECT_ID="<project-id>"
PROJECT_NUMBER=$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')
POOL="gha-infra"
REPO_ID=$(gh api repos/<owner>/<repo> -q '.id')
OWNER_ID=$(gh api repos/<owner>/<repo> -q '.owner.id')

# Enable required Google Cloud services
gcloud services enable \
  cloudresourcemanager.googleapis.com iam.googleapis.com \
  iamcredentials.googleapis.com sts.googleapis.com serviceusage.googleapis.com \
  --project="$PROJECT_ID"

# Create a dedicated pool
gcloud iam workload-identity-pools create "$POOL" \
  --project="$PROJECT_ID" \
  --location=global \
  --display-name="GitHub Actions ($POOL)"

MAPPING_PLAN="google.subject=assertion.repository_id,attribute.repository_id=assertion.repository_id,attribute.repository_owner_id=assertion.repository_owner_id,attribute.ref=assertion.ref,attribute.event_name=assertion.event_name,attribute.workflow_ref=assertion.workflow_ref"
MAPPING_APPLY="google.subject=assertion.repository_id,attribute.repository_id=assertion.repository_id,attribute.repository_owner_id=assertion.repository_owner_id,attribute.ref=assertion.ref,attribute.event_name=assertion.event_name,attribute.workflow_ref=assertion.workflow_ref,attribute.environment=assertion.environment"
REPO_PIN="assertion.repository_id == '$REPO_ID' && assertion.repository_owner_id == '$OWNER_ID'"

# Create the apply provider
# Every apply environment, including the production default for unmapped leaves.
APPLY_ENVS=$(sh "$INFRA_REFERENCES/checks/apply-environment.sh" --all)
ENV_LIST=$(printf "'%s'," ${APPLY_ENVS:?apply environments not resolved}) && ENV_LIST="[${ENV_LIST%,}]"
gcloud iam workload-identity-pools providers create-oidc "apply" \
  --project="$PROJECT_ID" \
  --location=global \
  --workload-identity-pool="$POOL" \
  --issuer-uri="https://token.actions.githubusercontent.com" \
  --attribute-mapping="$MAPPING_APPLY" \
  --attribute-condition="$REPO_PIN && assertion.ref == 'refs/heads/main' && assertion.workflow_ref == '<owner>/<repo>/.github/workflows/terraform-apply.yml@refs/heads/main' && has(assertion.environment) && assertion.environment in ${ENV_LIST:?apply environments not resolved}"

# Create the plan provider (constrained to plan workflow)
gcloud iam workload-identity-pools providers create-oidc "plan" \
  --project="$PROJECT_ID" \
  --location=global \
  --workload-identity-pool="$POOL" \
  --issuer-uri="https://token.actions.githubusercontent.com" \
  --attribute-mapping="$MAPPING_PLAN" \
  --attribute-condition="$REPO_PIN && assertion.event_name in ['pull_request', 'push', 'workflow_dispatch'] && assertion.workflow_ref.startsWith('<owner>/<repo>/.github/workflows/terraform-plan.yml@') && !has(assertion.environment)"

# Create service accounts and bind IAM
gcloud iam service-accounts create tf-apply --project="$PROJECT_ID" --display-name="Terraform Apply"
gcloud iam service-accounts create tf-plan --project="$PROJECT_ID" --display-name="Terraform Plan"

for APPLY_ENV in $APPLY_ENVS; do
  gcloud iam service-accounts add-iam-policy-binding "tf-apply@$PROJECT_ID.iam.gserviceaccount.com" \
    --project="$PROJECT_ID" \
    --role="roles/iam.workloadIdentityUser" \
    --member="principalSet://iam.googleapis.com/projects/$PROJECT_NUMBER/locations/global/workloadIdentityPools/$POOL/attribute.environment/$APPLY_ENV"
done

gcloud iam service-accounts add-iam-policy-binding "tf-plan@$PROJECT_ID.iam.gserviceaccount.com" \
  --project="$PROJECT_ID" \
  --role="roles/iam.workloadIdentityUser" \
  --member="principalSet://iam.googleapis.com/projects/$PROJECT_NUMBER/locations/global/workloadIdentityPools/$POOL/attribute.repository_id/$REPO_ID"

# Apply can write state/locks; plan can only read state.
gcloud storage buckets add-iam-policy-binding "gs://<state-bucket>" \
  --member="serviceAccount:tf-apply@$PROJECT_ID.iam.gserviceaccount.com" \
  --role="roles/storage.objectAdmin"

gcloud storage buckets add-iam-policy-binding "gs://<state-bucket>" \
  --member="serviceAccount:tf-plan@$PROJECT_ID.iam.gserviceaccount.com" \
  --role="roles/storage.objectViewer"
```

#### GitHub secrets and workflow usage

Set repository secrets for the default or plan runner:

- `GCP_WORKLOAD_IDENTITY_PROVIDER`: `projects/<project-number>/locations/global/workloadIdentityPools/gha-infra/providers/plan`
- `GCP_SERVICE_ACCOUNT`: `tf-plan@<project-id>.iam.gserviceaccount.com`

For each apply job in `terraform-apply.yml`, configure environment secrets in its apply environment (`production` unless `apply_environments` names another; with several, set them in each):

- `GCP_WORKLOAD_IDENTITY_PROVIDER`: `projects/<project-number>/locations/global/workloadIdentityPools/gha-infra/providers/apply`
- `GCP_SERVICE_ACCOUNT`: `tf-apply@<project-id>.iam.gserviceaccount.com`

#### Literal keyless coordinates

The provider path and service account are public, so a repository may write them directly
in `terraform-plan.yml` and `terraform-apply.yml` instead of storing the secrets above:

```yaml
- uses: google-github-actions/auth@v2
  with:
    workload_identity_provider: projects/<project-number>/locations/global/workloadIdentityPools/<pool>/providers/plan
    service_account: terraform-plan@<project-id>.iam.gserviceaccount.com
```

`backend-identity` accepts this for `gcs` when `checks/gcp-wif-literals.sh` exits 0: every
`google-github-actions/auth` step in both workflows gives a literal `workload_identity_provider`
(a full `projects/.../providers/<id>` path) and `service_account` (an email), with no `${{ }}`;
plan jobs share no provider or service account with any apply job (plan never authenticates
as apply); and each apply job's provider must still admit only its apply environment. The
`GCP_WORKLOAD_IDENTITY_PROVIDER` and `GCP_SERVICE_ACCOUNT` secrets are then not required
and are ignored. A workflow that mixes literals with `${{ secrets.GCP_* }}` fails the check:
convert every step or none. `s3` and `azurerm` are unchanged.

These identifiers are public coordinates, not write keys. The environment overrides are
required, but trust and effective IAM enforce the boundary even if a branch learns the
apply coordinates. Verify distinct service accounts, remove old plan objectAdmin grants,
and check inherited/project grants and impersonation paths too. Secret-name listing alone
cannot verify IAM or that an environment value differs from its repository counterpart.

#### GCP resource refresh permissions

For a GCP resource leaf, state read access alone is insufficient. Grant the plan account
only the viewer roles needed by the actual resource types. A mixed services/IAM/service
accounts/Artifact Registry/storage/Compute/GKE/Cloud SQL/monitoring/WIF/Secret Manager leaf
can require these project roles (omit those for absent resource types):

- `roles/artifactregistry.reader`
- `roles/cloudsql.viewer`
- `roles/compute.viewer`
- `roles/container.clusterViewer`
- `roles/iam.securityReviewer`
- `roles/iam.serviceAccountViewer`
- `roles/iam.workloadIdentityPoolViewer`
- `roles/monitoring.viewer`
- `roles/secretmanager.viewer`
- `roles/serviceusage.serviceUsageViewer`
- `roles/storage.bucketViewer`

`iam.securityReviewer` permits `getIamPolicy` refresh for IAM members across resource
types and exposes every IAM policy in the project; explicitly accept that visibility.
Secret Manager Viewer reads metadata, not secret versions (`versions.access`). Never add
Secret Accessor or basic `roles/viewer`: basic Viewer can read BigQuery table data, and a
PR can add a data source. Inspect current predefined roles with `gcloud iam roles describe`
and tailor them further where needed. WIF permissions are named
`iam.googleapis.com/workloadIdentityPools.get`, not `iam.workloadIdentityPools.get`.
Unlike an HCP PR plan using a project-IAM-admin/secretmanager.admin identity, these plans
cannot use PR-added data sources to read Secret Manager values or mutate cloud resources.
GCP plans keep refresh enabled; use `-lock=false` without `-refresh=false`.

**AWS:**

Create separate plan/apply roles. Plan gets `s3:ListBucket` on the state bucket and
`s3:GetObject` on the leaf state prefix (plus narrowly scoped KMS decrypt if required).
It gets no S3 writes or DynamoDB lock mutations. Apply gets state Get/Put/Delete and
lock permissions: S3 lockfile Get/Put/Delete when `use_lockfile` is enabled, or
DynamoDB DescribeTable/GetItem/PutItem/DeleteItem for the configured lock table.
Scope policies to the actual bucket, prefixes, table and encryption key.
Cloud-resource refresh needs per-service read actions, not AdministratorAccess or broad
data-reading policies; exclude secret-value APIs and `sts:AssumeRole` into apply.

Both role trust policies must use the GitHub OIDC audience `sts.amazonaws.com` and exact
subjects. The plan role may allow `repo:<owner>/<repo>:pull_request` and explicitly
listed branch subjects for dispatch; do not wildcard repository or environment subjects.
Apply allows only `repo:<owner>/<repo>:environment:<name>`, one subject for each apply
environment that `apply-environment.sh --all` lists (just `production` by default).
GitHub's exact-main deployment policy is required on each, because that environment
subject does not encode the ref. Use repository `AWS_ROLE_ARN` for plan and, in every
apply environment, an override pointing to the separate apply role. For a dispatch gate, enforce the named triggering actor via
an independently verified trust/gate mechanism; the default AWS subject does not carry it.

```yaml
- uses: aws-actions/configure-aws-credentials@v4
  with:
    role-to-assume: ${{ secrets.AWS_ROLE_ARN }}
    aws-region: us-east-1
```

**S3-compatible (Cloudflare R2, MinIO):**

There is no OIDC. Mint two keys scoped to the state bucket only: plan with Object Read only,
apply with Object Read & Write. Store the plan pair as `STATE_ACCESS_KEY_ID` and
`STATE_SECRET_ACCESS_KEY` at repository scope and the apply pair as overrides in every
apply environment (`apply-environment.sh --all`; just `production` by default), and
nowhere else: `backend-identity` fails while the pair is left in any other environment. Plan jobs run with `-lock=false`, so the read-only key never writes; apply takes the
`use_lockfile` lock.

The keys are not `AWS_*`: they are passed to `terraform init` explicitly, which Terraform's S3
backend resolves ahead of any `AWS_ACCESS_KEY_ID` in the environment, and `init` saves them in the
runner's `.terraform/` directory so the later `plan` and `apply` steps need nothing more. An AWS
provider in the same job, or `aws-actions/configure-aws-credentials`, can therefore use `AWS_*`
for its own identity. Replace each leaf's `Terraform Init` step in the plan and apply workflows:

```yaml
- name: Terraform Init
  working-directory: terraform/cloudflare
  env:
    STATE_ACCESS_KEY_ID: ${{ secrets.STATE_ACCESS_KEY_ID }}
    STATE_SECRET_ACCESS_KEY: ${{ secrets.STATE_SECRET_ACCESS_KEY }}
  run: terraform init -backend-config="access_key=$STATE_ACCESS_KEY_ID" -backend-config="secret_key=$STATE_SECRET_ACCESS_KEY"
```

The `gha-workflows` check requires exactly this form in every plan and apply job whenever
`state_endpoint` is set. No workflow may upload `.terraform/` or a saved plan (`tfplan`): Terraform writes `-backend-config`
values into both, so either artifact would expose the state key. The `gha-workflows` check rejects
any `upload-artifact` step in a plan or apply job when `state_endpoint` is set.

**Azure:**

Create separate applications/service principals: plan has Storage Blob Data Reader on
the state container; apply has Storage Blob Data Contributor, including lease/lock access.
Configure backend Entra ID authentication (`use_azuread_auth = true`), not account keys
or permission to list storage account keys. Cloud refresh uses resource-specific metadata
read roles/custom actions; no secret-value APIs, write actions or apply impersonation.
Federated credentials use audience `api://AzureADTokenExchange`, issuer
`https://token.actions.githubusercontent.com` and exact subjects: plan PR and explicitly
listed dispatch branches; apply `repo:<owner>/<repo>:environment:<name>` only, one
federated credential per apply environment (`apply-environment.sh --all`; just
`production` by default). The exact-main policy is mandatory on each here too. Store plan
`AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID` at repository scope and, in
every apply environment, overrides for the distinct apply principal. Inspect effective RBAC and all federated credentials.

```yaml
- uses: azure/login@v2
  with:
    client-id: ${{ secrets.AZURE_CLIENT_ID }}
    tenant-id: ${{ secrets.AZURE_TENANT_ID }}
    subscription-id: ${{ secrets.AZURE_SUBSCRIPTION_ID }}
```

### Terraform providers

Use separate read-only plan and write-capable apply GitHub Apps when managing GitHub
resources. Copy the reviewed manifest templates
[`terraform-plan.json`](../templates/apps/terraform-plan.json) and
[`terraform-apply.json`](../templates/apps/terraform-apply.json) to
`.github/apps/` in the consuming repository. Set unique names and real homepage/callback/webhook
URLs, trim permissions for the resources actually managed, and review manifest changes
alongside live App settings. The manifests describe provider identities, not the built-in
Actions token that writes plan comments. See [the manifest flow](../github.md#versioned-app-manifests).
Install only on managed repositories. Names below are the defaults; a repository whose
workflows use others lists them in the README `secret_names` map
([config.md](../config.md)). The App ID and installation ID are public, so an Actions
variable of the same name (repository for plan, the apply environment for apply) works in
place of a secret; the private key stays a secret, and `${{ vars.NAME }}` replaces
`${{ secrets.NAME }}` for the IDs. Keep the plan App's `GH_APP_READ_*` credentials in
repository secrets and the apply App's `GH_APP_*` credentials in the github leaf's apply
environment (`production` by default) so the apply job receives its environment-specific write identity. JSON
contains no keys; App creation, code exchange, and key storage remain HUMAN actions.
Plan jobs have no environment and use read-only repository secrets:

```yaml
env:
  CLOUDFLARE_API_TOKEN: ${{ secrets.CLOUDFLARE_API_TOKEN_READ }}
  GITHUB_APP_ID: ${{ secrets.GH_APP_READ_ID }}
  GITHUB_APP_INSTALLATION_ID: ${{ secrets.GH_APP_READ_INSTALLATION_ID }}
  GITHUB_APP_PEM_FILE: ${{ secrets.GH_APP_READ_PEM }}
```

Create two Cloudflare tokens: plan has Zone DNS/Zone Settings Read, apply has Edit,
both restricted to the managed account/zones. Create two GitHub Apps: plan has only
Read permissions; apply uses the write permissions in [GitHub](../github.md), including
Contents R/W specifically to refresh repository merge settings accurately.
Install each on the managed repositories; never reuse the write App PEM for plan.
GitHub hides merge settings and ruleset `bypass_actors` from read-only callers, so the
GitHub plan uses `-refresh=false` to compare against last-applied state without phantom
updates. It does not report live drift; imports/data sources may still make API calls.
All plans use `-lock=false` and may race applies; production apply refreshes and locks
its own recomputed plan, never a branch's saved `tfplan`.

Each apply job sets its leaf's apply environment (`environment: production` unless
`apply_environments` names another) and uses `CLOUDFLARE_API_TOKEN`, `GH_APP_ID`,
`GH_APP_INSTALLATION_ID`, `GH_APP_PEM` stored **only** there. Install with
`gh secret set <name> --repo <owner>/<repo> --env <apply environment>`. Verify the exact-main
policy first, then delete repository copies with `gh secret delete <name> --repo <owner>/<repo>`.
Rotate previously branch-accessible write keys and revoke old values after validating
the protected apply. `gh secret list --repo <owner>/<repo>` must show read names and no
write names; `gh secret list --repo <owner>/<repo> --env <apply environment>` must show write names.
Placement checks also inspect accessible organization secrets using
`gh api --paginate repos/<owner>/<repo>/actions/organization-secrets`; a write-name match
is incomplete, and an unreadable inventory is `CANNOT VERIFY`, not proof of absence.
Secret checks prove placement, not permissions or identity separation; a HUMAN verifies both.
Additional-provider `credential_secrets` entries declare `scope: plan` or `scope: apply`
with distinct names; an empty inventory still requires separate read/write keyless identities.

## Branch protection

Require the aggregate `plan` job: it runs even when no leaf changed and includes validation plus every applicable leaf plan.
Path-filtered per-leaf required checks can be skipped without reporting, leaving unrelated PRs waiting forever.
Required status checks reference GitHub Actions job names, plus the HCP context(s) covering leaves still using it in a mixed repository:

```hcl
required_status_checks {
  strict = true
  contexts = [
    "validate (cloudflare)",
    "validate (github)",
    "plan"  # aggregate plan check from terraform-plan.yml
  ]
}
```

The two `validate` contexts may be left out when the aggregate already fails on them:
`validate` is in its `needs:`, the validate job has no `needs:`, `if:` or `continue-on-error:`, the aggregate has no `if:` or `continue-on-error:` beyond its own `if: always()`, and the `plan` job's first step fails on
any failed or cancelled need, as the template's does. Then `contexts = ["plan"]` is enough,
and it also covers additional providers' validate legs.

Replace the migrated leaf's HCP context in the backend cutover PR, after uploading and verifying its state and obtaining a successful Actions leaf plan.
For Terraform-managed protection, the merge's apply installs the new checks; for manually managed protection, coordinate the settings update with the merge.
While HCP is locked its speculative plan can still satisfy the old context on the cutover PR; verify this before merge.
If it does not report, a maintainer must coordinate the context transition without leaving subsequent PRs waiting for a disconnected workspace.
Keep HCP contexts for leaves still using it; see [the staged cutover](object-storage-state.md#mixed-backend-window).
The `status-check-gha` step in [`../steps.yaml`](../steps.yaml) verifies a successful Actions context; also inspect the live branch-protection settings.

In a mixed repository, also retain the HCP context(s) covering unmigrated leaves. In each cutover PR, update the
managed branch-protection configuration to replace only retiring contexts; never leave
a disconnected HCP context required on later PRs. See the
[ordered migration runbook](object-storage-state.md#migrating-from-hcp).

## Fork PRs

Fork PRs cannot access repository secrets. The plan workflow should:

1. Skip provider-authenticated steps for fork PRs
2. Run `terraform validate` only (with `-backend=false`)
3. Require maintainer review before any authenticated operation

The template uses `github.event.pull_request.head.repo.full_name == github.repository` to gate authenticated steps.

## Comparison: HCP vs GitHub Actions

| Aspect | HCP mode | Object-storage mode |
|--------|----------|---------------------|
| Plan visibility | HCP UI (login required) | PR comment (repo access) |
| Apply approval | HCP confirm button | Environment reviewers (Enterprise or public repos), or merge approval + `main`-only environment |
| Secrets storage | HCP workspace variables | GitHub Actions secrets |
| Run logs | HCP | GitHub Actions |
| Cost | HCP pricing | GitHub Actions minutes |
| Vendor dependency | Terraform Cloud | None (cloud storage only) |
