"""status-check-gha accepts `plan` alone only when the aggregate already fails on validate."""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

REFERENCES = Path(__file__).resolve().parents[1] / '.ai-rulez/skills/infra/references'
TEMPLATE = (REFERENCES / 'templates/terraform-plan.yml').read_text()
BOTH = '"validate (cloudflare)",\n    "validate (github)",\n    "plan",'


@unittest.skipUnless(os.name == 'posix', 'POSIX shell required')
class StatusCheckGhaTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.checkout = Path(temporary.name)
        for relative_path in ('terraform/github', '.github/workflows', 'references/checks'):
            (self.checkout / relative_path).mkdir(parents=True)
        # Routing has its own coverage; isolate the context rule here.
        (self.checkout / 'references/checks/workflow-routing.sh').write_text('#!/bin/sh\nexit 0\n')

    def check(self, contexts: str, workflow: str = TEMPLATE) -> int:
        (self.checkout / 'terraform/github/branch_protection.tf').write_text(textwrap.dedent(f'''\
            resource "github_branch_protection" "main" {{
              required_status_checks {{
                strict = true
                contexts = [
                {contexts}
                ]
              }}
            }}
            '''))
        (self.checkout / '.github/workflows/terraform-plan.yml').write_text(workflow)
        manifest_text = (REFERENCES / 'steps.yaml').read_text()
        member_body = manifest_text.split('  - id: status-check-gha\n')[1].split('  - id: ')[0]
        check_body = textwrap.dedent(member_body.split('    check: |\n')[1].split('    produces:')[0])
        environment = {**os.environ, 'INFRA_REFERENCES': str(self.checkout / 'references')}
        return subprocess.run(['sh', '-c', check_body], cwd=self.checkout, env=environment,
                              capture_output=True, text=True).returncode

    @staticmethod
    def edit(old: str, new: str) -> str:
        assert TEMPLATE.count(old) == 1, old
        return TEMPLATE.replace(old, new)

    def test_both_validate_contexts_pass(self) -> None:
        self.assertEqual(self.check(BOTH), 0)

    def test_plan_alone_passes_when_the_aggregate_needs_validate(self) -> None:
        self.assertEqual(self.check('"plan"'), 0)

    def test_plan_alone_passes_with_crlf_line_endings(self) -> None:
        self.assertEqual(self.check('"plan"', TEMPLATE.replace('\n', '\r\n')), 0)
        muted = self.edit('  validate:\n    runs-on: ubuntu-latest',
                          '  validate:\n    continue-on-error: true\n    runs-on: ubuntu-latest')
        self.assertEqual(self.check('"plan"', muted.replace('\n', '\r\n')), 1)

    def test_plan_is_always_required(self) -> None:
        self.assertEqual(self.check('"validate (cloudflare)",\n    "validate (github)"'), 1)

    def test_plan_alone_is_red_when_the_aggregate_cannot_fail_on_validate(self) -> None:
        cases = {
            'no validate need': self.edit(
                'needs: [changes, plan-cloudflare, plan-github, validate]',
                'needs: [changes, plan-cloudflare, plan-github]'),
            'validate-ish need': self.edit(
                'needs: [changes, plan-cloudflare, plan-github, validate]',
                'needs: [changes, plan-cloudflare, plan-github, validate-x]'),
            'aggregate not always': self.edit(
                '    needs: [changes, plan-cloudflare, plan-github, validate]\n    if: always()',
                '    needs: [changes, plan-cloudflare, plan-github, validate]\n    if: success()'),
            'failed needs ignored': self.edit(
                'select(.value.result == "failure" or .value.result == "cancelled")',
                'select(.value.result == "cancelled")'),
            'failure only echoed': self.edit(
                '            echo "Prerequisite job(s) failed or cancelled: $failures"\n'
                '            exit 1\n',
                '            echo "Prerequisite job(s) failed or cancelled: $failures"\n'),
            'validate job skippable': self.edit(
                '  validate:\n    runs-on: ubuntu-latest',
                "  validate:\n    if: github.event_name == 'push'\n    runs-on: ubuntu-latest"),
            'validate quoted if': self.edit(
                '  validate:\n    runs-on: ubuntu-latest',
                '  validate:\n    "if": false\n    runs-on: ubuntu-latest'),
            'validate continues on error': self.edit(
                '  validate:\n    runs-on: ubuntu-latest',
                '  validate:\n    continue-on-error: true\n    runs-on: ubuntu-latest'),
            'validate step continues on error': TEMPLATE.replace(
                '      - name: Terraform Format\n',
                '      - name: Terraform Format\n        continue-on-error: true\n', 1),
            'validate job needs a skippable job': self.edit(
                '  validate:\n    runs-on: ubuntu-latest',
                '  validate:\n    needs: plan-cloudflare\n    runs-on: ubuntu-latest'),
            'evaluation step skipped': self.edit(
                '      - name: Evaluate prerequisite job statuses\n',
                '      - name: Evaluate prerequisite job statuses\n        if: false\n'),
            'evaluation step continues on error': self.edit(
                '      - name: Evaluate prerequisite job statuses\n',
                '      - name: Evaluate prerequisite job statuses\n        continue-on-error: true\n'),
            'aggregate continues on error': self.edit(
                '    needs: [changes, plan-cloudflare, plan-github, validate]\n    if: always()\n',
                '    needs: [changes, plan-cloudflare, plan-github, validate]\n    if: always()\n'
                '    continue-on-error: true\n'),
            'validate step skipped in a flow mapping': TEMPLATE.replace(
                '      - name: Terraform Format\n',
                '      - {if: false, name: Skipped}\n      - name: Terraform Format\n', 1),
            'validate step key after a wide dash': TEMPLATE.replace(
                '      - name: Terraform Format\n',
                '      -   continue-on-error: true\n          name: Terraform Format\n', 1),
            'evaluation step muted in a flow mapping': self.edit(
                '      - name: Evaluate prerequisite job statuses\n',
                '      - {name: Pre, continue-on-error: true, run: exit 0}\n'
                '      - name: Evaluate prerequisite job statuses\n'),
            'no validate job': TEMPLATE.replace('\n  validate:\n', '\n  validated:\n', 1),
        }
        for name, workflow in cases.items():
            with self.subTest(case=name):
                self.assertNotEqual(workflow, TEMPLATE)
                self.assertEqual(self.check('"plan"', workflow), 1)
                # The validate contexts make the aggregate shape irrelevant.
                self.assertEqual(self.check(BOTH, workflow), 0)


if __name__ == '__main__':
    unittest.main()
