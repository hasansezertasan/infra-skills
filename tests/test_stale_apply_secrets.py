"""A leaf moved to its own apply environment must not leave write secrets in production."""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / '.ai-rulez/skills/infra/references/checks/stale-apply-secrets.sh'

GH_STUB = r'''#!/bin/sh
case "$*" in
  *'repos/acme/infra/environments '*|*'repos/acme/infra/environments') 
    [ "${ENVS_FAIL:-}" = 1 ] && exit 1
    printf '%s\n' $ENVIRONMENTS ;;
  *'secret list'*'--env production'*)
    [ "${SECRETS_FAIL:-}" = 1 ] && exit 1
    printf '%s\n' $PRODUCTION_SECRETS ;;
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
                    'REPO': 'acme/infra', 'ENVIRONMENTS': 'production terraform-github',
                    'PRODUCTION_SECRETS': 'GH_APP_PEM OTHER'}

    def run_check(self, *arguments: str, **extra: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(['sh', str(SCRIPT), *arguments], env={**self.env, **extra},
                              capture_output=True, text=True)

    def test_a_write_secret_left_in_production_fails(self) -> None:
        result = self.run_check('terraform-github', 'GH_APP_ID', 'GH_APP_PEM')
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn('GH_APP_PEM still exists in production', result.stderr)
        self.assertNotIn('GH_APP_ID', result.stderr)

    def test_clean_production_or_no_production_passes(self) -> None:
        self.assertEqual(self.run_check('terraform-github', 'GH_APP_ID').returncode, 0)
        self.assertEqual(self.run_check('terraform-github', 'GH_APP_PEM',
                                        ENVIRONMENTS='terraform-github').returncode, 0)

    def test_a_leaf_still_on_production_is_not_stale(self) -> None:
        self.assertEqual(self.run_check('production', 'GH_APP_PEM').returncode, 0)

    def test_unreadable_api_cannot_verify(self) -> None:
        self.assertEqual(self.run_check('terraform-github', 'GH_APP_PEM', ENVS_FAIL='1').returncode, 2)
        self.assertEqual(self.run_check('terraform-github', 'GH_APP_PEM', SECRETS_FAIL='1').returncode, 2)


if __name__ == '__main__':
    unittest.main()
