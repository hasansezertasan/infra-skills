"""Accept a keyless GCS identity whose workflows carry literal WIF coordinates."""
from __future__ import annotations

import os
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

from tests.test_s3_compatible_state import BackendIdentityTests, check_script, run

REFERENCES = Path(__file__).resolve().parents[1] / '.ai-rulez/skills/infra/references'
SCRIPT = REFERENCES / 'checks/gcp-wif-literals.sh'
POOL = 'projects/123456/locations/global/workloadIdentityPools/gha/providers'


def auth(provider: str, account: str, indent: str = '      ') -> str:
    return textwrap.indent(textwrap.dedent(f'''\
        - name: Authenticate to Google Cloud
          uses: google-github-actions/auth@v2
          with:
            workload_identity_provider: {provider}
            service_account: {account}
        '''), indent)


def workflow(*jobs: tuple[str, str]) -> str:
    text = 'name: x\non:\n  pull_request:\njobs:\n  changes:\n    runs-on: ubuntu-latest\n    steps:\n      - uses: actions/checkout@v4\n'
    for name, steps in jobs:
        text += f'  {name}:\n    runs-on: ubuntu-latest\n    steps:\n      - uses: actions/checkout@v4\n{steps}'
        text += '      - run: terraform plan\n'
    return text


PLAN = f'{POOL}/plan'
APPLY = f'{POOL}/apply'


def plan_file(*extra: tuple[str, str]) -> str:
    return workflow(('plan-cloudflare', auth(PLAN, 'terraform-plan@p.iam.gserviceaccount.com')),
                    ('plan-gcp', auth(PLAN, 'terraform-plan@p.iam.gserviceaccount.com')), *extra)


def apply_file(*extra: tuple[str, str]) -> str:
    return workflow(('apply-cloudflare', auth(APPLY, 'terraform-apply-cloudflare@p.iam.gserviceaccount.com')),
                    ('apply-gcp', auth(APPLY, 'terraform-apply-gcp@p.iam.gserviceaccount.com')), *extra)


