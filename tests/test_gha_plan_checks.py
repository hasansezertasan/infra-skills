"""Unreadable Actions evidence is distinct from a known failed or missing plan."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

REFERENCES = Path(__file__).resolve().parents[1] / '.ai-rulez/skills/infra/references'
MEMBERS = ('plan-cloudflare-gha', 'plan-github-gha', 'new-provider-plan-gha')


@unittest.skipUnless(os.name == 'posix' and shutil.which('jq'), 'POSIX shell and jq required')
class ActionsPlanEvidenceTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.checkout = Path(temporary.name)
        for relative_path in ('terraform/cloudflare', 'terraform/github', 'terraform/gcp',
                              '.github/workflows', 'references/checks', 'bin'):
            (self.checkout / relative_path).mkdir(parents=True)
        (self.checkout / 'README.md').write_text('backend: object-storage\n')
        for provider_name in ('cloudflare', 'github', 'gcp'):
            (self.checkout / f'terraform/{provider_name}/versions.tf').write_text('terraform {}\n')
        subprocess.run(['git', 'init', '-q'], cwd=self.checkout, check=True)
        subprocess.run(['git', 'add', 'terraform', 'README.md'], cwd=self.checkout, check=True)
        subprocess.run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.com',
                        'commit', '-qm', 'public plan fixture'], cwd=self.checkout, check=True)
        head = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=self.checkout, check=True,
                              capture_output=True, text=True).stdout.strip()
        # Execution routing has separate behavioral coverage. Isolate API failures here.
        (self.checkout / 'references/checks/workflow-routing.sh').write_text('#!/bin/sh\nexit 0\n')
        shutil.copy(REFERENCES / 'checks/gha-apply-evidence.sh', self.checkout / 'references/checks/')
        self.head = head
        gh_command = self.checkout / 'bin/gh'
        gh_command.write_text('''#!/bin/sh
query=''
previous=''
for argument in "$@"; do
  [ "$previous" = -q ] && query=$argument
  previous=$argument
done
case "$*" in
  'run list '*terraform-apply.yml*)
    if [ "$TEST_APPLY_LIST_EXIT" != 0 ]; then
      printf '%s\\n' "$TEST_APPLY_LIST_STDERR" >&2; exit "$TEST_APPLY_LIST_EXIT"
    fi
    printf '%s\\n' "$TEST_APPLY_RUNS" ;;
  'run list '*) [ "$TEST_LIST_EXIT" = 0 ] || exit "$TEST_LIST_EXIT"; printf '%s\\n' "$TEST_RUN_INFO" ;;
  'run view 45'[0-9]*)
    # Apply runs: real job JSON through the caller's own filter, so a broken filter fails.
    run_id=$3
    eval "jobs=\\${TEST_APPLY_JOBS_$run_id:-}"
    printf '%s' "${jobs:-{\\"jobs\\":[]\\}}" | jq -r "$query" ;;
  'run view '*) [ "$TEST_VIEW_EXIT" = 0 ] || exit "$TEST_VIEW_EXIT"; printf '%s\\n' "$TEST_JOB_NAMES" ;;
  *) exit 99 ;;
esac
''')
        gh_command.chmod(0o755)
        self.environment = {**os.environ, 'PATH': f'{self.checkout / "bin"}{os.pathsep}{os.environ["PATH"]}',
                            'INFRA_REFERENCES': str(self.checkout / 'references'),
                            'REPO': 'acme/infra', 'NEW_PROVIDER': 'gcp',
                            'TEST_LIST_EXIT': '0', 'TEST_VIEW_EXIT': '0',
                            'TEST_RUN_INFO': json.dumps({'databaseId': 123, 'headSha': head,
                                                         'conclusion': 'success', 'event': 'workflow_dispatch'}),
                            'TEST_JOB_NAMES': 'plan-cloudflare\nplan-github\nplan-gcp',
                            'TEST_APPLY_LIST_EXIT': '0', 'TEST_APPLY_LIST_STDERR': '',
                            'TEST_APPLY_RUNS': ''}

    def check_evidence(self, member_name: str, **overrides: str) -> subprocess.CompletedProcess[str]:
        manifest_text = (REFERENCES / 'steps.yaml').read_text()
        member_body = manifest_text.split(f'  - id: {member_name}\n')[1].split('  - id: ')[0]
        check_body = textwrap.dedent(member_body.split('    check: |\n')[1].split('    produces:')[0])
        return subprocess.run(['sh', '-c', check_body], cwd=self.checkout,
                              env={**self.environment, **overrides}, capture_output=True, text=True)

    def test_list_and_view_api_failures_are_unknown_for_every_plan_member(self) -> None:
        for member_name in MEMBERS:
            for failures in ({'TEST_LIST_EXIT': '4'}, {'TEST_LIST_EXIT': '1'}, {'TEST_VIEW_EXIT': '4'},
                             {'TEST_VIEW_EXIT': '1'}, {'TEST_RUN_INFO': '{broken json'}):
                with self.subTest(member=member_name, failures=failures):
                    self.assertEqual(self.check_evidence(member_name, **failures).returncode, 2)

    def test_successful_plans_pass_for_every_plan_member(self) -> None:
        for member_name in MEMBERS:
            with self.subTest(member=member_name):
                completed = self.check_evidence(member_name)
                self.assertEqual(completed.returncode, 0, completed.stderr)

    def test_known_missing_or_failed_plans_are_red(self) -> None:
        failed_run = json.loads(self.environment['TEST_RUN_INFO'])
        failed_run['conclusion'] = 'failure'
        for member_name in MEMBERS:
            for evidence in ({'TEST_RUN_INFO': 'null'}, {'TEST_JOB_NAMES': ''},
                             {'TEST_RUN_INFO': json.dumps(failed_run)}):
                with self.subTest(member=member_name, evidence=evidence):
                    self.assertEqual(self.check_evidence(member_name, **evidence).returncode, 1)

    def no_plan_run(self, **overrides: str) -> dict[str, str]:
        return {'TEST_RUN_INFO': 'null', **overrides}

    @staticmethod
    def jobs(**conclusions: str) -> str:
        return json.dumps({'jobs': [{'name': f'apply-{leaf}', 'conclusion': conclusion}
                                    for leaf, conclusion in conclusions.items()]})

    def all_leaves(self, conclusion: str) -> str:
        return self.jobs(cloudflare=conclusion, github=conclusion, gcp=conclusion)

    def commit_leaf_change(self) -> str:
        for provider_name in ('cloudflare', 'github', 'gcp'):
            path = self.checkout / f'terraform/{provider_name}/main.tf'
            path.write_text(path.read_text() + '# changed\n' if path.exists() else '# changed\n')
        subprocess.run(['git', 'add', 'terraform'], cwd=self.checkout, check=True)
        subprocess.run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.com',
                        'commit', '-qm', 'leaf change'], cwd=self.checkout, check=True)
        return subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=self.checkout, check=True,
                              capture_output=True, text=True).stdout.strip()

    def assert_every_member(self, expected: int, **overrides: str) -> None:
        for member_name in MEMBERS:
            with self.subTest(member=member_name):
                completed = self.check_evidence(member_name, **overrides)
                self.assertEqual(completed.returncode, expected, completed.stderr)

    def test_apply_on_main_covers_a_revision_with_no_plan_run(self) -> None:
        self.assert_every_member(0, **self.no_plan_run(
            TEST_APPLY_RUNS=f'456 {self.head}', TEST_APPLY_JOBS_456=self.all_leaves('success')))

    def test_apply_covers_a_plan_run_that_predates_the_leaf_change(self) -> None:
        stale_run = self.environment['TEST_RUN_INFO']
        head = self.commit_leaf_change()
        self.assert_every_member(0, TEST_RUN_INFO=stale_run, TEST_APPLY_RUNS=f'456 {head}',
                                 TEST_APPLY_JOBS_456=self.all_leaves('success'))

    def test_skipped_or_missing_apply_job_is_not_evidence(self) -> None:
        for jobs in (self.all_leaves('skipped'), json.dumps({'jobs': []})):
            with self.subTest(jobs=jobs):
                self.assert_every_member(1, **self.no_plan_run(
                    TEST_APPLY_RUNS=f'456 {self.head}', TEST_APPLY_JOBS_456=jobs))

    def test_newer_failed_apply_is_not_hidden_by_an_older_success(self) -> None:
        self.assert_every_member(1, **self.no_plan_run(
            TEST_APPLY_RUNS=f'457 {self.head}\n456 {self.head}',
            TEST_APPLY_JOBS_457=self.all_leaves('failure'),
            TEST_APPLY_JOBS_456=self.all_leaves('success')))

    def test_cancelled_newer_apply_defers_to_an_older_success(self) -> None:
        self.assert_every_member(0, **self.no_plan_run(
            TEST_APPLY_RUNS=f'457 {self.head}\n456 {self.head}',
            TEST_APPLY_JOBS_457=self.all_leaves('cancelled'),
            TEST_APPLY_JOBS_456=self.all_leaves('success')))

    def test_leaf_success_counts_when_another_leaf_failed_in_the_run(self) -> None:
        for leaf in ('cloudflare', 'github', 'gcp'):
            others = {other: 'failure' for other in ('cloudflare', 'github', 'gcp') if other != leaf}
            member = {'cloudflare': 'plan-cloudflare-gha', 'github': 'plan-github-gha',
                      'gcp': 'new-provider-plan-gha'}[leaf]
            with self.subTest(leaf=leaf):
                completed = self.check_evidence(member, **self.no_plan_run(
                    TEST_APPLY_RUNS=f'456 {self.head}',
                    TEST_APPLY_JOBS_456=self.jobs(**{leaf: 'success'}, **others)))
                self.assertEqual(completed.returncode, 0, completed.stderr)

    def test_apply_older_than_the_leaf_change_is_not_evidence(self) -> None:
        older = self.head
        self.commit_leaf_change()
        self.assert_every_member(1, **self.no_plan_run(
            TEST_APPLY_RUNS=f'456 {older}', TEST_APPLY_JOBS_456=self.all_leaves('success')))

    def test_apply_at_an_unfetched_commit_is_not_evidence(self) -> None:
        self.assert_every_member(1, **self.no_plan_run(
            TEST_APPLY_RUNS='456 ' + 'f' * 40, TEST_APPLY_JOBS_456=self.all_leaves('success')))

    def test_unreadable_apply_runs_are_unknown(self) -> None:
        self.assert_every_member(2, **self.no_plan_run(TEST_APPLY_LIST_EXIT='4'))

    def test_unregistered_apply_workflow_is_red_not_unknown(self) -> None:
        self.assert_every_member(1, **self.no_plan_run(
            TEST_APPLY_LIST_EXIT='1',
            TEST_APPLY_LIST_STDERR='could not find any workflows named terraform-apply.yml'))

    def test_failed_plan_covering_the_revision_stays_red_despite_an_apply(self) -> None:
        for conclusion in ('failure', 'timed_out', 'startup_failure'):
            failed_run = json.loads(self.environment['TEST_RUN_INFO'])
            failed_run['conclusion'] = conclusion
            with self.subTest(conclusion=conclusion):
                self.assert_every_member(1, TEST_RUN_INFO=json.dumps(failed_run),
                                         TEST_APPLY_RUNS=f'456 {self.head}',
                                         TEST_APPLY_JOBS_456=self.all_leaves('success'))

    def test_undecided_covering_plan_run_defers_to_apply(self) -> None:
        for conclusion, job_names in (('', None), ('cancelled', None), ('success', '')):
            run = json.loads(self.environment['TEST_RUN_INFO'])
            run['conclusion'] = conclusion
            overrides = {'TEST_RUN_INFO': json.dumps(run), 'TEST_APPLY_RUNS': f'456 {self.head}',
                         'TEST_APPLY_JOBS_456': self.all_leaves('success')}
            if job_names is not None:
                overrides['TEST_JOB_NAMES'] = job_names
            with self.subTest(conclusion=conclusion, job_names=job_names):
                self.assert_every_member(0, **overrides)

    def test_plan_run_at_an_unfetched_commit_defers_to_apply(self) -> None:
        run = json.loads(self.environment['TEST_RUN_INFO'])
        run['headSha'] = 'e' * 40
        self.assert_every_member(0, TEST_RUN_INFO=json.dumps(run), TEST_APPLY_RUNS=f'456 {self.head}',
                                 TEST_APPLY_JOBS_456=self.all_leaves('success'))

    def test_apply_after_this_revision_on_another_line_is_not_evidence(self) -> None:
        # main moved past this branch with a newer leaf change; that apply planned other files.
        subprocess.run(['git', 'switch', '-qc', 'main-ahead'], cwd=self.checkout, check=True)
        ahead = self.commit_leaf_change()
        subprocess.run(['git', 'switch', '-q', '-'], cwd=self.checkout, check=True)
        self.assert_every_member(1, **self.no_plan_run(
            TEST_APPLY_RUNS=f'456 {ahead}', TEST_APPLY_JOBS_456=self.all_leaves('success')))
