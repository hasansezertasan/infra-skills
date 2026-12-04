"""Resolve configurable Actions credential names with checks/secret-name.sh."""
from __future__ import annotations

import json
import os
import subprocess
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / '.ai-rulez/skills/infra/references/checks/secret-name.sh'
DEFAULTS = {
    'cloudflare_read_token': 'CLOUDFLARE_API_TOKEN_READ',
    'cloudflare_write_token': 'CLOUDFLARE_API_TOKEN',
    'github_read_app_id': 'GH_APP_READ_ID',
    'github_read_installation_id': 'GH_APP_READ_INSTALLATION_ID',
    'github_read_pem': 'GH_APP_READ_PEM',
    'github_write_app_id': 'GH_APP_ID',
    'github_write_installation_id': 'GH_APP_INSTALLATION_ID',
    'github_write_pem': 'GH_APP_PEM',
}


@unittest.skipUnless(os.name == 'posix', 'checks require a POSIX shell')
class SecretNameTests(unittest.TestCase):
    def resolve(self, key: str, names: str | None) -> subprocess.CompletedProcess[str]:
        env = {k: v for k, v in os.environ.items() if k != 'SECRET_NAMES'}
        if names is not None:
            env['SECRET_NAMES'] = names
        return subprocess.run(['sh', str(SCRIPT), key], capture_output=True, text=True, env=env)

    def test_defaults_apply_when_unset_empty_or_absent(self) -> None:
        for names in (None, '', '{}'):
            for key, default in DEFAULTS.items():
                with self.subTest(names=names, key=key):
                    result = self.resolve(key, names)
                    self.assertEqual((result.returncode, result.stdout), (0, default + '\n'), result.stderr)

    def test_mapping_overrides_only_the_named_keys(self) -> None:
        names = json.dumps({'cloudflare_read_token': 'CLOUDFLARE_PLAN_API_TOKEN',
                            'github_read_pem': 'GH_PLAN_APP_PEM'})
        self.assertEqual(self.resolve('cloudflare_read_token', names).stdout, 'CLOUDFLARE_PLAN_API_TOKEN\n')
        self.assertEqual(self.resolve('github_read_pem', names).stdout, 'GH_PLAN_APP_PEM\n')
        self.assertEqual(self.resolve('github_write_pem', names).stdout, 'GH_APP_PEM\n')
        listed = self.resolve('--all', names)
        self.assertEqual(listed.returncode, 0)
        self.assertEqual(len(listed.stdout.split()), 8)
        self.assertIn('CLOUDFLARE_PLAN_API_TOKEN', listed.stdout.split())
        self.assertNotIn('CLOUDFLARE_API_TOKEN_READ', listed.stdout.split())

    def test_invalid_configuration_cannot_be_verified(self) -> None:
        for names in ('[]', '"x"', 'not json', '{"bogus":"X"}', '{"github_write_pem":""}',
                      '{"github_write_pem":"has space"}', '{"github_write_pem":"1STARTS_WITH_DIGIT"}',
                      '{"github_write_pem":"semi;colon"}', '{"github_write_pem":7}',
                      '{"github_write_pem":"gh_app_id"}',  # collides with the default write App ID
                      '{"cloudflare_read_token":"X","cloudflare_write_token":"x"}',
                      # GitHub rejects secret and variable names with this prefix.
                      '{"github_write_app_id":"GITHUB_APPLY_APP_ID"}',
                      '{"github_write_pem":"github_pem"}',
                      # State backend credential names are taken.
                      '{"cloudflare_read_token":"AWS_ROLE_ARN"}',
                      '{"github_read_pem":"gcp_service_account"}',
                      '{"cloudflare_write_token":"STATE_SECRET_ACCESS_KEY"}'):
            with self.subTest(names=names):
                result = self.resolve('github_write_pem', names)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertEqual(result.stdout, '')

    def test_workflow_template_variable_names_are_reserved(self) -> None:
        # The templates already read these Actions variables for other values.
        for taken in ('TF_GITHUB_OWNER', 'tf_github_owner', 'TF_ALLOW_EMPTY_STATE_CLOUDFLARE',
                      'TF_ALLOW_EMPTY_STATE_GITHUB'):
            with self.subTest(name=taken):
                result = self.resolve('github_write_app_id', json.dumps({'github_write_app_id': taken}))
                self.assertEqual((result.returncode, result.stdout), (2, ''), result.stderr)
                self.assertIn('template', result.stderr)

    def test_names_resolve_uppercase_because_github_stores_them_that_way(self) -> None:
        names = json.dumps({'cloudflare_read_token': 'cf_plan', 'github_read_pem': 'Gh_Plan_Pem'})
        self.assertEqual(self.resolve('cloudflare_read_token', names).stdout, 'CF_PLAN\n')
        self.assertEqual(self.resolve('github_read_pem', names).stdout, 'GH_PLAN_PEM\n')
        self.assertIn('CF_PLAN', self.resolve('--all', names).stdout.split())

    def test_a_trailing_newline_does_not_pass_the_name_pattern(self) -> None:
        for value in ('GOOD_NAME\n', 'GITHUB_\nX', 'github_x\n'):
            with self.subTest(value=value):
                result = self.resolve('github_write_pem', json.dumps({'github_write_pem': value}))
                self.assertEqual((result.returncode, result.stdout), (2, ''), result.stderr)

    def test_unknown_key_argument_cannot_be_verified(self) -> None:
        for key in ('nope', '', 'CLOUDFLARE_API_TOKEN'):
            result = self.resolve(key, None)
            self.assertEqual(result.returncode, 2, key)
            self.assertEqual(result.stdout, '')


if __name__ == '__main__':
    unittest.main()
