#!/bin/sh
# Plan evidence for the phase-4 and phase-6 `*-gha` plan checks: a plan run on this branch,
# or else an apply run on main, that ran the leaf's relevant files as HEAD has them.
#
# A push to main runs terraform-apply.yml, not terraform-plan.yml, so right after a merge
# main has no plan run at HEAD unless someone dispatched one (#197). Every apply-<leaf>
# job computes a fresh, refreshed, locked plan before it applies, so a successful one is
# evidence for the configuration and the write credential. It never authenticates the
# read-only plan credential: only a plan run does that (object-storage.md, get-plan).
#
# Read-only: `gh run list` / `gh run view` reads and `git` object reads. Safe for
# infra-skills:infra-status. Requires $REPO (owner/name).
#
# Usage: gha-plan-evidence.sh <leaf> <target-sha> <path>...
#   <target-sha>  the newest commit that changed any <path>
#   <path>...     the leaf's relevant committed inputs
#
# A run counts only when its commit contains <target-sha>, is in HEAD's history (for
# apply runs) and has the same <path> contents as HEAD: ancestry alone does not prove
# it, because a merge can keep another parent's files.
#
# Runs are judged newest first. Plan runs on this branch come first: the first covering
# run that finished decides. A failed run, or a failed plan-<leaf> job in a run still in
# flight, is a finding that no apply may hide. Cancelled runs and runs that skipped the
# leaf decide nothing. If no plan run decides, apply runs on main are judged the same
# way by their apply-<leaf> job alone: every apply run applies every leaf, so a run that
# failed overall can still hold a good apply-<leaf> job.
#
# Exit codes:
#   0  the deciding plan-<leaf> or apply-<leaf> job succeeded
#   1  it failed, or no run decides (none among the newest 10 plan runs on this branch
#      and 100 apply runs on main), or GitHub has not registered terraform-apply.yml yet
#   2  COULD NOT VERIFY - missing input, a gh read failed, git could not compare (a
#      shallow clone), or a plan run that failed is at a commit this checkout has not
#      fetched. Never evidence of a missing plan.
set -u

cannot_verify() { echo "CANNOT VERIFY: $1" >&2; exit 2; }

[ -n "${REPO:-}" ] || cannot_verify 'REPO is required'
leaf=${1:-}
target=${2:-}
[ "$#" -ge 3 ] && [ -n "$leaf" ] && [ -n "$target" ] ||
  cannot_verify 'usage: gha-plan-evidence.sh <leaf> <target-sha> <path>...'
shift 2

err=$(mktemp) || cannot_verify 'mktemp failed'
trap 'rm -f "$err"' EXIT

# Returns 0 when $1 is an ancestor of (or equal to) $2, 1 when not; exits 2 otherwise.
is_ancestor() {
  git --no-optional-locks merge-base --is-ancestor "$1" "$2" 2>/dev/null
  rc=$?
  [ "$rc" -le 1 ] || cannot_verify "git could not evaluate ancestry (exit $rc; shallow clone?)"
  return "$rc"
}

# Returns 0 when run commit $1 ran this revision's files <path>... ($2...), 1 when it did not.
covers() {
  sha=$1
  shift
  # A commit this checkout does not have (pushed since the last fetch) cannot be compared.
  git --no-optional-locks cat-file -e "$sha^{commit}" 2>/dev/null || return 1
  is_ancestor "$target" "$sha" || return 1
  git --no-optional-locks diff --quiet "$sha" HEAD -- "$@" 2>/dev/null
  rc=$?
  [ "$rc" -le 1 ] || cannot_verify "git could not compare $sha with HEAD (exit $rc)"
  return "$rc"
}

# Prints the conclusion of job $2 in run $1 ("" when absent or unfinished); exits 2 if unreadable.
job_conclusion() {
  gh run view "$1" --repo "$REPO" --json jobs \
    -q "[.jobs[] | select(.name==\"$2\") | .conclusion // \"\"][0] // \"\"" 2>/dev/null ||
    cannot_verify "run $1 could not be read"
}

