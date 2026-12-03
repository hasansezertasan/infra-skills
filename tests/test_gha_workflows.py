"""Resume must reject legacy and partially upgraded workflow installations."""
from __future__ import annotations

import json
import os
import re
import textwrap
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.readme_fixture import render

ROOT = Path(__file__).resolve().parents[1]
REFERENCES = ROOT / '.ai-rulez/skills/infra/references'
SCRIPT = REFERENCES / 'checks/gha-workflows.sh'


@unittest.skipUnless(os.name == 'posix', 'workflow check requires POSIX shell')
class WorkflowSetupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.git('init', '-q')
        self.git('config', 'user.name', 'Test')
        self.git('config', 'user.email', 'test@example.com')
        self.workflows = self.root / '.github/workflows'
        self.workflows.mkdir(parents=True)
        self.plan = self.workflows / 'terraform-plan.yml'
        self.apply = self.workflows / 'terraform-apply.yml'
        self.plan.write_text((REFERENCES / 'templates/terraform-plan.yml').read_text())
        self.apply.write_text((REFERENCES / 'templates/terraform-apply.yml').read_text())
        self.helper = self.root / '.github/scripts/terraform-destroy.cjs'
        self.helper.parent.mkdir()
        self.helper.write_text((REFERENCES / 'templates/terraform-destroy.cjs').read_text())
        self.commit()

    def git(self, *args: str) -> None:
        subprocess.run(['git', *args], cwd=self.root, check=True, capture_output=True)

    def commit(self) -> None:
        self.git('add', '.github')
        self.git('commit', '--allow-empty', '-qm', 'test: record workflows')

    def check(self, *, references: bool = True,
              extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        env = {**os.environ, 'INFRA_REFERENCES': str(REFERENCES) if references else '',
               'BACKEND': 'object-storage', 'ADDITIONAL_PROVIDER_NAMES': '[]',
               'APPLY_ENVIRONMENTS': '{}',
               'ADDITIONAL_PROVIDER_SECRETS': '[{"name":"aws","credential_secrets":[{"name":"READ_TOKEN","scope":"plan","required":true},{"name":"WRITE_TOKEN","scope":"apply","required":true}]}]',
               **(extra_env or {})}
        return subprocess.run(['sh', str(SCRIPT)], cwd=self.root, env=env,
                              capture_output=True, text=True)

    def write_unrouted(self) -> None:
        """All leaves on object storage and no route step, as the workflows are in PaketMutfak/infra."""
        plan = self.plan.read_text()
        plan = plan[:plan.index('      - name: Route object-storage leaves')].rstrip('\n') + '\n\n' + plan[plan.index('  plan-cloudflare:'):]
        for leaf in ('cloudflare', 'github'):
            plan = plan.replace(
                f'{leaf}: ${{{{ steps.route.outputs.{leaf} }}}}',
                f"{leaf}: ${{{{ github.event_name == 'workflow_dispatch' || steps.filter.outputs.{leaf} == 'true' }}}}")
        self.plan.write_text(plan)
        apply = self.apply.read_text()
        apply = apply[:apply.index('  # Route by backend only')] + apply[apply.index('  apply-cloudflare:'):]
        for leaf in ('cloudflare', 'github'):
            apply = apply.replace(f"    needs: changes\n    if: needs.changes.outputs.{leaf} == 'true'\n", '')
        self.apply.write_text(apply)
        self.commit()

    def edit(self, path: Path, old: str, new: str) -> None:
        text = path.read_text()
        self.assertIn(old, text)
        path.write_text(text.replace(old, new, 1))
        self.commit()

    GUARD = ("needs.changes.outputs.cloudflare == 'true' && (github.event_name != 'pull_request' || "
             "github.event.pull_request.head.repo.full_name == github.repository)")

    def test_unrouted_workflows_pass(self) -> None:
        self.write_unrouted()
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_unrouted_plan_guard_must_be_exact_but_may_be_folded(self) -> None:
        self.write_unrouted()
        self.assertEqual(self.check().returncode, 0)
        self.edit(self.plan, 'if: ' + self.GUARD, 'if: true || ' + self.GUARD)
        self.assertEqual(self.check().returncode, 1)
        self.edit(self.plan, 'if: true || ' + self.GUARD,
                  "if: >-\n      needs.changes.outputs.cloudflare == 'true' &&\n"
                  "      (github.event_name != 'pull_request' ||\n"
                  '      github.event.pull_request.head.repo.full_name == github.repository)')
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_unrouted_plan_outputs_must_cover_workflow_dispatch(self) -> None:
        self.write_unrouted()
        self.assertEqual(self.check().returncode, 0)
        self.edit(self.plan, "github.event_name == 'workflow_dispatch' || steps.filter.outputs.cloudflare == 'true'",
                  "steps.filter.outputs.cloudflare == 'true'")
        self.assertEqual(self.check().returncode, 1)

    def test_unrouted_apply_jobs_cannot_be_skipped_or_gated(self) -> None:
        self.write_unrouted()
        self.assertEqual(self.check().returncode, 0)
        self.edit(self.apply, '  apply-github:\n', "  apply-github:\n    if: github.ref == 'refs/heads/main'\n")
        self.assertEqual(self.check().returncode, 1)

    def test_route_step_with_id_first_is_still_routed(self) -> None:
        self.write_unrouted()
        self.assertEqual(self.check().returncode, 0)
        template = (REFERENCES / 'templates/terraform-plan.yml').read_text()
        route = template[template.index('      - name: Route object-storage leaves'):template.index('  plan-cloudflare:')]
        route = route.replace('      - name: Route object-storage leaves\n        id: route\n',
                              '      - id: route\n        name: Route object-storage leaves\n')
        self.edit(self.plan, '  plan-cloudflare:', route + '  plan-cloudflare:')
        # Detected as a route step, the routed plan outputs are required again.
        self.assertEqual(self.check().returncode, 1)

    def test_shipped_workflows_pass(self) -> None:
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)

    ENDPOINT = {'STATE_BACKEND': 's3', 'STATE_ENDPOINT': 'https://x.r2.cloudflarestorage.com'}
    INIT_COMMENT = (
        '        #   env:\n'
        '        #     STATE_ACCESS_KEY_ID: ${{ secrets.STATE_ACCESS_KEY_ID }}\n'
        '        #     STATE_SECRET_ACCESS_KEY: ${{ secrets.STATE_SECRET_ACCESS_KEY }}\n'
        '        #   run: terraform init -backend-config="access_key=$STATE_ACCESS_KEY_ID" '
        '-backend-config="secret_key=$STATE_SECRET_ACCESS_KEY"\n'
        '        run: terraform init\n'
    )
    INIT_ENABLED = (
        '        env:\n'
        '          STATE_ACCESS_KEY_ID: ${{ secrets.STATE_ACCESS_KEY_ID }}\n'
        '          STATE_SECRET_ACCESS_KEY: ${{ secrets.STATE_SECRET_ACCESS_KEY }}\n'
        '        run: terraform init -backend-config="access_key=$STATE_ACCESS_KEY_ID" '
        '-backend-config="secret_key=$STATE_SECRET_ACCESS_KEY"\n'
    )

    def enable_state_keys(self) -> None:
        """Do what the template says: swap each leaf's init step for the explicit-keys form."""
        for path in (self.plan, self.apply):
            text = path.read_text()
            self.assertEqual(text.count(self.INIT_COMMENT), 2, path.name)
            path.write_text(text.replace(self.INIT_COMMENT, self.INIT_ENABLED))
        self.commit()

    def test_s3_compatible_state_passes_the_keys_to_init_in_every_job(self) -> None:
        # The shipped templates only carry the commented alternative, so setup must not pass yet.
        self.assertEqual(self.check(extra_env=self.ENDPOINT).returncode, 1)
        self.enable_state_keys()
        self.assertEqual(self.check(extra_env=self.ENDPOINT).returncode, 0)
        # Without an endpoint the state keys are not the backend credential, so referencing
        # them needs a declared inventory secret of the right tier and is rejected here.
        self.assertEqual(self.check(extra_env={'STATE_BACKEND': 's3'}).returncode, 1)
        self.assertEqual(self.check(extra_env={'STATE_BACKEND': 'gcs'}).returncode, 1)

    def test_s3_compatible_state_rejects_every_deviation_from_the_prescribed_init(self) -> None:
        self.enable_state_keys()
        good = self.plan.read_text()
        key = '          STATE_SECRET_ACCESS_KEY: ${{ secrets.STATE_SECRET_ACCESS_KEY }}\n'
        run = self.INIT_ENABLED.split('        run:')[1]
        deviations = {
            'a key dropped from one job': good.replace(key, '', 1),
            'a duplicated key': good.replace(key, key + key, 1),
            'two sibling env mappings': good.replace(key, '        env:\n' + key, 1),
            'the secret_key flag missing': good.replace(
                ' -backend-config="secret_key=$STATE_SECRET_ACCESS_KEY"', '', 1),
            'a plain run line left beside the explicit one': good.replace(
                self.INIT_ENABLED, '        run: terraform init\n' + self.INIT_ENABLED, 1),
            'a different secret behind the variable': good.replace(
                'secrets.STATE_SECRET_ACCESS_KEY', 'secrets.OTHER', 1),
            'a duplicated init step': good.replace(
                '      - name: Terraform Init\n', '      - name: Terraform Init\n        run: true\n'
                '      - name: Terraform Init\n', 1),
        }
        for label, text in deviations.items():
            with self.subTest(label):
                self.assertNotEqual(text, good, label)
                self.plan.write_text(text)
                self.commit()
                self.assertEqual(self.check(extra_env=self.ENDPOINT).returncode, 1, label)
        self.assertIn('-backend-config="access_key=', run)

    def test_s3_compatible_state_jobs_cannot_upload_artifacts(self) -> None:
        # -backend-config values land in .terraform/ and in every saved plan.
        self.enable_state_keys()
        good = self.plan.read_text()
        upload = ('      - uses: actions/upload-artifact@v4\n'
                  '        with:\n          name: plan\n          path: tfplan\n')
        self.plan.write_text(good.replace('      - name: Terraform Init\n',
                                          upload + '      - name: Terraform Init\n', 1))
        self.commit()
        self.assertEqual(self.check(extra_env=self.ENDPOINT).returncode, 1)

    def test_job_level_aws_keys_are_no_longer_the_s3_compatible_credential(self) -> None:
        # The earlier job-level AWS_* form would be overwritten by an AWS provider's own identity.
        self.enable_state_keys()
        head, job = self.plan.read_text().split('\n  plan-cloudflare:\n', 1)
        job = job.replace(
            '    steps:\n', '    env:\n      AWS_ACCESS_KEY_ID: ${{ secrets.AWS_ACCESS_KEY_ID }}\n'
            '      AWS_SECRET_ACCESS_KEY: ${{ secrets.AWS_SECRET_ACCESS_KEY }}\n    steps:\n', 1)
        self.plan.write_text(head + '\n  plan-cloudflare:\n' + job)
        self.commit()
        self.assertEqual(self.check(extra_env=self.ENDPOINT).returncode, 1)

    def test_legacy_workflows_do_not_skip_setup(self) -> None:
        self.plan.write_text(self.plan.read_text().replace('  workflow_dispatch:\n', '')
                             .replace("        if: github.event_name == 'pull_request'\n", '')
                             .replace("github.event_name == 'workflow_dispatch' && 'true' || ", ''))
        old_apply = self.apply.read_text().replace('  workflow_dispatch:\n', '')
        old_apply = old_apply.replace('    branches: [main]', '    branches: [main]\n    paths:\n      - terraform/**')
        old_apply = old_apply.replace('terraform-apply-${{ github.ref }}', 'terraform-apply')
        for leaf in ('cloudflare', 'github'):
            old_apply = old_apply.replace(f'  apply-{leaf}:\n',
                f"  apply-{leaf}:\n    needs: changes\n    if: needs.changes.outputs.{leaf} == 'true'\n")
        self.apply.write_text(old_apply)
        self.commit()
        self.assertEqual(self.check().returncode, 1)

    def test_partial_apply_upgrades_are_rejected(self) -> None:
        original = self.apply.read_text()
        guard_start = original.index("      - name: Refuse to apply a commit that is not main's tip")
        guard_end = original.index('      - name: Terraform Apply', guard_start)
        guard = original[guard_start:guard_end]
        for broken in (
            original.replace('  workflow_dispatch:\n', ''),
            original.replace('    branches: [main]', '    branches: [main]\n    paths:\n      - terraform/**'),
            original.replace('    branches: [main]', '    branches: [main]\n    paths-ignore:\n      - docs/**'),
            original.replace('terraform-apply-${{ github.ref }}', 'terraform-apply'),
            original.replace('cancel-in-progress: false', 'cancel-in-progress: true'),
            original.replace('    branches: [main]\n', '').replace('  workflow_dispatch:', '  workflow_dispatch:\n    branches: [main]'),
            original + '\n  apply-cloudflare:\n    steps: []\n',
            original.replace('  apply-cloudflare:', '  other:'),
            original.replace('  apply-github:', '    if: false\n\n  apply-github:'),
            original.replace('  apply-github:', '    needs: skipped-job\n\n  apply-github:'),
            original.replace('    runs-on:', "    if: needs.changes.outputs.cloudflare == 'true'\n    runs-on:", 1),
            original.replace('    runs-on:', '    needs: changes\n    runs-on:', 1),
            original.replace(guard, '', 1),
            original.replace('            exit 1', '            exit 0'),
            original.replace('          if [ "$GITHUB_REF" != "refs/heads/main" ] ||', '          if'),
            original.replace(guard, '', 1) + guard,
            original.replace(guard, '', 1).replace('      - name: Terraform Init',
                                                   guard + '      - name: Terraform Init', 1),
            original.replace('      - name: Terraform Apply', '      - name: Terraform Apply\n        if: false', 1),
            original.replace('      - name: Terraform Apply', '      - name: Terraform Apply\n        continue-on-error: true', 1),
            original.replace('run: terraform apply -lock=true', 'run: terraform apply -lock=false', 1),
            original.replace('run: terraform plan -lock=true -refresh=true', 'run: terraform plan -lock=true -refresh=false', 1),
            original.replace('secrets.GH_APP_PEM', 'secrets.GH_APP_READ_PEM'),
            original.replace('    environment: production\n', ''),
            original.replace('    environment: production', '    environment: staging'),
            original.replace('    environment: production', '    environment: production\n    environment: staging'),
            original.replace('      - name: Terraform Apply', '      - name: Terraform Apply\n        env:\n          TF_CLI_ARGS_apply: -lock=false', 1),
            original.replace('    runs-on:', '    env:\n      TF_CLI_ARGS_apply: -refresh=false\n    runs-on:', 1),
            original.replace('env:\n', 'env:\n  TF_CLI_ARGS: -refresh=false\n', 1),
        ):
            with self.subTest(broken=broken):
                self.apply.write_text(broken)
                self.commit()
                self.assertEqual(self.check().returncode, 1)

    def test_partial_dispatch_plans_are_rejected(self) -> None:
        original = self.plan.read_text()
        for broken in (
            original.replace('  workflow_dispatch:\n', ''),
            original.replace('  changes:\n', "  changes:\n    if: github.event_name == 'pull_request'\n"),
            original.replace('  plan-cloudflare:', "    if: github.event_name == 'pull_request'\n\n  plan-cloudflare:"),
            original.replace('  plan-cloudflare:', '    needs: skipped-job\n\n  plan-cloudflare:'),
            original.replace('    needs: changes', '    needs: [changes, skipped-job]', 1),
            original.replace('    needs: changes\n', '', 1),
            original.replace("        if: github.event_name == 'pull_request'\n", ''),
            original.replace("github.event_name == 'workflow_dispatch' && 'true' || ", ''),
            original.replace("    if: needs.changes.outputs.cloudflare == 'true'", '    if: false && needs.changes.outputs.cloudflare'),
            original.replace('      cloudflare:', '      cloudflare: false\n      cloudflare:', 1),
            original.replace("              - '.github/scripts/terraform-destroy.cjs'\n", '', 1),
            original.replace("              - '.github/workflows/terraform-*.yml'\n", '', 1),
        ):
            with self.subTest(broken=broken):
                self.plan.write_text(broken)
                self.commit()
                self.assertEqual(self.check().returncode, 1)

    def test_writable_or_refreshing_github_plans_are_rejected(self) -> None:
        original = self.plan.read_text()
        for broken in (
            original.replace('-lock=false ', '', 1),
            original.replace('-refresh=false ', ''),
            original.replace('secrets.CLOUDFLARE_API_TOKEN_READ', 'secrets.CLOUDFLARE_API_TOKEN'),
            original.replace('secrets.GH_APP_READ_PEM', 'secrets.GH_APP_PEM'),
            original.replace('secrets.CLOUDFLARE_API_TOKEN_READ', 'secrets["CLOUDFLARE_API_TOKEN"]'),
            original.replace('secrets.GH_APP_READ_PEM', "secrets['GH_APP_PEM']"),
            original.replace('secrets.CLOUDFLARE_API_TOKEN_READ',
                             'toJSON(secrets) || secrets.CLOUDFLARE_API_TOKEN_READ'),
            original.replace('  plan-cloudflare:\n', '  plan-cloudflare:\n    environment: production\n'),
            original.replace('  plan-cloudflare:\n', '  plan-cloudflare:\n    "environment": production\n'),
            original.replace('  plan-cloudflare:\n', "  plan-cloudflare:\n    'environment': production\n"),
        ):
            with self.subTest(broken=broken):
                self.plan.write_text(broken)
                self.commit()
                self.assertEqual(self.check().returncode, 1)

    def test_dispatch_gate_requires_a_locked_decision_and_no_auto_apply(self) -> None:
        original = self.apply.read_text()
        dispatch_only = original.replace('  push:\n    branches: [main]\n', '')
        decisions = self.root / 'README.md'
        for choice, status, expected in (('dispatch', 'locked', 0),
                                          ('dispatch', 'open', 1),
                                          ('dispatch', 'proposed', 1),
                                          ('dispatch', 'superseded', 1),
                                          ('merge-approval', 'locked', 1)):
            with self.subTest(choice=choice, status=status):
                decisions.write_text(render(decisions=f'| Apply gate | {choice} | {status} |\n'))
                self.git('add', 'README.md')
                self.apply.write_text(dispatch_only)
                self.commit()
                self.assertEqual(self.check().returncode, expected)
        for name, text in (('another decision', render(decisions='| Destructive apply | dispatch | locked |\n')),
                           ('no decisions section', render(config='state_backend: hcp'))):
            with self.subTest(case=name):
                decisions.write_text(text)
                self.git('add', 'README.md')
                self.apply.write_text(dispatch_only)
                self.commit()
                self.assertEqual(self.check().returncode, 1)
        decisions.write_text(render(decisions='| Apply gate | dispatch | locked |\n'))
        self.git('add', 'README.md')
        self.apply.write_text(original)
        self.commit()
        self.assertEqual(self.check().returncode, 1)

    def test_dirty_workflows_are_not_evidence(self) -> None:
        self.apply.write_text(self.apply.read_text() + '# uncommitted\n')
        self.assertEqual(self.check().returncode, 1)

    def test_missing_references_are_unknown(self) -> None:
        self.assertEqual(self.check(references=False).returncode, 2)

    def test_crlf_workflows_preserve_convergence_evidence(self) -> None:
        for workflow_path in (self.plan, self.apply):
            workflow_path.write_bytes(workflow_path.read_bytes().replace(b'\n', b'\r\n'))
        self.commit()
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_missing_dirty_and_outdated_helpers_cannot_skip_setup(self) -> None:
        original = self.helper.read_text()
        self.helper.unlink()
        self.commit()
        self.assertEqual(self.check().returncode, 1)
        self.helper.write_text(original)
        self.commit()
        self.helper.write_text(original + '// dirty\n')
        self.assertEqual(self.check().returncode, 1)
        self.commit()
        self.assertEqual(self.check().returncode, 1)

    def test_saved_plan_and_destructive_guard_cannot_be_bypassed(self) -> None:
        original = self.apply.read_text()
        start = original.index('      - name: Refuse destructive apply without opt-in')
        end = original.index("      - name: Refuse to apply a commit that is not main's tip", start)
        destroy = original[start:end]
        for broken in (
            original.replace(destroy, '', 1),
            original.replace(destroy, '', 1) + destroy,
            original.replace('await enforce(', '// await enforce(', 1),
            original.replace('      - name: Refuse destructive apply without opt-in',
                             '      - name: Refuse destructive apply without opt-in\n        continue-on-error: true', 1),
            original.replace('terraform apply -lock=true -no-color tfplan', 'terraform apply -auto-approve', 1),
            original.replace('terraform plan -lock=true -refresh=true -no-color -out=tfplan', 'terraform plan -no-color', 1),
            original.replace('run: terraform apply -lock=true -no-color tfplan',
                             'run: terraform apply -lock=true -no-color tfplan\n          && terraform apply -destroy -auto-approve', 1),
            original.replace('run: terraform plan -lock=true -refresh=true -no-color -out=tfplan',
                             'run: terraform plan -lock=true -refresh=true -no-color -out=tfplan\n          && terraform apply -auto-approve', 1),
            original.replace('      pull-requests: read', '      pull-requests: none', 1),
            original.replace('      - name: Terraform Apply',
                             '      - name: Replan\n        run: terraform plan -out=tfplan\n\n      - name: Terraform Apply', 1),
            original.replace("      - name: Refuse to apply a commit that is not main's tip",
                             "      - run: terraform plan -out=tfplan\n\n      - name: Refuse to apply a commit that is not main's tip", 1),
        ):
            with self.subTest(broken=broken):
                self.assertNotEqual(broken, original)
                self.apply.write_text(broken)
                self.commit()
                self.assertEqual(self.check().returncode, 1)

    def test_commented_or_misplaced_plan_inspection_is_rejected(self) -> None:
        original = self.plan.read_text()
        command = 'terraform show -json tfplan | node "$GITHUB_WORKSPACE/.github/scripts/terraform-destroy.cjs" > destroys.json'
        for broken in (
            original.replace(command, '# ' + command, 1),
            original.replace('            ' + command, '            true\n      # ' + command, 1),
            original.replace('        id: plan', '        id: other', 1),
            original.replace('        if: steps.plan.outputs.exitcode',
                             "        if: github.event_name == 'pull_request' && steps.plan.outputs.exitcode", 1),
        ):
            with self.subTest(broken=broken):
                self.plan.write_text(broken)
                self.commit()
                self.assertEqual(self.check().returncode, 1)

    def test_summary_must_precede_reporting_and_status_must_propagate_failure(self) -> None:
        original = self.plan.read_text()
        start = original.index('      - name: Summarize Destructive Changes')
        end = original.index('      - name: Post Plan to PR', start)
        inventory = original[start:end]
        reordered = original.replace(inventory, '', 1).replace(
            '      - name: Check Plan Status', inventory + '      - name: Check Plan Status', 1)
        for broken in (reordered,
                       original.replace("        if: steps.plan.outputs.exitcode != '0'", '        if: false', 1)):
            with self.subTest(broken=broken):
                self.plan.write_text(broken)
                self.commit()
                self.assertEqual(self.check().returncode, 1)

    def new_provider_check(self, provider: str = 'aws') -> subprocess.CompletedProcess[str]:
        manifest = (REFERENCES / 'steps.yaml').read_text()
        body = manifest.split('  - id: new-provider-workflow-gha\n', 1)[1].split('\n  - id:', 1)[0]
        match = re.search(r'^    check: \|\n((?:      .*\n|\n)+)', body, re.M)
        script = textwrap.dedent(match.group(1))
        return subprocess.run(['sh', '-c', script], cwd=self.root,
                               env={**os.environ, 'INFRA_REFERENCES': str(REFERENCES),
                                    'NEW_PROVIDER': provider, 'BACKEND': 'object-storage',
                                    'ADDITIONAL_PROVIDER_NAMES': json.dumps([provider]),
                                    'NEW_PROVIDER_SECRETS': '[{"name":"READ_TOKEN","scope":"plan","required":true},{"name":"WRITE_TOKEN","scope":"apply","required":true}]'}, capture_output=True, text=True)

    def test_requested_provider_must_exist_as_actual_jobs(self) -> None:
        # Comments can satisfy the old name/path grep, but are not provider jobs.
        self.plan.write_text(self.plan.read_text() + '# plan-aws: terraform/aws\n')
        self.apply.write_text(self.apply.read_text() + '# apply-aws: terraform/aws\n')
        self.commit()
        self.assertEqual(self.new_provider_check().returncode, 1)
        for provider in ('', '../aws'):
            self.assertEqual(self.new_provider_check(provider).returncode, 2)

    def test_every_added_leaf_requires_a_guard_and_dispatch_plan(self) -> None:
        for target in (self.plan, self.apply):
            text = target.read_text()
            # Append a copy of the first provider job, with provider names changed.
            prefix = 'plan' if target == self.plan else 'apply'
            first = text.split(f'  {prefix}-cloudflare:', 1)[1].split(f'\n  {prefix}-github:', 1)[0]
            credential_name = 'READ_TOKEN' if target == self.plan else 'WRITE_TOKEN'
            first = first.replace('CLOUDFLARE_API_TOKEN_READ', credential_name).replace('CLOUDFLARE_API_TOKEN', credential_name)
            target.write_text(text + f'\n  {prefix}-aws:' + first.replace('cloudflare', 'aws'))
        # Job output is mandatory for dispatch as well as PR filtering.
        self.plan.write_text(self.plan.read_text().replace('    outputs:\n',
            "    outputs:\n      aws: ${{ github.event_name == 'workflow_dispatch' && 'true' || steps.filter.outputs.aws }}\n", 1))
        self.commit()
        # The legacy unfiltered output is insufficient: a new provider must also
        # declare its backend route and participate in the required aggregate.
        self.assertEqual(self.new_provider_check().returncode, 1)
        plan_original = self.plan.read_text()
        aws_filter = ("            aws:\n"
                      "              - 'terraform/aws/**'\n"
                      "              - 'terraform/modules/**'\n"
                      "              - 'mise.toml'\n"
                      "              - 'mise.lock'\n"
                      "              - 'README.md'\n"
                      "              - '.github/workflows/terraform-*.yml'\n"
                      "              - '.github/scripts/terraform-destroy.cjs'\n")
        aws_init = "          leaf_aws=false\n"
        aws_decision = ("          if [ \"$LEAF_AWS_BACKEND\" = \"object-storage\" ] && [ \"$LEAF_AWS_CHANGED\" = \"true\" ]; then\n"
                        "            leaf_aws=true\n"
                        "          fi\n")
        aws_emission = "          echo \"aws=$leaf_aws\" >> \"$GITHUB_OUTPUT\"\n"
        # Complete the backend routing the aggregate and route step demand for aws.
        for target in (self.plan, self.apply):
            text = (target.read_text()
                .replace('  TF_INPUT: false\n',
                         '  TF_INPUT: false\n  LEAF_AWS_BACKEND: object-storage\n', 1)
                .replace('          GITHUB_CHANGED: \'true\'\n',
                         '          GITHUB_CHANGED: \'true\'\n          LEAF_AWS_CHANGED: \'true\'\n', 1)
                .replace("          GITHUB_CHANGED: ${{ github.event_name == 'workflow_dispatch' && 'true' || steps.filter.outputs.github }}\n",
                         "          GITHUB_CHANGED: ${{ github.event_name == 'workflow_dispatch' && 'true' || steps.filter.outputs.github }}\n"
                         "          LEAF_AWS_CHANGED: ${{ github.event_name == 'workflow_dispatch' && 'true' || steps.filter.outputs.aws }}\n", 1)
                .replace('          github=false\n', '          github=false\n' + aws_init, 1)
                .replace('            github=true\n          fi\n',
                         '            github=true\n          fi\n' + aws_decision, 1)
                .replace('          echo "github=$github" >> "$GITHUB_OUTPUT"\n',
                         '          echo "github=$github" >> "$GITHUB_OUTPUT"\n' + aws_emission, 1))
            if target == self.plan:
                text = text.replace('      aws: ${{ github.event_name == \'workflow_dispatch\' && \'true\' || steps.filter.outputs.aws }}',
                                    '      aws: ${{ steps.route.outputs.aws }}')
            else:
                text = text.replace('      github: ${{ steps.route.outputs.github }}\n',
                                    '      github: ${{ steps.route.outputs.github }}\n'
                                    '      aws: ${{ steps.route.outputs.aws }}\n', 1)
            target.write_text(text)
        self.plan.write_text(self.plan.read_text()
            .replace('          filters: |\n', '          filters: |\n' + aws_filter, 1)
            .replace('    needs: [changes, plan-cloudflare, plan-github, validate]',
                     '    needs: [changes, plan-cloudflare, plan-github, plan-aws, validate]', 1)
            .replace('          GITHUB_CHANGED: ${{ needs.changes.outputs.github }}\n',
                     '          GITHUB_CHANGED: ${{ needs.changes.outputs.github }}\n'
                     '          LEAF_AWS_CHANGED: ${{ needs.changes.outputs.aws }}\n', 1)
            .replace("""          if [ "$GITHUB_CHANGED" = "true" ] && [ "$plan_github_result" != "success" ]; then
            echo "Error: terraform/github changed but plan-github did not succeed (result: $plan_github_result)"
            echo "The leaf plan did not succeed. Check its logs for init, authentication, or plan errors; fork PRs cannot run authenticated plans."
            exit 1
          fi
""",
                     """          if [ "$GITHUB_CHANGED" = "true" ] && [ "$plan_github_result" != "success" ]; then
            echo "Error: terraform/github changed but plan-github did not succeed (result: $plan_github_result)"
            echo "The leaf plan did not succeed. Check its logs for init, authentication, or plan errors; fork PRs cannot run authenticated plans."
            exit 1
          fi
          plan_aws_result=$(echo '${{ toJson(needs) }}' | jq -r '.["plan-aws"].result // "skipped"')
          if [ "$LEAF_AWS_CHANGED" = "true" ] && [ "$plan_aws_result" != "success" ]; then
            echo "Error: terraform/aws changed but plan-aws did not succeed (result: $plan_aws_result)"
            echo "The leaf plan did not succeed. Check its logs for init, authentication, or plan errors; fork PRs cannot run authenticated plans."
            exit 1
          fi
""", 1))
        self.commit()
        self.assertEqual(self.new_provider_check().returncode, 0)
        # Inventory placement alone cannot catch apply incorrectly using a read secret.
        apply_original = self.apply.read_text()
        self.apply.write_text(apply_original.replace('secrets.WRITE_TOKEN', 'secrets.READ_TOKEN'))
        self.commit()
        self.assertEqual(self.new_provider_check().returncode, 1)
        for replacement in ("''", "'' # use secrets.WRITE_TOKEN here",
                            "'' # ${{ secrets.WRITE_TOKEN }}",
                            'secrets.WRITE_TOKEN', "''\n          # ${{ secrets.WRITE_TOKEN }}",
                            "${{ format('token={0}', secrets.READ_TOKEN) }}",
                            "${{ format('token={0}', secrets.WRITE_TOKEN) }}",
                            "${{ secrets.WRITE_TOKEN || secrets.READ_TOKEN }}"):
            self.apply.write_text(apply_original.replace('${{ secrets.WRITE_TOKEN }}', replacement))
            self.commit()
            self.assertEqual(self.new_provider_check().returncode, 1)
        # A remaining valid required reference must not mask a wrapped wrong-tier one.
        wrapped = apply_original.replace('${{ secrets.WRITE_TOKEN }}',
            "${{ format('token={0}', secrets.READ_TOKEN) }}", 1)
        self.apply.write_text(wrapped)
        self.commit()
        self.assertEqual(self.new_provider_check().returncode, 1)
        # A hash inside a quoted active expression value is not a YAML comment.
        self.apply.write_text(apply_original.replace('${{ secrets.WRITE_TOKEN }}',
                                                     "'${{ secrets.WRITE_TOKEN }} # retained'"))
        self.commit()
        self.assertEqual(self.new_provider_check().returncode, 0)
        self.apply.write_text(apply_original)
        self.commit()
        env = {**os.environ, 'INFRA_REFERENCES': str(REFERENCES),
               'BACKEND': 'object-storage',
               'ADDITIONAL_PROVIDER_NAMES': json.dumps(['aws']),
               'ADDITIONAL_PROVIDER_SECRETS': '[{"name":"aws","credential_secrets":[{"name":"READ_TOKEN","scope":"plan","required":true},{"name":"WRITE_TOKEN","scope":"apply","required":true}]}]'}
        result = subprocess.run(['sh', str(SCRIPT)], cwd=self.root, env=env,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        plan_original = self.plan.read_text()
        for broken in (plan_original.replace('secrets.READ_TOKEN', 'secrets.WRITE_TOKEN'),
                       plan_original.replace('secrets.READ_TOKEN', 'secrets.UNDECLARED_TOKEN'),
                       plan_original.replace('${{ secrets.READ_TOKEN }}', "''")):
            self.plan.write_text(broken)
            self.commit()
            self.assertEqual(self.new_provider_check().returncode, 1)
        self.plan.write_text(plan_original)
        self.commit()
        self.plan.write_text(plan_original.replace("      aws: ${{ steps.route.outputs.aws }}",
                                                   "      aws: ${{ steps.filter.outputs.aws }}"))
        self.commit()
        self.assertEqual(self.new_provider_check().returncode, 1)
        self.plan.write_text(plan_original)
        self.apply.write_text(self.apply.read_text().replace('  apply-aws:\n', '  apply-aws:\n    if: false\n'))
        self.commit()
        self.assertEqual(self.new_provider_check().returncode, 1)

    def apply_with_environment(self, leaf: str, name: str) -> None:
        text = self.apply.read_text()
        head, job = text.split(f'\n  apply-{leaf}:\n', 1)
        job = job.replace('    environment: production\n', f'    environment: {name}\n', 1)
        self.apply.write_text(head + f'\n  apply-{leaf}:\n' + job)
        self.commit()

    PAKETMUTFAK_NAMES = json.dumps({'cloudflare_read_token': 'CLOUDFLARE_PLAN_API_TOKEN',
                                    'github_read_app_id': 'GH_PLAN_APP_ID',
                                    'github_read_installation_id': 'GH_PLAN_APP_INSTALLATION_ID',
                                    'github_read_pem': 'GH_PLAN_APP_PEM'})

    def test_renamed_credentials_and_variable_app_ids_are_accepted(self) -> None:
        plan = self.plan.read_text()
        for old, new in (('secrets.CLOUDFLARE_API_TOKEN_READ', 'secrets.CLOUDFLARE_PLAN_API_TOKEN'),
                         ('secrets.GH_APP_READ_ID', 'vars.GH_PLAN_APP_ID'),
                         ('secrets.GH_APP_READ_INSTALLATION_ID', 'vars.GH_PLAN_APP_INSTALLATION_ID'),
                         ('secrets.GH_APP_READ_PEM', 'secrets.GH_PLAN_APP_PEM')):
            self.assertIn(old, plan)
            plan = plan.replace(old, new)
        self.plan.write_text(plan)
        apply = self.apply.read_text()
        for old, new in (('secrets.GH_APP_ID', 'vars.GH_APP_ID'),
                         ('secrets.GH_APP_INSTALLATION_ID', 'vars.GH_APP_INSTALLATION_ID')):
            self.assertIn(old, apply)
            apply = apply.replace(old, new)
        self.apply.write_text(apply)
        self.commit()
        self.assertEqual(self.check().returncode, 1)  # the defaults still apply without the map
        result = self.check(extra_env={'SECRET_NAMES': self.PAKETMUTFAK_NAMES})
        self.assertEqual(result.returncode, 0, result.stderr)
        # A write credential under a configured name in a plan job is still refused.
        self.plan.write_text(plan.replace('secrets.GH_PLAN_APP_PEM', 'secrets.GH_APP_PEM', 1))
        self.commit()
        self.assertEqual(self.check(extra_env={'SECRET_NAMES': self.PAKETMUTFAK_NAMES}).returncode, 1)

    def apply_renamed_credentials(self) -> str:
        plan = self.plan.read_text()
        for old, new in (('secrets.CLOUDFLARE_API_TOKEN_READ', 'secrets.CLOUDFLARE_PLAN_API_TOKEN'),
                         ('secrets.GH_APP_READ_ID', 'vars.GH_PLAN_APP_ID'),
                         ('secrets.GH_APP_READ_INSTALLATION_ID', 'vars.GH_PLAN_APP_INSTALLATION_ID'),
                         ('secrets.GH_APP_READ_PEM', 'secrets.GH_PLAN_APP_PEM')):
            plan = plan.replace(old, new)
        apply = self.apply.read_text()
        for old, new in (('secrets.GH_APP_ID', 'vars.GH_APP_ID'),
                         ('secrets.GH_APP_INSTALLATION_ID', 'vars.GH_APP_INSTALLATION_ID')):
            apply = apply.replace(old, new)
        self.apply.write_text(apply)
        self.plan.write_text(plan)
        return plan

    def test_a_quoted_vars_string_is_not_a_variable_reference(self) -> None:
        plan = self.apply_renamed_credentials()
        self.commit()
        self.assertEqual(self.check(extra_env={'SECRET_NAMES': self.PAKETMUTFAK_NAMES}).returncode, 0)
        self.plan.write_text(plan.replace('${{ vars.GH_PLAN_APP_ID }}', "${{ 'vars.GH_PLAN_APP_ID' }}"))
        self.commit()
        self.assertEqual(self.check(extra_env={'SECRET_NAMES': self.PAKETMUTFAK_NAMES}).returncode, 1)
        # Whitespace inside a direct reference is still direct.
        self.plan.write_text(plan.replace('${{ vars.GH_PLAN_APP_ID }}', '${{vars.GH_PLAN_APP_ID}}'))
        self.commit()
        self.assertEqual(self.check(extra_env={'SECRET_NAMES': self.PAKETMUTFAK_NAMES}).returncode, 0)

    def test_lowercase_configured_names_match_case_insensitive_references(self) -> None:
        plan = self.apply_renamed_credentials()
        for name in ('CLOUDFLARE_PLAN_API_TOKEN', 'GH_PLAN_APP_ID', 'GH_PLAN_APP_INSTALLATION_ID',
                     'GH_PLAN_APP_PEM'):
            plan = plan.replace(f'.{name} ', f'.{name.lower()} ')
        self.plan.write_text(plan)
        self.commit()
        names = json.dumps({key: value.lower() for key, value in json.loads(self.PAKETMUTFAK_NAMES).items()})
        result = self.check(extra_env={'SECRET_NAMES': names})
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_invalid_secret_names_cannot_be_verified(self) -> None:
        self.assertEqual(self.check(extra_env={'SECRET_NAMES': '{"bogus":"X"}'}).returncode, 2)

    def test_apply_jobs_use_the_leafs_mapped_environment(self) -> None:
        mapped = {'APPLY_ENVIRONMENTS': '{"cloudflare":"terraform-cloudflare"}'}
        # The shipped template still says production, which the map no longer allows.
        self.assertEqual(self.check(extra_env=mapped).returncode, 1)
        self.apply_with_environment('cloudflare', 'terraform-cloudflare')
        self.assertEqual(self.check(extra_env=mapped).returncode, 0)
        # Without the mapping the same job is a deviation from production.
        self.assertEqual(self.check().returncode, 1)

    def test_invalid_apply_environments_cannot_be_verified(self) -> None:
        result = self.check(extra_env={'APPLY_ENVIRONMENTS': '{"cloudflare":"bad name"}'})
        self.assertEqual(result.returncode, 2)


if __name__ == '__main__':
    unittest.main()
