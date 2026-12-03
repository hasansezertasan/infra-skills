<!--
AI-RULEZ :: GENERATED FILE — DO NOT EDIT
Content-Hash: blake3:ef7ca6bfe34d266663c2a6b6c37d44c1b82c646e5f9d184d84f82c19bc48d6d3
Source-Hash: blake3:164de5d0d26d8b8428496439f67c3b41866729f91e1c4fde1a85942ac5b77f85
Schema-Version: v1
-->


# The infra-skills protocol (shared)

Every skill in this plugin — `infra-setup`, `infra-import`, `infra-prune`, `infra-add`, `infra-status` — runs on the same small
protocol: the **actor split**, the **handoff block**, the **resume scan**, and the
**preflight**. It lives here once so the action skills stay thin routers and never drift
apart. Read this file whenever a skill says "follow the shared protocol."

## The one idea

**The human is the browser, keyholder, and reviewer of executable repository trust.
The agent owns everything that does not require those identities or decisions.**

Human steps are limited to actions that require browser identity, secret custody, or an
independent trust decision. The human surface is five action kinds only:

1. **Sign up** for a service (browser-only).
2. **Mint a credential** in a dashboard (browser-only — no API bootstraps the first token).
3. **Paste a secret** through the selected store-provider-credential operation;
   the agent must never see the plaintext.
4. **Choose and review repository tool pins** before trusting executable `mise.toml`
   behavior; the agent that proposes a config must not approve its own trust boundary.
5. **Run a privileged mutation after credential narrowing** through the selected
   operation's HUMAN handoff, without giving the agent privileged credentials.

Everything else — repository changes, verification, imports, and plans — is the agent's.

## Step 0 — read the repo config (AGENT, always first)

