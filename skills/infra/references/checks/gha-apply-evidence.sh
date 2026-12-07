#!/bin/sh
# Apply evidence for the phase-4 and phase-6 `*-gha` plan checks, used when no plan run
# covers the leaf's newest change.
#
# A push to main runs terraform-apply.yml, not terraform-plan.yml, so right after a merge
# main has no plan run at HEAD unless someone dispatched one (#197). Every apply-<leaf>
# job computes a fresh, refreshed, locked plan before it applies, so a successful one is
# at least as strong as a plan run. It only counts for this revision when its commit sits
# between the leaf's newest relevant change (<target-sha>) and HEAD: inside that range
# the leaf's files are the ones HEAD has. A skipped or failed apply-<leaf> job never
# counts.
#
# Read-only: `gh run list` / `gh run view` reads and `git merge-base`. Safe for
# infra-skills:infra-status. Requires $REPO (owner/name).
#
# Usage: gha-apply-evidence.sh <leaf> <target-sha>
#
# Runs are judged newest first, by the apply-<leaf> job alone: every apply run applies
# every leaf, so a run that failed overall can still hold a good apply-<leaf> job, and a
# run that succeeded overall says nothing about a newer one. The first in-range run whose
# apply-<leaf> job finished decides: success is evidence, a failure is a finding that no
# older success may hide. Cancelled, skipped and in-flight jobs decide nothing.
#
# Exit codes:
#   0  the newest finished apply-<leaf> job between <target-sha> and HEAD succeeded
#   1  it failed, or none is among the newest 100 apply runs on main, or GitHub has not
#      registered terraform-apply.yml yet (no apply has ever run)
#   2  COULD NOT VERIFY — missing input, a gh read failed, or git could not evaluate
#      ancestry (a shallow clone). Never evidence of a missing apply.
set -u

cannot_verify() { echo "CANNOT VERIFY: $1" >&2; exit 2; }

[ -n "${REPO:-}" ] || cannot_verify 'REPO is required'
leaf=${1:-}
target=${2:-}
[ -n "$leaf" ] && [ -n "$target" ] || cannot_verify 'usage: gha-apply-evidence.sh <leaf> <target-sha>'

err=$(mktemp) || cannot_verify 'mktemp failed'
trap 'rm -f "$err"' EXIT
# No --status filter: the run's overall outcome is not the leaf's (see above).
runs=$(gh run list --repo "$REPO" --workflow terraform-apply.yml --branch main \
  --limit 100 --json databaseId,headSha \
  -q '.[] | "\(.databaseId) \(.headSha)"' 2>"$err")
case $? in
  0) : ;;
  *)
    # GitHub does not know a workflow file that was only committed to a branch and never
    # ran: during first setup that means no apply evidence yet, not an unreadable API.
    if grep -q 'could not find any workflows named' "$err"; then
      echo "no plan run covers this revision and terraform-apply.yml has never run; dispatch terraform-plan.yml on this branch" >&2
      exit 1
    fi
    cannot_verify 'apply runs on main could not be read' ;;
esac

# Returns 0 when $1 is an ancestor of (or equal to) $2, 1 when not; exits 2 otherwise.
is_ancestor() {
  git --no-optional-locks merge-base --is-ancestor "$1" "$2" 2>/dev/null
  rc=$?
  [ "$rc" -le 1 ] || cannot_verify "git could not evaluate ancestry (exit $rc; shallow clone?)"
  return "$rc"
}

old_ifs=$IFS
IFS='
'
for line in $runs; do
  IFS=$old_ifs
  run_id=${line%% *}
  run_sha=${line#* }
  [ -n "$run_id" ] && [ -n "$run_sha" ] && [ "$run_id" != "$line" ] || continue
  # A commit this checkout does not have (main moved on since the last fetch) cannot be an
  # ancestor of HEAD, so it is not evidence for this revision either way.
  git --no-optional-locks cat-file -e "$run_sha^{commit}" 2>/dev/null || continue
  is_ancestor "$target" "$run_sha" || continue
  is_ancestor "$run_sha" HEAD || continue
  conclusion=$(gh run view "$run_id" --repo "$REPO" --json jobs \
    -q "[.jobs[] | select(.name==\"apply-$leaf\") | .conclusion // \"\"][0] // \"\"" 2>/dev/null) ||
    cannot_verify "apply run $run_id could not be read"
  case $conclusion in
    success)
      echo "apply-$leaf passed in apply run $run_id at $run_sha, which covers this revision"
      exit 0 ;;
    failure|timed_out|startup_failure)
      echo "apply-$leaf $conclusion in apply run $run_id at $run_sha, the newest finished apply covering this revision" >&2
      exit 1 ;;
  esac
done
IFS=$old_ifs

echo "no plan run and no finished apply-$leaf job among the newest 100 apply runs on main covers this revision; dispatch terraform-plan.yml on this branch" >&2
exit 1