# Plan runs on this branch. On a detached HEAD the branch is empty (#195).
branch=$(git branch --show-current 2>/dev/null || git rev-parse --abbrev-ref HEAD)
plan_runs=$(gh run list --repo "$REPO" --workflow terraform-plan.yml --branch "$branch" --limit 10 \
  --json databaseId,conclusion,event,headSha \
  -q '.[] | select(.event=="pull_request" or .event=="workflow_dispatch") | "\(.databaseId) \(.headSha) \(.conclusion)"' \
  2>/dev/null) || cannot_verify 'plan runs could not be read'

old_ifs=$IFS
IFS='
'
for line in $plan_runs; do
  IFS=$old_ifs
  run_id=${line%% *}
  rest=${line#* }
  run_sha=${rest%% *}
  conclusion=${rest#* }
  [ "$conclusion" = "$rest" ] && conclusion=''
  case $run_id in *[!0-9]*|'') cannot_verify "unreadable plan run: $line" ;; esac
  [ -n "$run_sha" ] && [ "$run_id" != "$line" ] || cannot_verify "unreadable plan run: $line"
  if ! git --no-optional-locks cat-file -e "$run_sha^{commit}" 2>/dev/null; then
    # Pushed since the last fetch: it may have HEAD's files, so a failure there cannot be
    # skipped in favour of an older success. Anything else from it is not evidence.
    case $conclusion in
      failure|timed_out|startup_failure) job=$conclusion ;;
      *) job=$(job_conclusion "$run_id" "plan-$leaf") || exit 2 ;;
    esac
    case $job in
      failure|timed_out|startup_failure)
        cannot_verify "plan run $run_id at unfetched $run_sha ended $job; fetch and re-check" ;;
    esac
    continue
  fi
  covers "$run_sha" "$@" || continue
  case $conclusion in
    failure|timed_out|startup_failure)
      echo "plan run $run_id at $run_sha covers this revision and ended $conclusion" >&2
      exit 1 ;;
  esac
  job=$(job_conclusion "$run_id" "plan-$leaf") || exit 2
  case $job in
    failure|timed_out|startup_failure)
      echo "plan-$leaf $job in plan run $run_id at $run_sha, which covers this revision" >&2
      exit 1 ;;
    success)
      if [ "$conclusion" = success ]; then
        echo "plan-$leaf passed in plan run $run_id at $run_sha, which covers this revision"
        exit 0
      fi ;;
  esac
  # In flight, cancelled, or a run that skipped this leaf: it decides nothing.
done
IFS=$old_ifs

# No plan run decides: apply runs on main. No --status filter, because the run's overall
# outcome is not the leaf's (see above).
apply_runs=$(gh run list --repo "$REPO" --workflow terraform-apply.yml --branch main \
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

IFS='
'
for line in $apply_runs; do
  IFS=$old_ifs
  run_id=${line%% *}
  run_sha=${line#* }
  [ -n "$run_id" ] && [ -n "$run_sha" ] && [ "$run_id" != "$line" ] || continue
  covers "$run_sha" "$@" || continue
  is_ancestor "$run_sha" HEAD || continue
  job=$(job_conclusion "$run_id" "apply-$leaf") || exit 2
  case $job in
    success)
      echo "apply-$leaf passed in apply run $run_id at $run_sha, which covers this revision"
      exit 0 ;;
    failure|timed_out|startup_failure)
      echo "apply-$leaf $job in apply run $run_id at $run_sha, the newest finished apply covering this revision" >&2
      exit 1 ;;
  esac
done
IFS=$old_ifs

echo "no plan run on this branch and no finished apply-$leaf job among the newest 100 apply runs on main covers this revision; dispatch terraform-plan.yml on this branch" >&2
exit 1