Before any resume scan, check for a legacy `.infra-copilot/` directory or
`.claude/infra-copilot.local.md`. If either exists, report it as unsupported and stop; do not
read, copy or migrate it. For `infra-setup` on a directory with neither a `.copier-answers.yml` nor a README Config
block, render the Template first (`template-render` in [`steps.yaml`](steps.yaml)).
`infra-import` adopts it instead (`template-adopt`); every other skill stops and hands off. Run `template-contract` before trusting a
rendered repo: an older Template tag proposes `copier update`, and a bare commit hands off.
Then read the Config block from the current repo's root
`README.md`, the fenced YAML between `<!-- infra:config start -->` and
`<!-- infra:config end -->`. If the block is missing, emit the handoff block, show the
schema and wait — never guess org/domain/IDs, and never hand-write Template-owned README
text. Write only inside the block's `# infra:customization` markers, refuse edits outside
them, and hand off rather than guess when those markers are missing or unbalanced:
[`config.md`](config.md#editing-the-config-block). Once a
config is loaded, validate the execution choice using [config.md](config.md) before preflight, any
`when` evaluation, check, or run. Missing,
empty, or invalid `backend` means stop and emit the migration handoff in
[`config.md`](config.md#migration-existing-configs-without-backend); existing `cloud {}`
blocks are migration evidence for setup, never an inferred default. `infra-status`
reports this handoff read-only. Only after validation, export the shell vars every check
depends on — including the implementation selector used by [operations](operations.md). Full schema, migration
rules, and export block: [`config.md`](config.md).

Validate declared leaves and the optional `leaf_backends` map as well. Build the effective
inventory before preflight; export both services' configuration when both are present.
Evaluate repository service, bootstrap subset, named leaf, and Phase 6 entry selectors
according to [operations](operations.md#selection-and-resume), never filter all steps by
the repository default. Reload the complete inventory after config changes; export
`NEW_PROVIDER_BACKEND` for each entry and clear the preceding entry's credential exports.
Status, import, add and prune select execution for their target leaf with the same map.
Before accepting Actions evidence, run `checks/workflow-routing.sh` to verify static
workflow literals agree with effective config. A mismatch is red; unreadable agreement
is unknown. Neither permits a migration or an apply to proceed. With no HCP leaf the check
needs no route step, because there is nothing to route; it then passes on the plan
workflow's path filter and fork guard plus the absence of `hcp` routing.

Immediately after a credential-establishing member turns green, refresh config's selected
credential exports before evaluating the next member, even if its operation is not yet green. The selected implementation
owns export precedence; never invent an execution credential locally.

## Actors

Every step in [`steps.yaml`](steps.yaml) is tagged with who performs it:

| Tag | Meaning | Behaviour |
|---|---|---|
| **`AGENT`** | Agent runs it (shell, `gh`, `terraform`, execution API). | Execute. Verify with the step's `check`. Continue on green. |
| **`HUMAN`** | Requires signup, dashboard identity, secret custody, executable-config review, or post-handoff execution authority intentionally withheld from the agent. | **Stop.** Emit the handoff block. Wait for `done`. Then run the `check` before continuing. |

### The handoff block

When a step is `HUMAN`, do **not** guess or fake it. Stop and print a block of this shape,
then wait. Fill every non-secret value from the Config block; never leave a placeholder the
human has to look up.

```text
┌─ HUMAN ACTION NEEDED ─────────────────────────────
│ Step:   <id> — <title>
│ Why:    <one line — what this unblocks>
│ Run in your own terminal:
│   <one command, exact, values filled in>
│   → <one line: what it changes>
│ Or in the browser:
│   <form name>: <deep link>
│   | Field | Value |
│ I will check: <the step's check_summary>
│ When done, reply "done" and I'll verify.
└───────────────────────────────────────────────────
```

Render a step from its structured fields:

- **Empty Config values.** If a command or link needs a Config value that is empty, stop and
  ask for it as a decision. Never print an empty or guessed value; a wrong GCS bucket location,
  for one, cannot be changed afterwards.
- **CLI first.** A step's `cli` entries are the commands; print the ones that match the
  Config (a `gcs` entry only for a `gcs` backend), each with its one-line effect. Use the UI
  only for what has no CLI or API: signups, OAuth consent, minting a first token, creating a
  GitHub App.
- **UI forms.** Each `ui` entry is one form: its deep link, then its complete table, one
  `field | value` row per line. Never abbreviate a form against another one.
- **Both.** A step that carries `cli` or `ui` and also a `run` keeps in `run` only what the
  agent must do around the human's work (record a decision, record review evidence). Print
  the commands and forms to the human; act on the `run` text yourself, never as a command
  for them to copy.
- **Unconverted steps.** A step with only free-text `run` prints that text under `Do this:`
  with a numbered list, as before, and ends with `I will check:` followed by what its
  `check` proves.
- **Secrets stay out of the agent's context.** A command that takes a secret reads it from a
  hidden prompt (`gh secret set` prompts), `read -rs`, or a file (`< key.pem`). The block
  tells the human to run it in their own terminal, never to paste the value into the
  conversation, and never to run it through the agent. A value that goes to several places
  is read once and fanned out.
- **Pace it.** Hand off one sub-step, or a small group of related ones, per block rather than
  the whole step at once. After each `done`, observe what you can by **name only** with a
  read-only probe of your own (`gh secret list`, `gh variable list`, a `gh api` GET) — never
  read a value — then re-emit a block holding only what is still missing, with a line
  stating what you observed. The manifest carries no probe list: the probe is the read-only
  counterpart of the verb the step's commands use. Only the step's `check` decides that the
  step is finished.
- **Show the verification.** The block ends with `I will check:`, so the human knows what
  done means. That line restates the step's `check_summary`; it never replaces the check.

After the human replies `done` for the last sub-step, run the step's `check`. If it fails,
re-emit the handoff with what you observed — never silently proceed past a red check.

### Asking a decision

The handoff block above unblocks a step: it names work only a human can do and waits for
`done`. A **decision** is different — the answer changes what the agent does next, and
the answers are enumerable. Which provider flavor to adopt (`infra-add`), whether to scaffold a
missing config (`infra-setup`), whether a discovered resource is adopted or excluded
(`infra-import`): each is a choice, not a handoff.

Ask exactly one logical decision and wait for its result. Use the host's native question
tool only when that named tool is currently declared **and** allowed **and** its
capability record in [`hosts.md`](hosts.md) supports the request's mode and choice count.
Otherwise render the identical request as text.

The ceiling counts **the choices you send**. Where `hosts.md` records custom input as
`host-supplied` the tool appends `Other` itself and you must not list one, so three
explicit options is three choices; everywhere else you send `Other` and it counts.

Two consequences of that rule worth stating, because they are the ones that bite:

- The tool names differ per host — `AskUserQuestion`, `request_user_input`,
  `ask_question`, `question` — so never name one in a skill body. Read
  [`hosts.md`](hosts.md) for the running host and use what it lists, or fall back.
- A mode recorded as absent or `not recorded` means fall back, not improvise — a
  multi-select request on a host recorded for binary and single is a text question.
  `not recorded` **custom input** never forces the fallback; it only means you supply
  `Other` yourself and count it.

The text fallback is the same request, rendered:

```text
┌─ DECISION NEEDED ─────────────────────────────────
│ Question: <one line — the single decision>
│ Why:      <what this changes downstream>
│   1. <option> — <consequence>
│   2. <option> — <consequence>
│   3. Other — enter a custom response
│ Reply with <one number | as many numbers as apply, comma-separated>, or your own answer.
└───────────────────────────────────────────────────
```

The reply line is **mode-sensitive**: a single-select decision asks for one number, a
multi-select decision asks for as many as apply. Multi-select is the mode most likely to
reach this block — Codex is recorded for binary and single only — and a request that
silently arrives as single-select is a different question from the one asked.

Always offer `Other — enter a custom response` in the fallback, and as an explicit choice
on any host whose custom input is not `host-supplied`. A decision the agent forces into
its own list is a decision it made.

## Resume protocol

Every skill here is **idempotent and resumable**. Before doing anything, walk the steps in
this skill's scope (its phase range of [`steps.yaml`](steps.yaml)) top to bottom and run
each step's `check` to discover where things already stand. Resume at the first step whose
check is red. An all-green scope means "already done, nothing to do."

Phase 6 is parameterized rather than GCP-specific. Export
`ADDITIONAL_PROVIDER_NAMES` and the flattened `ADDITIONAL_PROVIDER_MISE_TOOLS`, then run
`new-provider-inventory` once; that manifest check catches an extra Terraform leaf with
no durable adoption record, an unclassified non-bootstrap mise pin, or an explicitly
marked provider tool omitted from the declarations. Provider pins use
`# infra-skills:provider-cli <key>` and unrelated pins use
`# infra-skills:general-tool <key>`, so omissions are detectable without putting
general-purpose repository tools in the provider inventory.
Scaffold and verify the decision and leaf for every entry, run every applicable provider
toolchain trust gate, and only then walk each entry's remaining `new-provider-*` steps.
This ordering prevents a provider CLI declared under a later entry from being executed
before its HUMAN review. On `infra-add` and `infra-status`, when inventory shows a provider entry
whose toolchain gate is not yet green, run only the system `mise --version` check, the
inventory, and that entry's Phase 6 checks through `new-provider-toolchain` before the
full mise preflight. The full mise check requires current trust and must not steal this
resumable HUMAN handoff by reporting a generic preflight failure first. Conditional
provider entries also remain inactive because no per-entry `NEW_PROVIDER_MISE_TOOLS` is
exported yet. After all
toolchain gates are green, export each entry in turn and run the complete preflight so
every reviewed provider CLI is version-checked before its runbook commands. An
empty list means the optional phase is not applicable only when the inventory check is
green. When `infra-add` was explicitly invoked to adopt a provider that has no matching entry,
retain the validated requested provider slug as `NEW_PROVIDER` and instantiate
`new-provider-decision` once in bootstrap mode. Leave the other `NEW_PROVIDER*` values
empty so its check stays red, except `NEW_PROVIDER_BACKEND`, which initially equals the
validated default. Ask the HUMAN to record an override together with the new declaration
if another execution service is desired; unknown override keys cannot precede adoption.
After the HUMAN records the decision and config entry,
reload config and continue the normal per-entry scan. The empty-list shortcut must never
discard an explicit adoption request.

For each entry, `new-provider-toolchain` is applicable only when its `mise_tools` list is
non-empty. The decision records the list before scaffolding, the inventory rejects an
actual provider pin omitted from all entries, and all applicable HUMAN trust gates verify
their declared pins, resolved executable paths, and active mise versions before any
provider CLI command runs. An empty list skips that gate
only when the actual tool inventory confirms no provider pin needs it. The workspace-access step precedes
detailed workspace verification because the plan-only credential cannot read an ungranted
workspace. Its bootstrap check treats only a 404 as expected HUMAN work and keeps network,
authentication, and API failures unverifiable. After the workspace is visible, the next
check independently re-derives its detailed settings, and the separate plan-access check
proves the restored restricted credential can plan but cannot apply or update workspaces.
The access check scopes both repository-derived visibility and Plan requirements to the
current provider while still auditing every visible workspace for apply/update capability. This
lets a later provider reach its own bootstrap handoff without weakening the global
negative-permission audit.

The credential handoff records a real, non-future UTC `credentials_verified_at` in committed config only after
the destination custody/identity is verified, together with `credentials_backend` equal
to the effective backend. Clear both on a route change; legacy unbound attestations prove
only HCP custody, never Actions. For the cold-start path without reviewed jq, follow
config.md's toolchain-pin-only exception and execute the resolver before service checks.
The HUMAN installs every declared variable before recording it. `new-provider-plan` accepts or reuses only a
run created after the entire recorded UTC second and the workspace's latest `updated-at`,
so a prior workspace run cannot prove the new least-privilege credential or reconciled
execution settings work.

`infra-setup` renders the Template (`template-render`, then `template-contract`) before
anything else, with `INFRA_REFERENCES` exported and no config read. After that it has one
cold-start ordering rule: first confirm that the `mise` command itself is
available, then begin its resume scan with phase 0's `toolchain-pin` step, then `backend-cli-pin`
(green at once unless an object-storage state backend needs its CLI pinned). Do not run the
pin-dependent preflight entries (`mise`'s full contract, the `terraform`/`gh`/`jq` tool
checks or the backend CLI check) before those steps have established committed pins. Once
both are green, run the full preflight and continue the
resume scan at the selected `bootstrap-state` operation. This keeps the fail-fast gate
while giving a missing toolchain an owned, resumable step.
`infra-status` remains read-only: it reports the same failed step but never executes its `run`.

```text
for step in resolved_members(scope(steps.yaml), config):
    if step.not_applicable:
        record(step, "N/A", step.not_applicable)
        continue
    if step.when and not eval(step.when):
        record(step, "N/A", "condition false")
        continue
    rc = run(step.check)
    if rc == 0:
        record(step, "passed")
        if step.refresh_credentials:
            refresh_selected_config_exports() # before the next member, not after aggregation
    elif not step.tri_state:
        resume here                     # two-state: any non-zero is red
    elif rc == 1:
        resume here
    elif rc == 2:
        report "? {step.id} — could not verify: <stderr>", STOP, do NOT run step.run
    else:
        report "? {step.id} — unexpected check exit code {rc}", STOP, do NOT run step.run
emit_report(group(records, phase, operation_or_id, provider_entry))
```

Never assume state from memory or a prior session — always re-check. See
[`steps.yaml`](steps.yaml) for the runtime contract (which shell vars to export first).

### Running the scan in an isolated context

The scan is read-only, walks every phase, and produces a large amount of intermediate
output — API JSON, per-step exit codes, tool versions — whose only consumer is the phase
table and the verdict. **`infra-status` and only `infra-status`** may delegate it to the
**`infra-auditor`** agent — and only when [`hosts.md`](hosts.md) records a subagent
manifest for this host **and** the invocation tool that row records is currently declared
and allowed.

Both gates, for the same reason the question rule needs both: the record says the agent
was shipped, never that this session can reach it. Hosts gate tools per session, so a
`infra-status` run where the recorded tool is denied would meet a shipped row and then fail on
the call — replacing the scan it promised with an error. A denied tool is a fallback
condition, not an error condition.

Read the tool's name from the **Invocation tool** column, the same way the decision rule
reads the question tool: never carry one in a skill body. A row whose invocation tool is
`not recorded` cannot clear the availability gate at all, which is one more reason such a
row is not shipped.

What the agent returns is [`status.md`](status.md)'s report **in full**: the preflight
line, the phase table, and the verdict. Delegation moves where the scan runs, never what
it reports. The preflight line is the part most easily lost that way, and losing it hides
a missing or drifted tool pin — the finding that most often explains a plan a reviewer
cannot reproduce. What isolation removes is the intermediate output — API JSON, per-step
exit codes — which had no other consumer anyway.

Supporting subagents is not the same as having this one. Read the running host's
subagent row in [`hosts.md`](hosts.md): delegate only where that row is marked shipped,
and run the scan inline everywhere else. Do not carry a host name in your head for this —
the row is the authority, and which hosts ship changes as their dialects get exercised.

Where several hosts share one discovery directory, at most one of them can ship, because
their `tools` dialects are incompatible and the others silently load nothing from it.
Delegating on such a host would call an agent that is not there, in place of the scan the
skill promised. Running inline is not a downgrade: the agent is an isolation boundary,
never a second set of rules, so the inline result is the same result.

`infra-setup`, `infra-import`, `infra-prune`, and `infra-add` must run their resume scan themselves, even though
it looks like the same walk. It is not: the auditor follows [`status.md`](status.md), which
deliberately *substitutes* [read-run-status](operations.md#read-run-status) evidence for
checks that touch the working tree. These substitutions are correct for a report and
wrong for resumption: action checks judge the current checkout. Delegation could accept
an older committed run or stop at unknown, leaving interrupted work untouched.

`infra-prune` is in that list for a different reason, and the difference is worth stating rather
than letting the sentence above cover it by proximity. Its resume scan is the single
`prune-spent-imports` step — a pure git read that `infra-status` runs directly rather than
substituting, so nothing is lost to a substitution. What it would lose is the scan itself:
the auditor returns [`status.md`](status.md)'s report, which answers "what is the state of
this repository" and not "is there a spent block here to remove".

Its grant carries no write or edit tool, which narrows the surface the read-only contract
has to defend — though it does carry shell access, so the contract is still a rule and not
a sandbox. Where no subagent surface exists, run the same scan
inline — the agent is an isolation boundary, never a second set of rules.

### Operation selection and conditional steps

Follow [operations.md](operations.md#selection-and-resume) to resolve the validated
config choice to implementation members. A shared contract may have several ordered
members; execute every applicable member and retain its actor and check semantics.
Report the operation once, with the member ID identifying a failure or handoff.

After implementation selection, evaluate a member's `when` exactly as written with
config's exported variables. A false condition skips check/run/handoff and is N/A with
its reason. Explicit `not_applicable` records a service-specific mechanism that does not
exist in that implementation; it does not prove the shared safety contract green.

### Exit code 2 — could not verify

A check may exit **2** to mean *the evidence could not be read* — a missing export, an
unauthenticated CLI, a failed API call — as distinct from exit 1, *the thing being checked
is wrong*.

**This applies only to steps carrying `tri_state: true` in
[`steps.yaml`](steps.yaml).** Every other check is two-state: any non-zero means red,
full stop. That distinction is not cosmetic — ordinary tools already use 2 for their own
reasons. `jq` exits 2 when its input file does not exist, which is exactly the cold-start
state of a cold credential check, so treating 2 as "cannot verify" everywhere would refuse to
run the login step that creates the file and would block every greenfield bootstrap.

For a `tri_state` step, treat 2 as neither green nor red:

- Report the step as `?` with the check's own stderr, which names the cause.
- **Do not execute the step's `run`.** A `run` describes how to fix a real failure; on a 2
  nothing has been shown to be broken, so following it can do harm. `status-check-context`
  is the clearest case: its `run` tells you to edit branch protection, which is exactly the
  wrong instruction when the only problem is that `gh` is not logged in.
- Fix the named precondition, then re-run the scan from the same step.

For a `tri_state` step only exit **1** means resume-and-fix. Any other unexpected code is
treated like a 2 — reported, not acted on — because a code the check does not define is
not evidence about the repository either. A two-state step keeps the simple rule: non-zero
is red.

## Preflight (AGENT)

Confirm the toolbox. All of these are the agent's to install if missing — none need a human.

```sh
terraform version      # provisioning + import blocks
gh --version           # GitHub CLI — repo ops, Pages, App install checks
jq --version           # JSON wrangling for execution/provider APIs
curl --version         # execution + provider REST
mise --version         # reads committed pins and enforces the lockfile
```

**Installed is not activated.** `mise install` downloads the pinned tools without
putting them on `PATH`. Every check below invokes a bare binary, so activate the
environment first (`eval "$(mise activate bash)"`, or the hook for the running shell) or
run each command through `mise exec --`. Skipping this compares a system binary against
the repository pin and reports drift that does not exist.

**Pinned, not merely present.** A tool that runs is not the same as the tool the repo
agreed on. Two contributors can both clear a `>= 1.9` floor on Terraform 1.9 and 1.15 and
get plans that render differently. So the `preflight` block in [`steps.yaml`](steps.yaml)
asserts *parity with the repo's committed pin*. The default manifest requires
`mise.toml` + `mise.lock` and reads each exact key with `mise config get --file`; it never
uses the active mise environment as evidence of what the repository committed.
See [`docs/setup.md`](docs/setup.md#6-local-development) and
[`decisions.md.example`](decisions.md.example) (the Decisions table rows).

Report the committed pin and whether the running binary matches it:

| State | Meaning | Report as |
|---|---|---|
| pinned, matches | repo pin and running binary agree | `terraform 1.15.9 ✓ (pinned)` |
| pinned, differs | drift — the reviewed plan may not be the applied one | `terraform 1.13.0 ✗ (pinned 1.15.9)` |
| pin missing | repository contract is incomplete | `terraform 1.15.9 ✗ (pin missing)` |

`mise current <tool>` is deliberately forbidden here. It reports the active version,
which can come from user/global configuration and can be empty even when it exits zero.
Read `./mise.toml` explicitly, require a non-empty exact value, and compare the binary to
that value. If a consuming repo chooses another manager, its manifest checks must read
that manager's committed pin directly.

For `infra-setup`, phase 0's `toolchain-pin` HUMAN step owns bootstrapping missing `mise.toml`
and `mise.lock` from the constrained example in
[`docs/setup.md`](docs/setup.md#6-local-development). Run its check, follow the handoff
protocol if red, and only then run the pin-dependent preflight checks. After the Terraform
check passes, export the value needed by Phase 1:

```sh
export TERRAFORM_VERSION=$(mise config get --file ./mise.toml tools.terraform)
```

Do not perform this export during config loading: a fresh repository has not established
the toolchain contract yet. `infra-status` remains read-only and reports missing pin files
instead of creating them.

Then verify the credentials required by the selected operations using their reference
contracts. Report missing or unreadable credentials without exposing values.
