"""Exercise secret-placement checks with safe, leaking, and missing inventories."""
from __future__ import annotations

import datetime
import json
import os
import re
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

REFERENCES = Path(__file__).resolve().parents[1] / '.ai-rulez/skills/infra/references'


@unittest.skipUnless(os.name == 'posix', 'credential checks require POSIX shell')
class CredentialTierTests(unittest.TestCase):
    def run_check(self, step_id: str, repo_names: list[str], env_names: list[str],
                  inventory: list[dict[str, object]] | None = None,
                  gate_status: int = 0, org_names: list[str] | None = None,
                  org_status: int = 0, owner_type: str = 'Organization',
                  repo_status: int = 0, env_status: int = 0,
                  extra_env: dict[str, str] | None = None,
                  repo_vars: list[str] | None = None, env_vars: list[str] | None = None,
                  repo_var_status: int = 0, env_var_status: int = 0,
                  plan_context: str = 'secrets', apply_context: str = 'secrets',
                  github_jobs: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        manifest = (REFERENCES / 'steps.yaml').read_text()
        block = manifest.split(f'  - id: {step_id}\n', 1)[1].split('\n  - id:', 1)[0]
        match = re.search(r'^    check: \|\n((?:      .*\n|\n)+)', block, re.M)
        self.assertIsNotNone(match)
        script = textwrap.dedent(match.group(1))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'bin').mkdir()
            (root / 'checks').mkdir()
            (root / 'checks/gha-apply-gate.sh').write_text(f'exit {gate_status}\n')
            shutil.copy(REFERENCES / 'checks/apply-environment.sh', root / 'checks')
            shutil.copy(REFERENCES / 'checks/stale-apply-secrets.sh', root / 'checks')
            shutil.copy(REFERENCES / 'checks/secret-name.sh', root / 'checks')
            shutil.copy(REFERENCES / 'checks/credential-context.sh', root / 'checks')
            self.write_workflows(root, extra_env or {}, plan_context, apply_context, github_jobs)
            stub = root / 'bin/gh'
            stub.write_text('#!/bin/sh\ncase "$*" in\n'
                            '  *"variable list"*"--env "*) printf "%s\\n" "$ENV_VARS"; exit "$ENV_VAR_STATUS" ;;\n'
                            '  *"variable list"*) printf "%s\\n" "$REPO_VARS"; exit "$REPO_VAR_STATUS" ;;\n'
                            '  *"organization-secrets"*) printf "%s\\n" "$ORG_NAMES"; exit "$ORG_STATUS" ;;\n'
                            '  *".owner.type"*) printf "%s\\n" "$OWNER_TYPE" ;;\n'
                            '  *"repos/owner/repo/environments"*) printf "%s\\n" ${ENVIRONMENTS:-production} ;;\n'
                            '  *"--env production"*) printf "%s\\n" "$ENV_NAMES"; exit "$ENV_STATUS" ;;\n'
                            '  *"--env "*) e=$(printf "%s\\n" "$@" | sed -n "/^--env$/{n;p;}" | tr - _);'
                            ' eval "printf \'%s\\n\' \\${ENV_NAMES_$e:-}" ;;\n'
                            '  *) printf "%s\\n" "$REPO_NAMES"; exit "$REPO_STATUS" ;;\nesac\n')
            stub.chmod(0o755)
            (root / 'README.md').write_text('fixture\n')
            subprocess.run(['git', 'init', '-q'], cwd=root, check=True)
            subprocess.run(['git', 'add', '.'], cwd=root, check=True)
            subprocess.run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.com',
                            'commit', '-qm', 'fixture'], cwd=root, check=True)
            return subprocess.run(['sh', '-c', script], cwd=root, capture_output=True, text=True,
                                  env={**os.environ, 'PATH': f'{root / "bin"}{os.pathsep}{os.environ["PATH"]}',
                                       'INFRA_REFERENCES': str(root), 'REPO': 'owner/repo',
                                       'REPO_NAMES': '\n'.join(repo_names), 'ENV_NAMES': '\n'.join(env_names),
                                       'ORG_NAMES': '\n'.join(org_names or []), 'ORG_STATUS': str(org_status),
                                       'OWNER_TYPE': owner_type, 'NEW_PROVIDER': 'aws',
                                       'REPO_STATUS': str(repo_status), 'ENV_STATUS': str(env_status),
                                       'REPO_VARS': '\n'.join(repo_vars or []),
                                       'ENV_VARS': '\n'.join(env_vars or []),
                                       'REPO_VAR_STATUS': str(repo_var_status),
                                       'ENV_VAR_STATUS': str(env_var_status),
                                       'NEW_PROVIDER_SECRETS': json.dumps(inventory or []),
                                       'NEW_PROVIDER_CREDENTIALS_VERIFIED_AT': datetime.datetime.now(
                                           datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
                                       **(extra_env or {})})

    def write_workflows(self, root: Path, extra_env: dict[str, str], plan_context: str,
                        apply_context: str, github_jobs: dict[str, str] | None) -> None:
        """The github leaf's jobs read the App IDs through the given context and the PEMs as secrets."""
        env = {**os.environ, 'SECRET_NAMES': extra_env.get('SECRET_NAMES', '')}

        def name(key: str) -> str:
            return subprocess.run(['sh', str(REFERENCES / 'checks/secret-name.sh'), key], env=env,
                                  capture_output=True, text=True).stdout.strip()

        def job(tier: str, context: str) -> str:
            key = 'read' if tier == 'plan' else 'write'
            return (f'  {tier}-github:\n    runs-on: ubuntu-latest\n    steps:\n      - env:\n'
                    f'          ID: ${{{{ {context}.{name(f"github_{key}_app_id")} }}}}\n'
                    f'          INSTALLATION: ${{{{ {context}.{name(f"github_{key}_installation_id")} }}}}\n'
                    f'          PEM: ${{{{ secrets.{name(f"github_{key}_pem")} }}}}\n')

        jobs = {'plan': job('plan', plan_context), 'apply': job('apply', apply_context),
                **(github_jobs or {})}
        workflows = root / '.github/workflows'
        workflows.mkdir(parents=True)
        for tier in ('plan', 'apply'):
            (workflows / f'terraform-{tier}.yml').write_text(f'name: x\njobs:\n{jobs[tier]}')

    def test_bootstrap_requires_read_repo_and_write_environment_only(self) -> None:
        cases = (
            ('cf-token-gha', ['CLOUDFLARE_API_TOKEN_READ'], ['CLOUDFLARE_API_TOKEN']),
            ('gh-app-gha', ['GH_APP_READ_ID', 'GH_APP_READ_INSTALLATION_ID', 'GH_APP_READ_PEM'],
             ['GH_APP_ID', 'GH_APP_INSTALLATION_ID', 'GH_APP_PEM']),
        )
        for step_id, read_names, write_names in cases:
            with self.subTest(step=step_id):
                self.assertEqual(self.run_check(step_id, read_names, write_names).returncode, 0)
                for leaked in write_names:
                    self.assertEqual(self.run_check(step_id, read_names + [leaked], write_names).returncode, 1)
                    self.assertEqual(self.run_check(step_id, read_names, write_names,
                                                    org_names=[leaked]).returncode, 1)
                for missing in read_names:
                    self.assertEqual(self.run_check(step_id, [n for n in read_names if n != missing],
                                                    write_names).returncode, 1)
                self.assertEqual(self.run_check(step_id, read_names, []).returncode, 1)
                self.assertEqual(self.run_check(step_id, read_names, write_names, gate_status=2).returncode, 2)
                self.assertEqual(self.run_check(step_id, read_names, write_names, org_status=1).returncode, 2)
                self.assertEqual(self.run_check(step_id, read_names, write_names, repo_status=1).returncode, 2)
                self.assertEqual(self.run_check(step_id, read_names, write_names, env_status=1).returncode, 2)
                self.assertEqual(self.run_check(step_id, read_names, write_names,
                                                org_status=1, owner_type='User').returncode, 0)
                self.assertEqual(self.run_check(step_id, read_names, write_names,
                                                owner_type='').returncode, 2)

    def test_additional_provider_scopes_and_optional_write_leaks(self) -> None:
        inventory = [{'name': 'READ_TOKEN', 'required': True, 'scope': 'plan'},
                     {'name': 'WRITE_TOKEN', 'required': True, 'scope': 'apply'},
                     {'name': 'OPTIONAL_WRITE', 'required': False, 'scope': 'apply'}]
        self.assertEqual(self.run_check('new-provider-secrets-gha', ['READ_TOKEN'], ['WRITE_TOKEN'],
                                        inventory).returncode, 0)
        for leaked in ('WRITE_TOKEN', 'OPTIONAL_WRITE'):
            self.assertEqual(self.run_check('new-provider-secrets-gha', ['READ_TOKEN'], ['WRITE_TOKEN'],
                                            inventory, org_names=[leaked]).returncode, 1)
        self.assertEqual(self.run_check('new-provider-secrets-gha', ['READ_TOKEN'], ['WRITE_TOKEN'],
                                        inventory, org_status=1).returncode, 2)
        self.assertEqual(self.run_check('new-provider-secrets-gha', ['READ_TOKEN'], ['WRITE_TOKEN'],
                                        inventory, repo_status=1).returncode, 2)
        self.assertEqual(self.run_check('new-provider-secrets-gha', ['READ_TOKEN'], ['WRITE_TOKEN'],
                                        inventory, env_status=1).returncode, 2)
        for repo_names, env_names in ((['READ_TOKEN', 'WRITE_TOKEN'], ['WRITE_TOKEN']),
                                       (['READ_TOKEN', 'OPTIONAL_WRITE'], ['WRITE_TOKEN']),
                                       (['READ_TOKEN'], []), ([], ['READ_TOKEN', 'WRITE_TOKEN'])):
            with self.subTest(repo=repo_names, environment=env_names):
                self.assertEqual(self.run_check('new-provider-secrets-gha', repo_names, env_names,
                                                inventory).returncode, 1)
        for invalid in ([{'name': 'OLD_TOKEN', 'required': True}],
                        [{'name': 'TOKEN', 'required': True, 'scope': 'unknown'}],
                        inventory + [{'name': 'read_token', 'required': True, 'scope': 'apply'}]):
            self.assertEqual(self.run_check('new-provider-secrets-gha', ['READ_TOKEN'], ['WRITE_TOKEN'],
                                            invalid).returncode, 1)

    def test_additional_providers_cannot_take_a_renamed_credentials_default_name(self) -> None:
        inventory = [{'name': 'GH_APP_PEM', 'required': True, 'scope': 'plan'},
                     {'name': 'WRITE_TOKEN', 'required': True, 'scope': 'apply'}]
        renamed = {'SECRET_NAMES': json.dumps({'github_write_pem': 'CUSTOM_GH_PEM'})}
        result = self.run_check('new-provider-secrets-gha', ['GH_APP_PEM'], ['WRITE_TOKEN'], inventory,
                                extra_env=renamed)
        self.assertEqual(result.returncode, 1, result.stderr)
        manifest = (REFERENCES / 'steps.yaml').read_text()
        decision = manifest.split('  - id: new-provider-decision\n', 1)[1].split('\n  - id:', 1)[0]
        self.assertIn("SECRET_NAMES='{}' sh \"$INFRA_REFERENCES/checks/secret-name.sh\" --all", decision)

    def test_credential_context_reads_crlf_workflows(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            workflows = Path(directory) / '.github/workflows'
            workflows.mkdir(parents=True)
            text = 'jobs:\n  plan-github:\n    env:\n      ID: ${{ vars.GH_PLAN_APP_ID }}\n'
            (workflows / 'terraform-plan.yml').write_bytes(text.replace('\n', '\r\n').encode())
            result = subprocess.run(['sh', str(REFERENCES / 'checks/credential-context.sh'), 'github', 'plan',
                                     'GH_PLAN_APP_ID'], cwd=directory, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), 'vars')

    def test_backend_iam_review_cannot_be_skipped_by_legacy_secret_names(self) -> None:
        manifest = (REFERENCES / 'steps.yaml').read_text()
        block = manifest.split('  - id: backend-identity-trust\n', 1)[1].split('\n  - id:', 1)[0]
        self.assertIn('    actor: HUMAN\n', block)
        self.assertIn('    check: ~\n', block)
        self.assertIn('Remove old GCS plan objectAdmin grants', block)
        self.assertIn('fresh-leaf-bootstrap', block)
        self.assertLess(manifest.index('  - id: backend-identity-trust\n'),
                        manifest.index('  - id: plan-cloudflare-gha\n'))


    def test_a_write_secret_another_provider_owns_is_not_stale(self) -> None:
        inventory = [{'name': 'WRITE_TOKEN', 'required': True, 'scope': 'apply'}]
        # aws moved to terraform-aws; WRITE_TOKEN is still in production.
        moved = {'APPLY_ENVIRONMENTS': '{"aws":"terraform-aws"}',
                 'ENVIRONMENTS': 'production terraform-aws',
                 'ENV_NAMES_terraform_aws': 'WRITE_TOKEN'}
        stale = self.run_check('new-provider-secrets-gha', [], ['WRITE_TOKEN'], inventory,
                               extra_env=moved)
        self.assertEqual(stale.returncode, 1, stale.stderr)
        self.assertIn('WRITE_TOKEN still exists in production', stale.stderr)
        # gcp still applies from production and declares the same apply name.
        shared = {**moved, 'ADDITIONAL_PROVIDER_SECRETS': json.dumps([
            {'name': 'aws', 'credential_secrets': inventory},
            {'name': 'gcp', 'credential_secrets': inventory}])}
        result = self.run_check('new-provider-secrets-gha', [], ['WRITE_TOKEN'], inventory,
                                extra_env=shared)
        self.assertEqual(result.returncode, 0, result.stderr)


    def test_additional_providers_cannot_claim_bootstrap_secret_names(self) -> None:
        for reserved in ('GH_APP_PEM', 'cloudflare_api_token', 'GH_APP_READ_ID'):
            with self.subTest(name=reserved):
                inventory = [{'name': reserved, 'required': True, 'scope': 'apply'}]
                self.assertEqual(self.run_check('new-provider-secrets-gha', [], [reserved.upper()],
                                                inventory).returncode, 1)

    # PaketMutfak-shaped configuration: renamed names, App IDs held as variables.
    PLAN_NAMES = {'github_read_app_id': 'GH_PLAN_APP_ID',
                  'github_read_installation_id': 'GH_PLAN_APP_INSTALLATION_ID',
                  'github_read_pem': 'GH_PLAN_APP_PEM'}
    LEAF_ENV = {'APPLY_ENVIRONMENTS': '{"github":"terraform-github","cloudflare":"terraform-cloudflare"}',
                'ENV_NAMES_terraform_cloudflare': 'CLOUDFLARE_API_TOKEN'}

    def paketmutfak(self, names: dict[str, str] | None = None, **kwargs: object):
        apply_secrets = kwargs.get('env', ['GH_APP_PEM'])
        env = {**self.LEAF_ENV, 'ENV_NAMES_terraform_github': ' '.join(apply_secrets),  # type: ignore[arg-type]
               'ENVIRONMENTS': 'terraform-github terraform-cloudflare',
               'SECRET_NAMES': json.dumps(names if names is not None else self.PLAN_NAMES)}
        env.update(kwargs.pop('extra_env', {}))  # type: ignore[arg-type]
        kwargs.setdefault('plan_context', 'vars')
        kwargs.setdefault('apply_context', 'vars')
        return self.run_check('gh-app-gha', kwargs.pop('repo', ['GH_PLAN_APP_PEM']),  # type: ignore[arg-type]
                              kwargs.pop('env', ['GH_APP_PEM']),  # type: ignore[arg-type]
                              extra_env=env,
                              repo_vars=kwargs.pop('repo_vars', ['GH_PLAN_APP_ID', 'GH_PLAN_APP_INSTALLATION_ID']),  # type: ignore[arg-type]
                              env_vars=kwargs.pop('env_vars', ['GH_APP_ID', 'GH_APP_INSTALLATION_ID']),  # type: ignore[arg-type]
                              **kwargs)  # type: ignore[arg-type]

    def test_cloudflare_read_token_can_be_renamed(self) -> None:
        names = {'SECRET_NAMES': json.dumps({'cloudflare_read_token': 'CLOUDFLARE_PLAN_API_TOKEN'})}
        ok = self.run_check('cf-token-gha', ['CLOUDFLARE_PLAN_API_TOKEN'], ['CLOUDFLARE_API_TOKEN'],
                            extra_env=names)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        # The default name no longer satisfies the renamed requirement.
        self.assertEqual(self.run_check('cf-token-gha', ['CLOUDFLARE_API_TOKEN_READ'],
                                        ['CLOUDFLARE_API_TOKEN'], extra_env=names).returncode, 1)
        write = {'SECRET_NAMES': json.dumps({'cloudflare_write_token': 'CF_APPLY'})}
        self.assertEqual(self.run_check('cf-token-gha', ['CLOUDFLARE_API_TOKEN_READ'], ['CF_APPLY'],
                                        extra_env=write).returncode, 0)
        for leak in ({'repo_names': ['CLOUDFLARE_API_TOKEN_READ', 'CF_APPLY']},
                     {'org_names': ['CF_APPLY']}):
            repo = leak.get('repo_names', ['CLOUDFLARE_API_TOKEN_READ'])
            self.assertEqual(self.run_check('cf-token-gha', repo, ['CF_APPLY'], extra_env=write,
                                            org_names=leak.get('org_names')).returncode, 1)

    def test_a_renamed_cloudflare_write_token_still_fails_on_a_leftover_default(self) -> None:
        write = {'SECRET_NAMES': json.dumps({'cloudflare_write_token': 'CF_APPLY'})}
        base = ['CLOUDFLARE_API_TOKEN_READ']
        self.assertEqual(self.run_check('cf-token-gha', base, ['CF_APPLY'], extra_env=write).returncode, 0)
        leftover = self.run_check('cf-token-gha', base + ['CLOUDFLARE_API_TOKEN'], ['CF_APPLY'], extra_env=write)
        self.assertEqual(leftover.returncode, 1, leftover.stderr)
        org = self.run_check('cf-token-gha', base, ['CF_APPLY'], extra_env=write,
                             org_names=['CLOUDFLARE_API_TOKEN'])
        self.assertEqual(org.returncode, 1, org.stderr)

    def test_renamed_github_write_credentials_still_fail_on_leftover_defaults(self) -> None:
        names = {**self.PLAN_NAMES, 'github_write_pem': 'GH_APPLY_PEM',
                 'github_write_app_id': 'GH_APPLY_ID', 'github_write_installation_id': 'GH_APPLY_INST'}
        env = ['GH_APPLY_PEM']
        env_vars = ['GH_APPLY_ID', 'GH_APPLY_INST']
        ok = self.paketmutfak(names=names, env=env, env_vars=env_vars)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        for leaked in ('GH_APP_PEM', 'GH_APP_ID', 'GH_APP_INSTALLATION_ID'):
            with self.subTest(name=leaked):
                repo = self.paketmutfak(names=names, env=env, env_vars=env_vars,
                                        repo=['GH_PLAN_APP_PEM', leaked])
                self.assertEqual(repo.returncode, 1, repo.stderr)
                org = self.paketmutfak(names=names, env=env, env_vars=env_vars, org_names=[leaked])
                self.assertEqual(org.returncode, 1, org.stderr)

    def test_a_renamed_write_credential_still_fails_on_a_default_left_in_a_former_environment(self) -> None:
        cf = {'SECRET_NAMES': json.dumps({'cloudflare_write_token': 'CF_APPLY'}),
              'APPLY_ENVIRONMENTS': '{"cloudflare":"terraform-cloudflare"}',
              'ENVIRONMENTS': 'production terraform-cloudflare',
              'ENV_NAMES_terraform_cloudflare': 'CF_APPLY'}
        clean = self.run_check('cf-token-gha', ['CLOUDFLARE_API_TOKEN_READ'], [], extra_env=cf)
        self.assertEqual(clean.returncode, 0, clean.stderr)
        stale = self.run_check('cf-token-gha', ['CLOUDFLARE_API_TOKEN_READ'], ['CLOUDFLARE_API_TOKEN'], extra_env=cf)
        self.assertEqual(stale.returncode, 1, stale.stderr)
        self.assertIn('CLOUDFLARE_API_TOKEN still exists in production', stale.stderr)
        names = {**self.PLAN_NAMES, 'github_write_pem': 'GH_APPLY_PEM',
                 'github_write_app_id': 'GH_APPLY_ID', 'github_write_installation_id': 'GH_APPLY_INST'}
        for leaked in ('GH_APP_PEM', 'GH_APP_ID', 'GH_APP_INSTALLATION_ID'):
            with self.subTest(name=leaked):
                result = self.paketmutfak(names=names, env=['GH_APPLY_PEM'], env_vars=['GH_APPLY_ID', 'GH_APPLY_INST'],
                                          extra_env={'ENVIRONMENTS': 'legacy-apply terraform-github terraform-cloudflare',
                                                     'ENV_NAMES_legacy_apply': leaked})
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(f'{leaked} still exists in legacy-apply', result.stderr)

    def test_a_default_name_assigned_to_any_credential_is_not_a_legacy_leak(self) -> None:
        # GH_APP_ID is the default GitHub write App ID, but here the Cloudflare read token uses it.
        names = {**self.PLAN_NAMES, 'cloudflare_read_token': 'GH_APP_ID',
                 'github_write_app_id': 'CUSTOM_WRITE_ID'}
        result = self.paketmutfak(names=names, repo=['GH_PLAN_APP_PEM', 'GH_APP_ID'],
                                  env_vars=['CUSTOM_WRITE_ID', 'GH_APP_INSTALLATION_ID'])
        self.assertEqual(result.returncode, 0, result.stderr)
        # CLOUDFLARE_API_TOKEN is the default Cloudflare write token, now the GitHub read PEM.
        cf = {'cloudflare_write_token': 'CF_APPLY', 'github_read_pem': 'CLOUDFLARE_API_TOKEN'}
        ok = self.run_check('cf-token-gha', ['CLOUDFLARE_API_TOKEN_READ', 'CLOUDFLARE_API_TOKEN'], ['CF_APPLY'],
                            extra_env={'SECRET_NAMES': json.dumps(cf)})
        self.assertEqual(ok.returncode, 0, ok.stderr)

    def test_legacy_cleanup_never_deletes_a_currently_assigned_name(self) -> None:
        manifest = (REFERENCES / 'steps.yaml').read_text()
        for step_id, key_names in (('cf-token-gha', {'cloudflare_write_token': 'CF_APPLY',
                                                     'github_read_pem': 'CLOUDFLARE_API_TOKEN'}),
                                   ('gh-app-gha', {'github_write_app_id': 'CUSTOM_ID',
                                                   'cloudflare_read_token': 'GH_APP_ID'})):
            block = manifest.split(f'  - id: {step_id}\n', 1)[1].split('\n  - id:', 1)[0]
            script = [textwrap.dedent(m) for m in re.findall(
                r'^        run: \|\n((?:          .*\n)+)', block, re.M)][-1]
            with self.subTest(step=step_id), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                (root / 'bin').mkdir()
                (root / 'checks').mkdir()
                shutil.copy(REFERENCES / 'checks/secret-name.sh', root / 'checks')
                log = root / 'gh.log'
                stub = root / 'bin/gh'
                stub.write_text(f'#!/bin/sh\necho "$*" >> {log}\n')
                stub.chmod(0o755)
                subprocess.run(['sh', '-c', script], cwd=root, check=True, capture_output=True, text=True,
                               env={**os.environ, 'PATH': f'{root / "bin"}{os.pathsep}{os.environ["PATH"]}',
                                    'INFRA_REFERENCES': str(root), 'REPO': 'owner/repo',
                                    'SECRET_NAMES': json.dumps(key_names)})
                deleted = {line.split()[2] for line in log.read_text().splitlines()}
                self.assertFalse(deleted & {'CLOUDFLARE_API_TOKEN', 'GH_APP_ID'}, deleted)

    def test_invalid_secret_names_cannot_be_verified(self) -> None:
        for bad in ('[]', '{"nope":"X"}', '{"cloudflare_read_token":"has space"}',
                    '{"cloudflare_read_token":"CLOUDFLARE_API_TOKEN"}',
                    '{"github_read_pem":"gh_app_pem"}'):
            with self.subTest(names=bad):
                for step in ('cf-token-gha', 'gh-app-gha'):
                    result = self.run_check(step, ['CLOUDFLARE_API_TOKEN_READ'], ['CLOUDFLARE_API_TOKEN'],
                                            extra_env={'SECRET_NAMES': bad})
                    self.assertEqual(result.returncode, 2, result.stderr)

    def test_github_apps_accept_ids_as_variables_and_pems_as_secrets(self) -> None:
        ok = self.paketmutfak()
        self.assertEqual(ok.returncode, 0, ok.stderr)
        # Each ID must exist as a secret or a variable; a PEM only as a secret.
        self.assertEqual(self.paketmutfak(repo_vars=['GH_PLAN_APP_ID']).returncode, 1)
        self.assertEqual(self.paketmutfak(env_vars=['GH_APP_ID']).returncode, 1)
        self.assertEqual(self.paketmutfak(repo=[], repo_vars=['GH_PLAN_APP_ID', 'GH_PLAN_APP_INSTALLATION_ID',
                                                               'GH_PLAN_APP_PEM']).returncode, 1)
        self.assertEqual(self.paketmutfak(env=[], env_vars=['GH_APP_ID', 'GH_APP_INSTALLATION_ID',
                                                            'GH_APP_PEM']).returncode, 1)
        # A variable at the wrong scope does not count.
        self.assertEqual(self.paketmutfak(repo_vars=[], env_vars=['GH_APP_ID', 'GH_APP_INSTALLATION_ID',
                                                                  'GH_PLAN_APP_ID',
                                                                  'GH_PLAN_APP_INSTALLATION_ID']).returncode, 1)
        # Secrets still satisfy the IDs (the default shape).
        self.assertEqual(self.paketmutfak(repo=['GH_PLAN_APP_PEM', 'GH_PLAN_APP_ID',
                                                 'GH_PLAN_APP_INSTALLATION_ID'],
                                          repo_vars=[], plan_context='secrets').returncode, 0)
        # Unreadable variables cannot be verified.
        self.assertEqual(self.paketmutfak(repo_var_status=1).returncode, 2)
        self.assertEqual(self.paketmutfak(env_var_status=1).returncode, 2)

    def test_id_store_must_match_the_context_the_workflow_reads(self) -> None:
        both = ['GH_PLAN_APP_ID', 'GH_PLAN_APP_INSTALLATION_ID']
        # `vars.NAME` against a secret-only name resolves empty at runtime.
        secret_only = self.paketmutfak(repo=['GH_PLAN_APP_PEM'] + both, repo_vars=[])
        self.assertEqual(secret_only.returncode, 1, secret_only.stderr)
        self.assertEqual(self.paketmutfak(env=['GH_APP_PEM', 'GH_APP_ID', 'GH_APP_INSTALLATION_ID'],
                                          env_vars=[]).returncode, 1)
        # `secrets.NAME` against a variable-only name is the same mismatch.
        variable_only = self.paketmutfak(plan_context='secrets', apply_context='secrets')
        self.assertEqual(variable_only.returncode, 1, variable_only.stderr)
        # A matching store passes, and a lowercase workflow reference matches the uppercased name.
        matching = self.paketmutfak(plan_context='secrets', apply_context='secrets',
                                    repo=['GH_PLAN_APP_PEM'] + both, repo_vars=[],
                                    env=['GH_APP_PEM', 'GH_APP_ID', 'GH_APP_INSTALLATION_ID'], env_vars=[])
        self.assertEqual(matching.returncode, 0, matching.stderr)
        # A job that never references the name cannot prove it is used.
        self.assertEqual(self.paketmutfak(github_jobs={
            'plan': '  plan-github:\n    steps:\n      - run: true\n'}).returncode, 1)

    def test_lowercase_configured_names_match_the_uppercase_inventory(self) -> None:
        lower = {name: value.lower() for name, value in self.PLAN_NAMES.items()}
        result = self.paketmutfak(names=lower)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_write_app_ids_as_repository_variables_are_public_not_a_leak(self) -> None:
        # The IDs are public: a repository variable of a write name is neither a leak nor
        # enough, because the apply environment must still provide them.
        public = self.paketmutfak(repo_vars=['GH_PLAN_APP_ID', 'GH_PLAN_APP_INSTALLATION_ID',
                                             'GH_APP_ID', 'GH_APP_INSTALLATION_ID'])
        self.assertEqual(public.returncode, 0, public.stderr)
        missing = self.paketmutfak(repo_vars=['GH_PLAN_APP_ID', 'GH_PLAN_APP_INSTALLATION_ID',
                                              'GH_APP_ID', 'GH_APP_INSTALLATION_ID'], env_vars=[])
        self.assertEqual(missing.returncode, 1)

    def test_write_pem_and_secret_ids_in_repository_scope_are_still_leaks(self) -> None:
        for leaked in ('GH_APP_PEM', 'GH_APP_ID', 'GH_APP_INSTALLATION_ID'):
            with self.subTest(name=leaked):
                self.assertEqual(self.paketmutfak(repo=['GH_PLAN_APP_PEM', leaked]).returncode, 1)
                self.assertEqual(self.paketmutfak(org_names=[leaked]).returncode, 1)

    def test_resolved_bootstrap_names_stay_reserved_for_additional_providers(self) -> None:
        names = {'SECRET_NAMES': json.dumps({'cloudflare_read_token': 'CLOUDFLARE_PLAN_API_TOKEN'})}
        inventory = [{'name': 'cloudflare_plan_api_token', 'required': True, 'scope': 'plan'}]
        # Otherwise valid (the plan secret exists), so only the reservation can fail it.
        self.assertEqual(self.run_check('new-provider-secrets-gha', ['CLOUDFLARE_PLAN_API_TOKEN'], [],
                                        inventory).returncode, 0)
        self.assertEqual(self.run_check('new-provider-secrets-gha', ['CLOUDFLARE_PLAN_API_TOKEN'], [],
                                        inventory, extra_env=names).returncode, 1)


if __name__ == '__main__':
    unittest.main()