@unittest.skipUnless(os.name == 'posix', 'checks require a POSIX shell')
class GcpWifLiteralsTests(unittest.TestCase):
    def run_helper(self, plan: str | None, apply: str | None, *flags: str) -> subprocess.CompletedProcess[str]:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            paths = []
            for name, text in (('plan.yml', plan), ('apply.yml', apply)):
                if text is not None:
                    (root / name).write_text(text)
                paths.append(str(root / name))
            return subprocess.run(['sh', str(SCRIPT), *flags, *paths], capture_output=True, text=True)

    def test_paketmutfak_shaped_literal_workflows_pass(self) -> None:
        result = self.run_helper(plan_file(), apply_file())
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_indentation_quotes_and_trailing_comments_do_not_matter(self) -> None:
        odd = ('  plan-gcp:\n    steps:\n    - uses: "google-github-actions/auth@v2"\n      with:\n'
               f'          service_account: "terraform-plan@p.iam.gserviceaccount.com" # plan\n'
               f'          workload_identity_provider: \'{PLAN}\'\n')
        plan = 'jobs:\n' + odd
        apply = 'jobs:\n  apply-gcp:\n    steps:\n      - id: a\n        with:\n' \
                f'          workload_identity_provider: {APPLY}\n          service_account: a@p.iam.gserviceaccount.com\n' \
                '        uses: google-github-actions/auth@v3\n'
        self.assertEqual(self.run_helper(plan, apply).returncode, 0)

    def test_secret_backed_steps_are_not_keyless(self) -> None:
        secret = auth('${{ secrets.GCP_WORKLOAD_IDENTITY_PROVIDER }}', '${{ secrets.GCP_SERVICE_ACCOUNT }}')
        self.assertEqual(self.run_helper(workflow(('plan-gcp', secret)), apply_file()).returncode, 1)
        self.assertEqual(self.run_helper(plan_file(), workflow(('apply-gcp', secret))).returncode, 1)

    def test_mixed_literals_and_secrets_are_flagged_as_mixed(self) -> None:
        secret = auth('${{ secrets.GCP_WORKLOAD_IDENTITY_PROVIDER }}', '${{ secrets.GCP_SERVICE_ACCOUNT }}')
        mixed = plan_file(('plan-extra', secret))
        self.assertEqual(self.run_helper(mixed, apply_file()).returncode, 1)
        self.assertEqual(self.run_helper(mixed, apply_file(), '--mixed').returncode, 0)
        self.assertEqual(self.run_helper(plan_file(), apply_file(), '--mixed').returncode, 1)
        all_secret = workflow(('plan-gcp', secret))
        self.assertEqual(self.run_helper(all_secret, workflow(('apply-gcp', secret)), '--mixed').returncode, 1)

    def test_a_hybrid_step_counts_as_mixed(self) -> None:
        hybrid_plan = workflow(('plan-gcp', auth(PLAN, '${{ secrets.GCP_SERVICE_ACCOUNT }}')))
        hybrid_apply = workflow(('apply-gcp', auth('${{ secrets.GCP_WORKLOAD_IDENTITY_PROVIDER }}',
                                                   'a@p.iam.gserviceaccount.com')))
        self.assertEqual(self.run_helper(hybrid_plan, hybrid_apply).returncode, 1)
        self.assertEqual(self.run_helper(hybrid_plan, hybrid_apply, '--mixed').returncode, 0)
        self.assertEqual(self.run_helper(hybrid_plan, hybrid_apply, '--has-literals').returncode, 0)
        # One hybrid step on its own is mixed too, and so is a hybrid among valid literals.
        self.assertEqual(self.run_helper(hybrid_plan, apply_file(), '--mixed').returncode, 0)

    def test_has_literals_tells_a_literal_setup_from_a_secret_one(self) -> None:
        secret = auth('${{ secrets.GCP_WORKLOAD_IDENTITY_PROVIDER }}', '${{ secrets.GCP_SERVICE_ACCOUNT }}')
        self.assertEqual(self.run_helper(plan_file(), apply_file(), '--has-literals').returncode, 0)
        self.assertEqual(self.run_helper(workflow(('plan-gcp', secret)), workflow(('apply-gcp', secret)),
                                         '--has-literals').returncode, 1)
        self.assertEqual(self.run_helper(None, None, '--has-literals').returncode, 2)

    def test_flow_style_with_maps_cannot_be_verified_in_every_mode(self) -> None:
        flow = workflow(('plan-gcp', '      - uses: google-github-actions/auth@v2\n'
                                     f'        with: {{workload_identity_provider: {PLAN}, '
                                     'service_account: a@p.iam.gserviceaccount.com}\n'))
        for flags in ((), ('--has-literals',), ('--mixed',)):
            with self.subTest(flags=flags):
                result = self.run_helper(flow, apply_file(), *flags)
                self.assertEqual(result.returncode, 2, result.stderr)
        # A flow-style `with` on another action is not an auth step and stays ignored.
        other = workflow(('plan-gcp', '      - uses: actions/setup-node@v4\n        with: {node-version: 20}\n'
                          + auth(PLAN, 'a@p.iam.gserviceaccount.com')))
        self.assertEqual(self.run_helper(other, apply_file(), '--has-literals').returncode, 0)

    def test_whole_flow_style_auth_steps_cannot_be_verified(self) -> None:
        step = (f'      - {{uses: google-github-actions/auth@v2, with: {{workload_identity_provider: {APPLY}, '
                'service_account: terraform-apply-gcp@p.iam.gserviceaccount.com}}\n')
        for flags in ((), ('--has-literals',), ('--mixed',)):
            with self.subTest(flags=flags):
                result = self.run_helper(plan_file(('plan-hidden', step)), apply_file(), *flags)
                self.assertEqual(result.returncode, 2, result.stderr)
        other = plan_file(('plan-node', '      - {uses: actions/setup-node@v4, with: {node-version: 20}}\n'))
        self.assertEqual(self.run_helper(other, apply_file()).returncode, 0)

    def test_crlf_workflows_parse_like_lf(self) -> None:
        crlf = self.run_helper(plan_file().replace('\n', '\r\n'), apply_file().replace('\n', '\r\n'))
        self.assertEqual(crlf.returncode, 0, crlf.stderr)

    def test_plan_may_not_use_an_apply_provider_or_service_account(self) -> None:
        shared_provider = workflow(('plan-gcp', auth(APPLY, 'terraform-plan@p.iam.gserviceaccount.com')))
        self.assertEqual(self.run_helper(shared_provider, apply_file()).returncode, 1)
        shared_account = workflow(('plan-gcp', auth(PLAN, 'terraform-apply-gcp@p.iam.gserviceaccount.com')))
        self.assertEqual(self.run_helper(shared_account, apply_file()).returncode, 1)
        # One offending plan job among valid ones is enough.
        self.assertEqual(self.run_helper(plan_file(('plan-bad', auth(APPLY, 'z@p.iam.gserviceaccount.com'))),
                                         apply_file()).returncode, 1)

    def test_missing_or_malformed_coordinates_fail(self) -> None:
        no_account = ('      - uses: google-github-actions/auth@v2\n        with:\n'
                      f'          workload_identity_provider: {PLAN}\n')
        no_provider = ('      - uses: google-github-actions/auth@v2\n        with:\n'
                       '          service_account: terraform-plan@p.iam.gserviceaccount.com\n')
        for bad in (no_account, no_provider, auth('not-a-provider', 'a@p.iam.gserviceaccount.com'),
                    auth(PLAN, 'not-an-email'), auth('', 'a@p.iam.gserviceaccount.com')):
            with self.subTest(bad=bad):
                self.assertEqual(self.run_helper(workflow(('plan-gcp', bad)), apply_file()).returncode, 1)
        # No auth step at all is not keyless.
        self.assertEqual(self.run_helper(workflow(('plan-gcp', '')), apply_file()).returncode, 1)
        self.assertEqual(self.run_helper(plan_file(), workflow(('apply-gcp', ''))).returncode, 1)

    def test_other_actions_and_commented_steps_are_ignored(self) -> None:
        other = '      - uses: some/other-action@v1\n        with:\n          service_account: ${{ secrets.X }}\n'
        commented = '      # - uses: google-github-actions/auth@v2\n'
        self.assertEqual(self.run_helper(plan_file(('plan-other', other + commented)), apply_file()).returncode, 0)

    def test_unreadable_workflows_cannot_be_verified(self) -> None:
        self.assertEqual(self.run_helper(None, apply_file()).returncode, 2)
        self.assertEqual(self.run_helper(plan_file(), None).returncode, 2)
        self.assertEqual(self.run_helper(plan_file(), apply_file(), '--mixed').returncode, 1)
        self.assertEqual(self.run_helper(None, None, '--mixed').returncode, 2)


