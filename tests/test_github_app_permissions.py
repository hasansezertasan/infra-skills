"""Keep GitHub App permission guidance aligned across setup paths."""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
REFERENCES = ROOT / '.ai-rulez/skills/infra/references'


class GitHubAppPermissionTests(unittest.TestCase):
    def test_documentation_covers_environment_reads_and_membership_writes(self) -> None:
        expected = {
            'github.md': (
                '**Repository**: Administration (R/W), Actions (R), Contents (R), Metadata (R), Pull requests (R/W).',
                '**Organization**: Members (R/W), Administration (R/W).',
            ),
            'docs/secrets.md': (
                'Grant Repository Administration (read/write), Actions (read), Contents (read), Metadata (read), and Pull requests (read/write);',
                'Grant Organization Members (read/write) and Administration (read/write).',
            ),
            'docs/setup.md': (
                '- Repository: Administration (R/W), Actions (R), Contents (R), Metadata (R), Pull requests (R/W).',
                '- Organization: Members (R/W), Administration (R/W).',
            ),
            'docs/hcp-secrets.md': (
                'Permissions: Repository — Administration (read/write), Actions (read), Contents (read), Metadata (read), Pull requests (read/write).',
                'Organization — Members (read/write), Administration (read/write).',
            ),
        }
        for relative_path, permissions in expected.items():
            with self.subTest(path=relative_path):
                text = re.sub(r'\s+', ' ', (REFERENCES / relative_path).read_text(encoding='utf-8'))
                for permission in permissions:
                    self.assertIn(permission, text)
                self.assertIn('environments and deployment branch policies', text)
                self.assertIn('team membership', text)

    def test_both_github_app_steps_list_the_required_permissions(self) -> None:
        manifest = (REFERENCES / 'steps.yaml').read_text(encoding='utf-8')
        apply_rows = (
            'Repository permissions: Administration | Read and write',
            'Repository permissions: Actions | Read-only',
            'Repository permissions: Metadata | Read-only',
            'Repository permissions: Pull requests | Read and write',
            'Organization permissions: Members | Read and write',
            'Organization permissions: Administration | Read and write',
        )
        expected = {
            'gh-app': apply_rows + ('Repository permissions: Contents | Read-only',),
            'gh-app-gha': apply_rows + (
                'Repository permissions: Contents | Read and write',
                'Repository permissions: Administration | Read-only',
                'Organization permissions: Members | Read-only',
                'the plan App never has a write permission',
            ),
        }
        for step_id, permissions in expected.items():
            with self.subTest(step=step_id):
                step = re.sub(r'\s+', ' ', manifest.split(f'  - id: {step_id}\n', 1)[1].split('  - id: ', 1)[0])
                for permission in permissions:
                    self.assertIn(permission, step)
                self.assertIn('deployment branch policies', step)
                self.assertIn('team membership', step)

    def test_actions_apps_separate_read_and_write_permissions(self) -> None:
        plan_manifest = json.loads((REFERENCES / 'templates/apps/terraform-plan.json').read_text(encoding='utf-8'))
        apply_manifest = json.loads((REFERENCES / 'templates/apps/terraform-apply.json').read_text(encoding='utf-8'))
        self.assertTrue(all(permission == 'read' for permission in plan_manifest['default_permissions'].values()))
        for permission_name in ('administration', 'contents', 'members', 'organization_administration'):
            self.assertEqual(apply_manifest['default_permissions'][permission_name], 'write')
        # GitHub needs Contents write to return merge settings on the apply refresh (github.md#rotation).
        self.assertFalse(plan_manifest['hook_attributes']['active'])
        self.assertNotEqual(plan_manifest['name'], apply_manifest['name'])

    def test_write_contents_is_production_only_and_plan_is_read_only(self) -> None:
        manifest = (REFERENCES / 'steps.yaml').read_text(encoding='utf-8')
        step = manifest.split('  - id: gh-app-gha\n', 1)[1].split('  - id: ', 1)[0]
        for line in step.splitlines():
            if re.search(r'gh secret set GH_APP_(ID|INSTALLATION_ID|PEM)\b', line):
                self.assertIn('--env "${APPLY_ENV:?apply environment not resolved}"', line)  # the github leaf's apply environment
        self.assertIn('a second App with its own key; never reuse the plan App', step)
        self.assertIn('merge settings accurately on apply refresh', step)


if __name__ == '__main__':
    unittest.main()
