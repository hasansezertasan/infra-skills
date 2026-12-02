"""An apply write secret must not outlive a leaf's move to another environment."""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / '.ai-rulez/skills/infra/references/checks/stale-apply-secrets.sh'

# SECRETS_<ENV> holds that environment's secret names, with - mapped to _.
GH_STUB = r'''#!/bin/sh
case "$*" in
  *'repos/acme/infra/environments'*)
    [ "${ENVS_FAIL:-}" = 1 ] && exit 1
    printf '%s\n' "$ENVIRONMENTS" ;;
  *'secret list'*)
    env=$(prev=; for a; do [ "$prev" = --env ] && printf '%s' "$a"; prev=$a; done)
    [ "${SECRETS_FAIL:-}" = "$env" ] && exit 1
    key=SECRETS_$(printf '%s' "$env" | tr -- '- ' '__')
    eval "printf '%s\n' \${$key:-}" ;;
  *) echo "unexpected gh call: $*" >&2; exit 3 ;;
esac
'''


@unittest.skipUnless(os.name == 'posix' and shutil.which('sh'), 'POSIX shell required')
class StaleApplySecretsTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        bin_dir = Path(temp.name)
        (bin_dir / 'gh').write_text(GH_STUB)
        (bin_dir / 'gh').chmod(0o755)
        self.env = {**os.environ, 'PATH': f'{bin_dir}{os.pathsep}{os.environ["PATH"]}',
                    'REPO': 'acme/infra',
                    'ENVIRONMENTS': 'production\nterraform-github\nold-github',
                    'SECRETS_production': 'OTHER', 'SECRETS_terraform_github': 'GH_APP_PEM',
                    'SECRETS_old_github': ''}

    def run_check(self, *arguments: str, **extra: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(['sh', str(SCRIPT), *arguments], env={**self.env, **extra},
                              capture_output=True, text=True)

    def test_a_secret_only_in_the_current_environment_passes(self) -> None:
        result = self.run_check('terraform-github', 'GH_APP_PEM')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_a_copy_left_in_production_fails(self) -> None:
        result = self.run_check('terraform-github', 'GH_APP_ID', 'GH_APP_PEM',
                                SECRETS_production='GH_APP_PEM')
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn('GH_APP_PEM still exists in production', result.stderr)
        self.assertNotIn('GH_APP_ID', result.stderr)

    def test_a_copy_left_in_a_former_custom_environment_fails(self) -> None:
        for current, stale_env, key in (('terraform-github', 'old-github', 'SECRETS_old_github'),
                                        ('production', 'terraform-github', 'SECRETS_production')):
            with self.subTest(current=current):
                extra = {key: 'GH_APP_PEM'} if current == 'terraform-github' else {'SECRETS_production': 'GH_APP_PEM'}
                result = self.run_check(current, 'GH_APP_PEM', **extra)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(f'GH_APP_PEM still exists in {stale_env}', result.stderr)

    def test_several_current_environments_are_all_allowed(self) -> None:
        result = self.run_check('production terraform-github', 'GH_APP_PEM',
                                SECRETS_production='GH_APP_PEM')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_unreadable_api_cannot_verify(self) -> None:
        self.assertEqual(self.run_check('terraform-github', 'GH_APP_PEM', ENVS_FAIL='1').returncode, 2)
        self.assertEqual(self.run_check('terraform-github', 'GH_APP_PEM', SECRETS_FAIL='old-github').returncode, 2)


    def test_names_keep_spaces_and_ignore_case(self) -> None:
        result = self.run_check('production', 'GH_APP_PEM', ENVIRONMENTS='Production',
                                SECRETS_Production='GH_APP_PEM')
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.run_check('terraform-github', 'GH_APP_PEM',
                                ENVIRONMENTS='terraform-github\nRelease Candidate',
                                SECRETS_Release_Candidate='GH_APP_PEM')
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn('still exists in Release Candidate', result.stderr)


    def test_a_name_equal_to_the_joined_current_list_is_still_inspected(self) -> None:
        result = self.run_check('production terraform-github', 'GH_APP_PEM',
                                ENVIRONMENTS='production\nterraform-github\nproduction terraform-github',
                                SECRETS_production_terraform_github='GH_APP_PEM')
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn('still exists in production terraform-github', result.stderr)


if __name__ == '__main__':
    unittest.main()