@unittest.skipUnless(os.name == 'posix', 'checks require a POSIX shell')
class KeylessBackendIdentityTests(unittest.TestCase):
    """backend-identity for gcs: literal keyless workflows replace the GCP_* secrets."""

    def status(self, plan: str | None, apply: str | None, repo: str = '', env: str = '') -> int:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subprocess.run(['git', 'init', '-q'], cwd=root, check=True)
            workflows = root / '.github/workflows'
            workflows.mkdir(parents=True)
            for name, text in (('terraform-plan.yml', plan), ('terraform-apply.yml', apply)):
                if text is not None:
                    (workflows / name).write_text(text)
            env_vars = {**BackendIdentityTests.ENV, 'STATE_BACKEND': 'gcs', 'STATE_ENDPOINT': '',
                        'REPO_SECRETS': repo, 'ENV_SECRETS': env}
            return run(check_script('backend-identity'), env_vars, BackendIdentityTests.STUB, cwd=root).returncode

    SECRETS = 'GCP_WORKLOAD_IDENTITY_PROVIDER GCP_SERVICE_ACCOUNT'

    def test_literal_keyless_workflows_need_no_gcp_secrets(self) -> None:
        self.assertEqual(self.status(plan_file(), apply_file()), 0)

    def test_hybrid_steps_fail_instead_of_falling_back_to_the_secrets(self) -> None:
        plan = workflow(('plan-gcp', auth(PLAN, '${{ secrets.GCP_SERVICE_ACCOUNT }}')))
        apply = workflow(('apply-gcp', auth('${{ secrets.GCP_WORKLOAD_IDENTITY_PROVIDER }}',
                                            'a@p.iam.gserviceaccount.com')))
        self.assertEqual(self.status(plan, apply, self.SECRETS, self.SECRETS), 1)

    def test_an_invalid_literal_setup_never_falls_back_to_the_secrets(self) -> None:
        shared = workflow(('plan-gcp', auth(APPLY, 'terraform-apply-gcp@p.iam.gserviceaccount.com')))
        no_account = workflow(('plan-gcp', '      - uses: google-github-actions/auth@v2\n        with:\n'
                                           f'          workload_identity_provider: {PLAN}\n'))
        malformed = workflow(('plan-gcp', auth('not-a-provider', 'a@p.iam.gserviceaccount.com')))
        for bad in (shared, no_account, malformed):
            with self.subTest(plan=bad):
                self.assertEqual(self.status(bad, apply_file(), self.SECRETS, self.SECRETS), 1)

    def test_flow_style_auth_inputs_never_fall_back_to_the_secrets(self) -> None:
        flow = workflow(('plan-gcp', '      - uses: google-github-actions/auth@v2\n'
                                     f'        with: {{workload_identity_provider: {PLAN}, '
                                     'service_account: a@p.iam.gserviceaccount.com}\n'))
        self.assertEqual(self.status(flow, apply_file(), self.SECRETS, self.SECRETS), 2)

    def test_without_literals_the_secrets_are_still_required(self) -> None:
        secret = auth('${{ secrets.GCP_WORKLOAD_IDENTITY_PROVIDER }}', '${{ secrets.GCP_SERVICE_ACCOUNT }}')
        secret_plan = workflow(('plan-gcp', secret))
        secret_apply = workflow(('apply-gcp', secret))
        self.assertEqual(self.status(secret_plan, secret_apply), 1)
        self.assertEqual(self.status(secret_plan, secret_apply, self.SECRETS, self.SECRETS), 0)
        self.assertEqual(self.status(secret_plan, secret_apply, self.SECRETS, ''), 1)
        # No workflows yet (the identity is configured first): today's behaviour.
        self.assertEqual(self.status(None, None), 1)
        self.assertEqual(self.status(None, None, self.SECRETS, self.SECRETS), 0)

    def test_mixed_workflows_fail_even_when_the_secrets_exist(self) -> None:
        secret = auth('${{ secrets.GCP_WORKLOAD_IDENTITY_PROVIDER }}', '${{ secrets.GCP_SERVICE_ACCOUNT }}')
        mixed = plan_file(('plan-extra', secret))
        self.assertEqual(self.status(mixed, apply_file(), self.SECRETS, self.SECRETS), 1)

    def test_plan_authenticating_as_apply_is_never_keyless(self) -> None:
        bad = workflow(('plan-gcp', auth(APPLY, 'terraform-plan@p.iam.gserviceaccount.com')))
        self.assertEqual(self.status(bad, apply_file()), 1)

    def test_other_backends_ignore_the_workflow_literals(self) -> None:
        env_vars = {**BackendIdentityTests.ENV, 'STATE_BACKEND': 's3', 'STATE_ENDPOINT': '',
                    'REPO_SECRETS': '', 'ENV_SECRETS': ''}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subprocess.run(['git', 'init', '-q'], cwd=root, check=True)
            (root / '.github/workflows').mkdir(parents=True)
            (root / '.github/workflows/terraform-plan.yml').write_text(plan_file())
            (root / '.github/workflows/terraform-apply.yml').write_text(apply_file())
            result = run(check_script('backend-identity'), env_vars, BackendIdentityTests.STUB, cwd=root)
        self.assertEqual(result.returncode, 1)


if __name__ == '__main__':
    unittest.main()
