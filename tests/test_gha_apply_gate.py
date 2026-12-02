"""Run the production apply-gate check against a routed `gh api` stub."""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.readme_fixture import render

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / '.ai-rulez/skills/infra/references/checks/gha-apply-gate.sh'

# Routes `gh api <path> [-q filter]` to env-provided JSON; FAIL_<KEY>=1 forces an error.
STUB = r'''#!/bin/sh
case "$2" in
  */deployment-branch-policies) key=POLICIES ;;
  */environments/production) key=ENV ;;
  orgs/*) key=ORG ;;
  repos/*) key=REPO_BODY ;;
  *) exit 1 ;;
esac
eval "fail=\${FAIL_$key:-0}; body=\${$key:-}"
if [ "$fail" != 0 ]; then
  if [ "$fail" = 404 ]; then
    printf 'gh: Not Found (HTTP 404)\n' >&2
  else
    printf 'gh: network error (HTTP 500)\n' >&2
  fi
  exit 1
fi
if [ "${3:-}" = -q ]; then printf '%s\n' "$body" | jq -r "$4"; else printf '%s\n' "$body"; fi
'''

REVIEWERS = [{'type': 'required_reviewers', 'reviewers': [{'id': 1}]}]
MAIN_ONLY = {'protected_branches': False, 'custom_branch_policies': True}


def env_body(rules: list, policy: dict | None = MAIN_ONLY) -> str:
    return json.dumps({'protection_rules': rules, 'deployment_branch_policy': policy})


@unittest.skipUnless(os.name == 'posix', 'shell check requires POSIX')
class ApplyGateTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        bin_dir = self.root / 'bin'
        bin_dir.mkdir()
        (bin_dir / 'gh').write_text(STUB)
        (bin_dir / 'gh').chmod(0o755)
        self.env = {
            **os.environ,
            'PATH': str(bin_dir) + os.pathsep + os.environ['PATH'],
            'REPO': 'acme/infra',
            'ENV': env_body([]),
            'POLICIES': json.dumps({'branch_policies': [{'name': 'main', 'type': 'branch'}]}),
            'REPO_BODY': json.dumps({'visibility': 'private'}),
            'ORG': json.dumps({'plan': {'name': 'team'}}),
        }

    def decide(self, row: str) -> None:
        (self.root / 'README.md').write_text(render(decisions=(
            '| Decision | Choice | Status | Rationale |\n|---|---|---|---|\n' + row + '\n')))

    def check(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(['sh', str(SCRIPT)], cwd=self.root, env=self.env,
                              capture_output=True, text=True)

    def test_reviewers_with_main_only_policy_pass(self) -> None:
        self.env['ENV'] = env_body(REVIEWERS)
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_missing_production_environment_fails(self) -> None:
        self.env['FAIL_ENV'] = '404'
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn('does not exist', result.stderr)

    def test_reviewers_without_branch_policy_fail(self) -> None:
        for policy in [None, {'protected_branches': True, 'custom_branch_policies': False}]:
            with self.subTest(policy=policy):
                self.env['ENV'] = env_body(REVIEWERS, policy)
                self.assertEqual(self.check().returncode, 1)

    def test_policy_must_be_exactly_main(self) -> None:
        self.env['ENV'] = env_body(REVIEWERS)
        for policies in [[], [{'name': 'main'}, {'name': 'dev'}], [{'name': '*'}],
                         [{'name': 'main', 'type': 'tag'}]]:
            with self.subTest(policies=policies):
                self.env['POLICIES'] = json.dumps({'branch_policies': policies})
                self.assertEqual(self.check().returncode, 1)

    def test_empty_reviewer_list_is_not_reviewers(self) -> None:
        self.env['ENV'] = env_body([{'type': 'required_reviewers', 'reviewers': []}])
        self.env['REPO_BODY'] = json.dumps({'visibility': 'public'})
        self.assertEqual(self.check().returncode, 1)

    def test_private_team_repo_needs_a_recorded_gate(self) -> None:
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn('Apply gate', result.stderr)

    def test_private_team_repo_with_locked_gate_passes(self) -> None:
        for choice in ['merge-approval', '`dispatch`']:
            with self.subTest(choice=choice):
                self.decide(f'| Apply gate | {choice} | locked | Team plan has no reviewers |')
                result = self.check()
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_proposed_or_unknown_gate_does_not_count(self) -> None:
        for row in ['| Apply gate | merge-approval | proposed | x |',
                    '| Apply gate | merge-approval | superseded | x |',
                    '| Apply gate | none | locked | x |',
                    '| Other decision | merge-approval | locked | x |']:
            with self.subTest(row=row):
                self.decide(row)
                self.assertEqual(self.check().returncode, 1)

    def test_missing_decisions_section_or_readme_is_not_a_gate(self) -> None:
        (self.root / 'README.md').write_text(render(config='state_backend: hcp'))
        with self.subTest(case='no decisions section'):
            self.assertEqual(self.check().returncode, 1)
        (self.root / 'README.md').unlink()
        with self.subTest(case='no README'):
            self.assertEqual(self.check().returncode, 1)

    def test_crlf_line_endings_do_not_hide_a_locked_gate(self) -> None:
        text = render(decisions='| Apply gate | merge-approval | locked | x |\n')
        (self.root / 'README.md').write_bytes(text.replace('\n', '\r\n').encode())
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_a_row_outside_a_closed_decisions_section_does_not_count(self) -> None:
        """An unclosed, duplicated or stray-ended section is not a bounded table."""
        row = '| Apply gate | merge-approval | locked | x |\n'
        start, end = '<!-- infra:decisions start -->\n', '<!-- infra:decisions end -->\n'
        for name, body in {
            'unclosed': f'{start}\n{row}',
            'duplicated': f'{start}\n{end}{start}\n{row}{end}',
            'end before start': f'{end}{start}\n{row}',
            'row after the end': f'{start}\n{end}{row}',
        }.items():
            with self.subTest(section=name):
                (self.root / 'README.md').write_text('## Decisions\n\n' + body)
                self.assertEqual(self.check().returncode, 1)

    def test_user_owned_private_repo_can_use_a_gate(self) -> None:
        self.env['FAIL_ORG'] = '404'
        self.decide('| Apply gate | dispatch | locked | x |')
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_org_plan_read_failure_is_unknown(self) -> None:
        self.env['FAIL_ORG'] = '1'
        self.decide('| Apply gate | dispatch | locked | x |')
        result = self.check()
        self.assertEqual(result.returncode, 2)
        self.assertIn('organization plan could not be read', result.stderr)

    def test_gate_cannot_replace_available_reviewers(self) -> None:
        self.decide('| Apply gate | merge-approval | locked | x |')
        for repo, org in [({'visibility': 'public'}, {'plan': {'name': 'team'}}),
                          ({'visibility': 'private'}, {'plan': {'name': 'enterprise'}}),
                          ({'visibility': 'private'}, {'plan': {'name': 'Enterprise'}})]:
            with self.subTest(repo=repo, org=org):
                self.env['REPO_BODY'], self.env['ORG'] = json.dumps(repo), json.dumps(org)
                self.assertEqual(self.check().returncode, 1)

    def test_unreadable_api_is_unknown(self) -> None:
        for key in ['FAIL_ENV', 'FAIL_POLICIES', 'FAIL_REPO_BODY']:
            with self.subTest(key=key):
                env = dict(self.env)
                self.env[key] = '1'
                self.assertEqual(self.check().returncode, 2)
                self.env = env


REFERENCES = ROOT / '.ai-rulez/skills/infra/references'

# Routes `gh api` per environment name: ENV_<NAME> / POLICIES_<NAME>, NAME upper-cased with `_`.
PER_ENV_STUB = r'''#!/bin/sh
case "$2" in
  */environments/*/deployment-branch-policies)
    name=${2#*/environments/}; name=${name%/deployment-branch-policies}; prefix=POLICIES ;;
  */environments/*) name=${2##*/environments/}; prefix=ENV ;;
  orgs/*) printf '%s\n' "$ORG" | jq -r "$4"; exit 0 ;;
  repos/*) printf '%s\n' "$REPO_BODY" | jq -r "$4"; exit 0 ;;
  *) exit 1 ;;
esac
key=$(printf '%s' "$name" | tr 'a-z-' 'A-Z_')
eval "body=\${${prefix}_$key:-}"
if [ -z "$body" ]; then printf 'gh: Not Found (HTTP 404)\n' >&2; exit 1; fi
printf '%s\n' "$body"
'''


@unittest.skipUnless(os.name == 'posix', 'shell check requires POSIX')
class PerLeafEnvironmentTests(unittest.TestCase):
    MAP = {'cloudflare': 'terraform-cloudflare', 'github': 'terraform-github'}

    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        bin_dir = self.root / 'bin'
        bin_dir.mkdir()
        (bin_dir / 'gh').write_text(PER_ENV_STUB)
        (bin_dir / 'gh').chmod(0o755)
        main = json.dumps({'branch_policies': [{'name': 'main', 'type': 'branch'}]})
        self.env = {
            **os.environ,
            'PATH': str(bin_dir) + os.pathsep + os.environ['PATH'],
            'REPO': 'acme/infra',
            'INFRA_REFERENCES': str(REFERENCES),
            'BACKEND': 'object-storage',
            'ADDITIONAL_PROVIDER_NAMES': '[]',
            'APPLY_ENVIRONMENTS': json.dumps(self.MAP),
            'REPO_BODY': json.dumps({'visibility': 'private'}),
            'ORG': json.dumps({'plan': {'name': 'team'}}),
            'ENV_TERRAFORM_CLOUDFLARE': env_body(REVIEWERS),
            'ENV_TERRAFORM_GITHUB': env_body(REVIEWERS),
            'POLICIES_TERRAFORM_CLOUDFLARE': main,
            'POLICIES_TERRAFORM_GITHUB': main,
        }

    def check(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(['sh', str(SCRIPT), *args], cwd=self.root, env=self.env,
                              capture_output=True, text=True)

    def test_every_leaf_environment_gated_passes(self) -> None:
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('terraform-cloudflare', result.stdout)
        self.assertIn('terraform-github', result.stdout)

    def test_a_missing_leaf_environment_fails_and_is_named(self) -> None:
        del self.env['ENV_TERRAFORM_GITHUB']
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn('terraform-github environment does not exist', result.stderr)

    def test_an_unmapped_leaf_needs_production(self) -> None:
        self.env['APPLY_ENVIRONMENTS'] = json.dumps({'cloudflare': 'terraform-cloudflare'})
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn('production environment does not exist', result.stderr)

    def test_a_leaf_argument_checks_only_that_leafs_environment(self) -> None:
        del self.env['ENV_TERRAFORM_GITHUB']
        self.assertEqual(self.check('cloudflare').returncode, 0)
        result = self.check('github')
        self.assertEqual(result.returncode, 1)
        self.assertIn('terraform-github', result.stderr)

    def test_unreadable_routing_cannot_be_verified(self) -> None:
        self.env['BACKEND'] = 'bogus'
        self.assertEqual(self.check().returncode, 2)
        self.env['BACKEND'] = 'object-storage'
        del self.env['INFRA_REFERENCES']
        self.assertEqual(self.check().returncode, 2)


@unittest.skipUnless(os.name == 'posix', 'shell check requires POSIX')
class ApplyEnvironmentHelperTests(unittest.TestCase):
    HELPER = REFERENCES / 'checks/apply-environment.sh'

    def run_helper(self, leaf: str, apply_environments: str | None
                   ) -> subprocess.CompletedProcess[str]:
        env = {k: v for k, v in os.environ.items() if k != 'APPLY_ENVIRONMENTS'}
        if apply_environments is not None:
            env['APPLY_ENVIRONMENTS'] = apply_environments
        return subprocess.run(['sh', str(self.HELPER), leaf], env=env,
                              capture_output=True, text=True)

    def test_unlisted_leaf_and_absent_map_use_production(self) -> None:
        for mapping in (None, '{}', '{"github":"terraform-github"}'):
            with self.subTest(mapping=mapping):
                result = self.run_helper('cloudflare', mapping)
                self.assertEqual((result.returncode, result.stdout), (0, 'production\n'))

    def test_mapped_leaf_prints_its_environment(self) -> None:
        result = self.run_helper('github', '{"github":"terraform-github"}')
        self.assertEqual((result.returncode, result.stdout), (0, 'terraform-github\n'))

    def test_invalid_maps_cannot_be_verified(self) -> None:
        for mapping in ('not json', '[]', '{"github":1}', '{"github":"bad name"}',
                        '{"github":""}', '{"Bad_Leaf":"x"}', '{"github":"a/b"}'):
            with self.subTest(mapping=mapping):
                result = self.run_helper('github', mapping)
                self.assertEqual(result.returncode, 2)
                self.assertIn('CANNOT VERIFY', result.stderr)

    def test_invalid_leaf_cannot_be_verified(self) -> None:
        for leaf in ('', 'Bad', 'a b', 'a/b'):
            with self.subTest(leaf=leaf):
                self.assertEqual(self.run_helper(leaf, '{}').returncode, 2)

    def test_all_lists_each_object_storage_environment_once(self) -> None:
        env = {k: v for k, v in os.environ.items() if k != 'APPLY_ENVIRONMENTS'}
        env.update(INFRA_REFERENCES=str(REFERENCES), BACKEND='object-storage',
                   ADDITIONAL_PROVIDER_NAMES='["gcp"]',
                   APPLY_ENVIRONMENTS='{"cloudflare":"shared","github":"shared","gcp":"terraform-gcp"}')
        result = subprocess.run(['sh', str(self.HELPER), '--all'], env=env,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.split(), ['shared', 'terraform-gcp'])
        env.pop('INFRA_REFERENCES')
        result = subprocess.run(['sh', str(self.HELPER), '--all'], env=env,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)

    def all_env(self, mapping: str) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if k != 'APPLY_ENVIRONMENTS'}
        env.update(INFRA_REFERENCES=str(REFERENCES), BACKEND='object-storage',
                   ADDITIONAL_PROVIDER_NAMES='["gcp"]', APPLY_ENVIRONMENTS=mapping)
        return env

    def test_all_without_a_map_lists_production(self) -> None:
        env = self.all_env('{}')
        env.pop('APPLY_ENVIRONMENTS')
        result = subprocess.run(['sh', str(self.HELPER), '--all'], env=env,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.split(), ['production'])

    def test_all_fails_instead_of_listing_nothing(self) -> None:
        for mapping in ('[]', '{"githb":"terraform-github"}', '{"github":"bad name"}'):
            with self.subTest(mapping=mapping):
                result = subprocess.run(['sh', str(self.HELPER), '--all'], env=self.all_env(mapping),
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 2, result.stdout)
                self.assertEqual(result.stdout, '')

    def test_names_yaml_would_retype_are_rejected(self) -> None:
        for name in ('001', '3.10', 'true', 'No', 'null', '0x10', '0o10', '1e3', '.inf', '-x'):
            with self.subTest(name=name):
                self.assertEqual(self.run_helper('github', json.dumps({'github': name})).returncode, 2)


if __name__ == '__main__':
    unittest.main()
