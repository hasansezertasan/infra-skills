"""Protect the resumable, provider-neutral Phase 6 contract."""

from __future__ import annotations

import datetime
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.readme_fixture import ReadmeFixture


REPO_ROOT = Path(__file__).resolve().parents[1]
STEPS = REPO_ROOT / ".ai-rulez/skills/infra/references/steps.yaml"
LEAF_CLOUD = (
    REPO_ROOT
    / ".ai-rulez/skills/infra/references/checks/leaf-cloud.sh"
)
ADD = REPO_ROOT / ".ai-rulez/skills/infra-add/SKILL.md"
CONFIG = REPO_ROOT / ".ai-rulez/skills/infra/references/config.md"
HCP = REPO_ROOT / ".ai-rulez/skills/infra/references/hcp.md"
HCP_CURRENT_PLAN = (
    REPO_ROOT
    / ".ai-rulez/skills/infra/references/checks/hcp-current-plan.sh"
)
STATUS = REPO_ROOT / ".ai-rulez/skills/infra-status/SKILL.md"
STATUS_RUNBOOK = (
    REPO_ROOT / ".ai-rulez/skills/infra/references/hcp-status.md"
)


def phase_six_steps() -> dict[str, str]:
    text = STEPS.read_text(encoding="utf-8")
    matches = list(re.finditer(r"^  - id: (new-provider-[^\n]+)\n", text, re.MULTILINE))
    return {
        match.group(1): text[match.start() : matches[index + 1].start()]
        if index + 1 < len(matches)
        else text[match.start() :]
        for index, match in enumerate(matches)
    }


def literal_check(step: str) -> str:
    match = re.search(r"^    check: \|\n(?P<body>(?:      .*\n)+)", step, re.MULTILINE)
    if match is None:
        raise AssertionError("step has no literal check")
    return "\n".join(
        line.removeprefix("      ") for line in match.group("body").splitlines()
    )


class NewProviderFlowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.steps = phase_six_steps()
        # Startup exports a validated backend before any manifest check.
        self.env = {**os.environ, "BACKEND": "hcp", "NEW_PROVIDER_BACKEND": "hcp",
                    "HAS_HCP": "true", "HCP_LEAVES": '["cloudflare","github"]'}

    def test_phase_six_tracks_every_resumable_state_in_order(self) -> None:
        self.assertEqual(
            list(self.steps),
            [
                # Common steps (both modes)
                "new-provider-inventory",
                "new-provider-decision",
                "new-provider-leaf",
                "new-provider-toolchain",
                "new-provider-lock",
                # Execution is provisioned before any credential handoff.
                "new-provider-workflow-gha",
                # HCP mode steps
                "new-provider-workspace-bootstrap",
                "new-provider-workspace",
                "new-provider-plan-access",
                "new-provider-fork-safety",
                "new-provider-plan-access-gha",
                "new-provider-fork-safety-gha",
                "new-provider-credentials",
                "new-provider-gcp-wif-trust",
                "new-provider-identity-trust-gha",
                "new-provider-plan",
                # Object-storage mode steps
                "new-provider-secrets-gha",
                "new-provider-plan-gha",
            ],
        )
        for name, step in self.steps.items():
            with self.subTest(step=name):
                self.assertIn("    phase: 6\n", step)
                self.assertIn("    check:", step)

    @unittest.skipUnless(os.name == "posix", "manifest checks are POSIX shell")
    def test_keyless_provider_credentials_skip_secret_listing(self) -> None:
        step = self.steps["new-provider-secrets-gha"]
        check = literal_check(step)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ReadmeFixture(root).config("additional_providers: []\n")
            bin_dir = root / "bin"
            bin_dir.mkdir()
            gh = bin_dir / "gh"
            gh.write_text("#!/bin/sh\nexit 99\n", encoding="utf-8")
            gh.chmod(0o755)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            subprocess.run(["git", "add", "."], cwd=root, check=True)
            subprocess.run(
                ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com",
                 "commit", "-qm", "fixture"],
                cwd=root,
                check=True,
            )
            verified_at = datetime.datetime.now(datetime.timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            )
            result = subprocess.run(
                ["/bin/sh", "-c", check],
                cwd=root,
                env={
                    **os.environ,
                    "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
                    "NEW_PROVIDER_SECRETS": "[]",
                     "NEW_PROVIDER_CREDENTIALS_VERIFIED_AT": verified_at,
                     "NEW_PROVIDER_CREDENTIALS_BACKEND": "object-storage",
                    "INFRA_REFERENCES": str(LEAF_CLOUD.parent.parent),
                },
                capture_output=True,
                text=True,
            )
            stale_attestation = subprocess.run(
                ["/bin/sh", "-c", check], cwd=root,
                env={**os.environ, "NEW_PROVIDER_SECRETS": "[]",
                     "NEW_PROVIDER_CREDENTIALS_VERIFIED_AT": verified_at,
                     "NEW_PROVIDER_CREDENTIALS_BACKEND": "hcp"},
                capture_output=True, text=True,
            )
            self.assertEqual(stale_attestation.returncode, 1)
            empty_binding = subprocess.run(
                ['/bin/sh', '-c', literal_check(self.steps['new-provider-credentials'])], cwd=root,
                env={**os.environ, 'NEW_PROVIDER_CREDENTIALS_BACKEND': '', 'hcp_api': 'invalid'},
                capture_output=True, text=True,
            )
            self.assertEqual(empty_binding.returncode, 1)
        self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipUnless(os.name == "posix", "manifest checks are POSIX shell")
    def test_inventory_is_a_manifest_check_not_router_prose(self) -> None:
        inventory = self.steps["new-provider-inventory"]
        self.assertIn("ADDITIONAL_PROVIDER_NAMES", inventory)
        self.assertIn("for leaf in terraform/*/", inventory)
        self.assertIn("cloudflare|github", inventory)
        self.assertIn("index($name) != null", inventory)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "terraform/gcp").mkdir(parents=True)
            (root / "terraform/gcp/versions.tf").write_text(
                'terraform { cloud { workspaces { name = "gcp" } } }\n',
                encoding="utf-8",
            )
            common_env = {
                **self.env,
                "ADDITIONAL_PROVIDER_WORKSPACES": '["gcp"]',
                "HCP_LEAVES": '["cloudflare","github","gcp"]',
                "INFRA_REFERENCES": str(LEAF_CLOUD.parent.parent),
            }
            untracked = subprocess.run(
                ["/bin/sh", "-c", literal_check(inventory)],
                cwd=root,
                env={**common_env, "ADDITIONAL_PROVIDER_NAMES": "[]"},
                capture_output=True,
                text=True,
            )
            tracked = subprocess.run(
                ["/bin/sh", "-c", literal_check(inventory)],
                cwd=root,
                env={**common_env, "ADDITIONAL_PROVIDER_NAMES": '["gcp"]'},
                capture_output=True,
                text=True,
            )
        self.assertEqual(untracked.returncode, 1)
        self.assertEqual(tracked.returncode, 0, tracked.stderr)

    @unittest.skipUnless(os.name == "posix", "manifest checks are POSIX shell")
    def test_inventory_skips_modules_and_rejects_workspace_collisions(self) -> None:
        inventory = self.steps["new-provider-inventory"]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "terraform/modules/network").mkdir(parents=True)
            (root / "terraform/modules/network/main.tf").write_text(
                'variable "name" {}\n', encoding="utf-8"
            )
            base_env = {
                **self.env,
                "INFRA_REFERENCES": str(LEAF_CLOUD.parent.parent),
            }
            module_only = subprocess.run(
                ["/bin/sh", "-c", literal_check(inventory)],
                cwd=root,
                env={
                    **base_env,
                    "ADDITIONAL_PROVIDER_NAMES": "[]",
                    "ADDITIONAL_PROVIDER_WORKSPACES": "[]",
                },
                capture_output=True,
                text=True,
            )
            collision = subprocess.run(
                ["/bin/sh", "-c", literal_check(inventory)],
                cwd=root,
                env={
                    **base_env,
                    "ADDITIONAL_PROVIDER_NAMES": '["gcp"]',
                    "ADDITIONAL_PROVIDER_WORKSPACES": '["cloudflare"]',
                    "HCP_LEAVES": '["cloudflare","github","gcp"]',
                },
                capture_output=True,
                text=True,
            )
        self.assertEqual(module_only.returncode, 0, module_only.stderr)
        self.assertNotEqual(collision.returncode, 0)

    @unittest.skipUnless(os.name == "posix", "manifest checks are POSIX shell")
    def test_inventory_tracks_provider_directory_before_cloud_exists(self) -> None:
        inventory = self.steps["new-provider-inventory"]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "terraform/gcp").mkdir(parents=True)
            (root / "terraform/gcp/versions.tf").write_text(
                'terraform { required_version = ">= 1.0" }\n', encoding="utf-8"
            )
            env = {
                **self.env,
                "ADDITIONAL_PROVIDER_WORKSPACES": "[]",
                "ADDITIONAL_PROVIDER_MISE_TOOLS": "[]",
                "INFRA_REFERENCES": str(LEAF_CLOUD.parent.parent),
            }
            missing = subprocess.run(
                ["/bin/sh", "-c", literal_check(inventory)],
                cwd=root,
                env={**env, "ADDITIONAL_PROVIDER_NAMES": "[]"},
                capture_output=True,
                text=True,
            )
        self.assertNotEqual(missing.returncode, 0)

    @unittest.skipUnless(os.name == "posix", "manifest checks are POSIX shell")
    def test_inventory_rejects_reserved_bootstrap_leaf_names(self) -> None:
        inventory = self.steps["new-provider-inventory"]
        env = {
            **self.env,
            "ADDITIONAL_PROVIDER_WORKSPACES": '["extra"]',
            "INFRA_REFERENCES": str(LEAF_CLOUD.parent.parent),
        }
        for name in ("cloudflare", "github", "modules"):
            result = subprocess.run(
                ["/bin/sh", "-c", literal_check(inventory)],
                env={**env, "ADDITIONAL_PROVIDER_NAMES": f'["{name}"]'},
                capture_output=True,
                text=True,
            )
            with self.subTest(name=name):
                self.assertNotEqual(result.returncode, 0)

    def test_decision_is_not_inferred_from_the_leaf_directory(self) -> None:
        decision = self.steps["new-provider-decision"]
        self.assertIn("infra:decisions start", decision)
        self.assertIn("terraform/README.md", decision)
        self.assertIn("locked", decision)
        self.assertIn('clean($2) == expected', decision)
        self.assertIn('clean($3) == "adopt"', decision)
        self.assertNotIn('check: "test -d terraform/gcp"', decision)
        self.assertIn("git diff --quiet HEAD", decision)
        self.assertIn("git diff --cached --quiet HEAD", decision)
        self.assertIn(
            'grep -Eq "(^|[^A-Za-z0-9_-])terraform/$NEW_PROVIDER(/|',
            decision,
        )

    def decision_env(self) -> dict[str, str]:
        return {
            **self.env,
            "NEW_PROVIDER": "gcp",
            "NEW_PROVIDER_WORKSPACE": "gcp",
            "NEW_PROVIDER_MISE_TOOLS": '["gcloud"]',
            "NEW_PROVIDER_MISE_CONFIG_BLOB": "",
            "NEW_PROVIDER_MISE_LOCK_BLOB": "",
            "NEW_PROVIDER_FORK_PLANS_DISABLED": "false",
            "NEW_PROVIDER_FORK_PLANS_WORKSPACE_ID": "",
            "NEW_PROVIDER_CREDENTIALS_VERIFIED_AT": "",
            "NEW_PROVIDER_CREDENTIALS": (
                '[{"key":"TFC_GCP_PROVIDER_AUTH","category":"env",'
                '"sensitive":false}]'
            ),
        }

    @unittest.skipUnless(os.name == "posix", "manifest checks are POSIX shell")
    def test_only_locked_rows_decide_provider_and_authentication(self) -> None:
        decision = self.steps["new-provider-decision"]
        env = self.decision_env()
        provider = "| Provider: gcp | adopt | {} |\n"
        auth = "| GCP authentication | Workload Identity Federation | {} |\n"
        header = "| Decision | Choice | Status |\n"
        cases = {
            "both locked": (header + provider.format("locked") + auth.format("locked"), True),
            "provider proposed": (header + provider.format("proposed") + auth.format("locked"), False),
            "provider superseded": (header + provider.format("superseded") + auth.format("locked"), False),
            "authentication proposed": (header + provider.format("locked") + auth.format("proposed"), False),
            "authentication superseded": (header + provider.format("locked") + auth.format("superseded"), False),
            "provider row missing": (header + auth.format("locked"), False),
            "authentication row missing": (header + provider.format("locked"), False),
            "no rows": (header, False),
            "no decisions section": (None, False),
        }
        for name, (table, passes) in cases.items():
            with self.subTest(case=name), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                (root / "terraform").mkdir()
                (root / "terraform/README.md").write_text("terraform/gcp\n", encoding="utf-8")
                ReadmeFixture(root).decisions(table)
                subprocess.run(["git", "init", "-q"], cwd=root, check=True)
                subprocess.run(["git", "add", "README.md", "terraform/README.md"], cwd=root, check=True)
                subprocess.run(
                    ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com",
                     "commit", "-qm", name],
                    cwd=root, check=True,
                )
                result = subprocess.run(
                    ["/bin/sh", "-c", literal_check(decision)],
                    cwd=root, env=env, capture_output=True, text=True,
                )
                self.assertEqual(result.returncode == 0, passes, result.stderr)

    @unittest.skipUnless(os.name == "posix", "manifest checks are POSIX shell")
    def test_decision_requires_the_standardized_affirmative_row(self) -> None:
        decision = self.steps["new-provider-decision"]
        env = self.decision_env()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "terraform").mkdir()
            (root / "terraform/README.md").write_text(
                "terraform/gcp\n", encoding="utf-8"
            )
            readme = ReadmeFixture(root)
            readme.config("additional_providers:\n  - name: gcp\n")
            decisions = readme.decisions
            decisions(
                "| Decision | Choice | Status |\n"
                "| Use AWS, not GCP | aws | locked |\n"
            )
            # Every case runs against a committed fixture. Uncommitted, the check fails
            # at its git cleanliness gate whatever the rows say, and the case proves
            # nothing about the row logic.
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            subprocess.run(
                ["git", "add", "README.md",
                 "terraform/README.md"],
                cwd=root,
                check=True,
            )

            def commit(message: str) -> None:
                subprocess.run(
                    ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com",
                     "commit", "-qam", message],
                    cwd=root,
                    check=True,
                )

            commit("unrelated decision")
            negative = subprocess.run(
                ["/bin/sh", "-c", literal_check(decision)],
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
            )
            decisions(
                "| Decision | Choice | Status |\n"
                "| Provider: gcp | adopt | locked |\n"
            )
            commit("provider row only")
            # A non-GCP inventory, so the GCP choice validation cannot be what turns
            # this red: only the missing authentication row can.
            no_auth = subprocess.run(
                ["/bin/sh", "-c", literal_check(decision)],
                cwd=root,
                env={**env, "NEW_PROVIDER_CREDENTIALS": (
                    '[{"key":"EXAMPLE_TOKEN","category":"env","sensitive":true}]'
                )},
                capture_output=True,
                text=True,
            )
            decisions(
                "| Decision | Choice | Status |\n"
                "| Provider: gcp | adopt | locked |\n"
                "| GCP authentication | Workload Identity Federation | locked |\n"
            )
            (root / "terraform/README.md").write_text(
                "terraform/gcp-old\n", encoding="utf-8"
            )
            commit("prefix-only readme")
            prefix_only = subprocess.run(
                ["/bin/sh", "-c", literal_check(decision)],
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
            )
            (root / "terraform/README.md").write_text(
                "terraform/gcp\n", encoding="utf-8"
            )
            commit("test fixture")
            positive = subprocess.run(
                ["/bin/sh", "-c", literal_check(decision)],
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
            )
            # A keyless decision over a key inventory would skip the WIF trust check and
            # go green on the key it rejected; the reverse is just as contradictory.
            key_inventory = subprocess.run(
                ["/bin/sh", "-c", literal_check(decision)],
                cwd=root,
                env={**env, "NEW_PROVIDER_CREDENTIALS": (
                    '[{"key":"GOOGLE_CREDENTIALS","category":"env","sensitive":true}]'
                )},
                capture_output=True,
                text=True,
            )
            decisions(
                "| Decision | Choice | Status |\n"
                "| Provider: gcp | adopt | locked |\n"
                "| GCP authentication | service-account key | locked |\n"
            )
            subprocess.run(
                ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com",
                 "commit", "-qam", "key decision"],
                cwd=root,
                check=True,
            )
            key_decision_wif_inventory = subprocess.run(
                ["/bin/sh", "-c", literal_check(decision)],
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
            )
            # Another provider's federation shares the words but not the GCP variable.
            decisions(
                "| Decision | Choice | Status |\n"
                "| Provider: gcp | adopt | locked |\n"
                "| GCP authentication | Workload Identity Federation | locked |\n"
            )
            subprocess.run(
                ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com",
                 "commit", "-qam", "wif decision"],
                cwd=root,
                check=True,
            )
            azure_wif = subprocess.run(
                ["/bin/sh", "-c", literal_check(decision)],
                cwd=root,
                env={**env, "NEW_PROVIDER_MISE_TOOLS": "[]", "NEW_PROVIDER_CREDENTIALS": (
                    '[{"key":"ARM_USE_OIDC","category":"env","sensitive":false}]'
                )},
                capture_output=True,
                text=True,
            )
            decisions(
                "| Decision | Choice | Status |\n"
                "| Provider: gcp | adopt | locked |\n"
                "| GCP authentication | service-account key | locked |\n"
            )
            subprocess.run(
                ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com",
                 "commit", "-qam", "key decision again"],
                cwd=root,
                check=True,
            )
            # Two locked authentication rows: row order must not be the decision.
            decisions(
                "| Decision | Choice | Status |\n"
                "| Provider: gcp | adopt | locked |\n"
                "| GCP authentication | Workload Identity Federation | locked |\n"
                "| GCP authentication | service-account key | locked |\n"
            )
            commit("two auth rows")
            two_auth_rows = subprocess.run(
                ["/bin/sh", "-c", literal_check(decision)],
                cwd=root,
                env={**env, "NEW_PROVIDER_CREDENTIALS": (
                    '[{"key":"GOOGLE_CREDENTIALS","category":"env","sensitive":true}]'
                )},
                capture_output=True,
                text=True,
            )
            # GCLOUD_/CLOUDSDK_ keys are GCP credentials too, so a WIF decision over one
            # is a mismatch, not "some other provider".
            decisions(
                "| Decision | Choice | Status |\n"
                "| Provider: gcp | adopt | locked |\n"
                "| GCP authentication | Workload Identity Federation | locked |\n"
            )
            commit("wif decision over gcloud keyfile")
            gcloud_keyfile_wif = subprocess.run(
                ["/bin/sh", "-c", literal_check(decision)],
                cwd=root,
                env={**env, "NEW_PROVIDER_CREDENTIALS": (
                    '[{"key":"GCLOUD_KEYFILE_JSON","category":"env","sensitive":true}]'
                )},
                capture_output=True,
                text=True,
            )
            lowercase_key_wif = subprocess.run(
                ["/bin/sh", "-c", literal_check(decision)],
                cwd=root,
                env={**env, "NEW_PROVIDER_CREDENTIALS": (
                    '[{"key":"google_credentials","category":"terraform","sensitive":true}]'
                )},
                capture_output=True,
                text=True,
            )
            # Free text reduced to a keyword is not a decision.
            free_text = {}
            for choice, inventory in (
                ("hardware token",
                 '[{"key":"GOOGLE_CREDENTIALS","category":"env","sensitive":true}]'),
                ("do not use Workload Identity Federation",
                 '[{"key":"TFC_GCP_PROVIDER_AUTH","category":"env","sensitive":false}]'),
            ):
                decisions(
                    "| Decision | Choice | Status |\n"
                    "| Provider: gcp | adopt | locked |\n"
                    f"| GCP authentication | {choice} | locked |\n"
                )
                subprocess.run(
                    ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com",
                     "commit", "-qam", f"choice {choice}"],
                    cwd=root,
                    check=True,
                )
                free_text[choice] = subprocess.run(
                    ["/bin/sh", "-c", literal_check(decision)],
                    cwd=root,
                    env={**env, "NEW_PROVIDER_CREDENTIALS": inventory},
                    capture_output=True,
                    text=True,
                )
            decisions(
                "| Decision | Choice | Status |\n"
                "| Provider: gcp | adopt | locked |\n"
                "| GCP authentication | service-account key | locked |\n"
            )
            subprocess.run(
                ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com",
                 "commit", "-qam", "key decision final"],
                cwd=root,
                check=True,
            )
            visible_key = subprocess.run(
                ["/bin/sh", "-c", literal_check(decision)],
                cwd=root,
                env={**env, "NEW_PROVIDER_CREDENTIALS": (
                    '[{"key":"GOOGLE_CREDENTIALS","category":"env","sensitive":false}]'
                )},
                capture_output=True,
                text=True,
            )
            # A key under a custom name is still GCP key authentication: the entry pins
            # gcloud and chose a service-account key, so the documented inventory applies.
            custom_key_name = subprocess.run(
                ["/bin/sh", "-c", literal_check(decision)],
                cwd=root,
                env={**env, "NEW_PROVIDER_MISE_TOOLS": "[]", "NEW_PROVIDER_CREDENTIALS": (
                    '[{"key":"GCP_KEY","category":"terraform","sensitive":false}]'
                )},
                capture_output=True,
                text=True,
            )
            extra_credential = subprocess.run(
                ["/bin/sh", "-c", literal_check(decision)],
                cwd=root,
                env={**env, "NEW_PROVIDER_CREDENTIALS": (
                    '[{"key":"GOOGLE_CREDENTIALS","category":"env","sensitive":true},'
                    '{"key":"GOOGLE_OAUTH_ACCESS_TOKEN","category":"env","sensitive":false}]'
                )},
                capture_output=True,
                text=True,
            )
            key_decision_key_inventory = subprocess.run(
                ["/bin/sh", "-c", literal_check(decision)],
                cwd=root,
                env={**env, "NEW_PROVIDER_CREDENTIALS": (
                    '[{"key":"GOOGLE_CREDENTIALS","category":"env","sensitive":true}]'
                )},
                capture_output=True,
                text=True,
            )
        self.assertEqual(azure_wif.returncode, 0, azure_wif.stderr)
        self.assertNotEqual(two_auth_rows.returncode, 0, "two locked authentication rows")
        self.assertNotEqual(gcloud_keyfile_wif.returncode, 0, "WIF decision, GCLOUD_ inventory")
        self.assertNotEqual(lowercase_key_wif.returncode, 0, "WIF decision, google_credentials")
        self.assertNotEqual(visible_key.returncode, 0, "key declared non-sensitive")
        self.assertNotEqual(custom_key_name.returncode, 0, "key under a custom variable name")
        self.assertNotEqual(extra_credential.returncode, 0, "a second Google credential beside the key")
        for choice, credentials in free_text.items():
            with self.subTest(choice=choice):
                self.assertNotEqual(credentials.returncode, 0, "free-text GCP auth choice")
        self.assertNotEqual(key_inventory.returncode, 0, "WIF decision, key inventory")
        self.assertNotEqual(key_decision_wif_inventory.returncode, 0, "key decision, WIF inventory")
        self.assertEqual(key_decision_key_inventory.returncode, 0, key_decision_key_inventory.stderr)
        self.assertNotEqual(negative.returncode, 0)
        self.assertNotEqual(no_auth.returncode, 0, "the authentication decision is required")
        self.assertNotEqual(prefix_only.returncode, 0)
        self.assertEqual(positive.returncode, 0, positive.stderr)

    def test_explicit_adoption_bootstraps_an_empty_inventory(self) -> None:
        protocol = (
            REPO_ROOT
            / ".ai-rulez/skills/infra/references/protocol.md"
        ).read_text(encoding="utf-8")
        self.assertIn("new-provider-decision` once in bootstrap mode", protocol)
        self.assertIn("must never\ndiscard an explicit adoption request", protocol)
        self.assertIn("before the\nfull mise preflight", protocol)

    def test_workspace_check_asserts_the_complete_safety_contract(self) -> None:
        workspace = self.steps["new-provider-workspace"]
        for marker in (
            '"working-directory"',
            '"execution-mode"',
            '"terraform-version"',
            '"auto-apply"',
            '"auto-destroy-at"',
            '"auto-destroy-activity-duration"',
            '"speculative-enabled"',
            '"file-triggers-enabled"',
            '"queue-all-runs"',
            '"global-remote-state"',
            '"trigger-patterns"',
            '"vcs-repo"',
            '"README.md"',
            '"terraform/modules/**"',
            '"mise.toml"',
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, workspace)
        self.assertIn(
            '== ([$dir + "/**", "terraform/modules/**", "README.md", "mise.toml"] | sort)',
            workspace,
        )
        self.assertIn('($a["queue-all-runs"] == false)', workspace)
        self.assertIn('test "$hcp_api" = "https://app.terraform.io/api/v2"', workspace)
        self.assertIn("    tri_state: true", workspace)
        self.assertIn("*) exit 2", workspace)

        helper = HCP.read_text(encoding="utf-8").split(
            "  set_workspace_config () {", 1
        )[1].split("\n  }", 1)[0]
        for marker in (
            '"working-directory":$dir',
            '"execution-mode":"remote"',
            '"auto-apply":false',
            '"auto-destroy-at":null',
            '"auto-destroy-activity-duration":null',
            '"speculative-enabled":true',
            '"queue-all-runs":false',
            '"vcs-repo":{identifier:$repo',
            'branch:"main"',
        ):
            with self.subTest(reconciliation=marker):
                self.assertIn(marker, helper)
        self.assertIn('[ "$existing_repo" = "$REPO" ]', helper)
        self.assertIn("refusing to reconfigure workspace owned by", helper)
        self.assertIn("CONFIRM_WORKSPACE_ID", helper)

    @unittest.skipUnless(os.name == "posix", "the check is a POSIX shell script")
    def test_leaf_check_reads_name_from_the_cloud_workspace_block(self) -> None:
        leaf = self.steps["new-provider-leaf"]
        self.assertIn("checks/leaf-cloud.sh", leaf)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "versions.tf").write_text(
                'resource "example" "x" { name = "gcp" }\n'
                'terraform { cloud { organization = "acme" } }\n',
                encoding="utf-8",
            )
            result = subprocess.run(
                ["/bin/sh", str(LEAF_CLOUD), str(root), "workspace"],
                capture_output=True,
                text=True,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")

    def test_leaf_check_validates_the_complete_cloud_target(self) -> None:
        leaf = self.steps["new-provider-leaf"]
        self.assertIn('grep -Fx "organization=$ORG"', leaf)
        self.assertIn("app.terraform.io", leaf)
        self.assertIn("workspaces.name=$NEW_PROVIDER_WORKSPACE", leaf)

    @unittest.skipUnless(os.name == "posix", "the check is a POSIX shell script")
    def test_leaf_parser_keeps_reading_cloud_after_workspaces_closes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "versions.tf").write_text(
                """terraform {
  cloud {
    workspaces {
      name = "gcp"
    }
    hostname = "app.terraform.io"
    organization = "acme"
  }
}
""",
                encoding="utf-8",
            )
            values = {
                key: subprocess.run(
                    ["/bin/sh", str(LEAF_CLOUD), str(root), key],
                    capture_output=True,
                    text=True,
                    check=True,
                ).stdout.strip()
                for key in ("workspace", "hostname", "organization")
            }
        self.assertEqual(
            values,
            {
                "workspace": "gcp",
                "hostname": "app.terraform.io",
                "organization": "acme",
            },
        )

    @unittest.skipUnless(os.name == "posix", "the check is a POSIX shell script")
    def test_leaf_parser_ignores_nested_host_and_organization_tags(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "versions.tf").write_text(
                """terraform {
  cloud {
    workspaces {
      tags = {
        hostname = "attacker.example"
        organization = "wrong-org"
      }
    }
    hostname = "app.terraform.io"
    organization = "acme"
  }
}
""",
                encoding="utf-8",
            )
            values = {
                key: subprocess.run(
                    ["/bin/sh", str(LEAF_CLOUD), str(root), key],
                    capture_output=True,
                    text=True,
                    check=True,
                ).stdout.strip()
                for key in ("hostname", "organization")
            }
            all_settings = subprocess.run(
                ["/bin/sh", str(LEAF_CLOUD), str(root), "all"],
                capture_output=True,
                text=True,
                check=True,
            ).stdout
        self.assertEqual(
            values,
            {"hostname": "app.terraform.io", "organization": "acme"},
        )
        self.assertIn("hostname=app.terraform.io", all_settings)
        self.assertIn("organization=acme", all_settings)
        self.assertNotIn("attacker.example", all_settings)
        self.assertNotIn("wrong-org", all_settings)

    @unittest.skipUnless(os.name == "posix", "the check is a POSIX shell script")
    def test_leaf_parser_ignores_cloud_blocks_outside_terraform(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "versions.tf").write_text(
                '''resource "example_service" "decoy" {
  cloud {
    organization = "wrong-org"
    workspaces { name = "wrong-workspace" }
  }
}
terraform {
  cloud {
    organization = "acme"
    workspaces { name = "gcp" }
  }
}
''',
                encoding="utf-8",
            )
            all_settings = subprocess.run(
                ["/bin/sh", str(LEAF_CLOUD), str(root), "all"],
                capture_output=True,
                text=True,
                check=True,
            ).stdout
        self.assertIn("organization=acme", all_settings)
        self.assertIn("workspaces.name=gcp", all_settings)
        self.assertNotIn("wrong-org", all_settings)
        self.assertNotIn("wrong-workspace", all_settings)

    @unittest.skipUnless(os.name == "posix", "the check is a POSIX shell script")
    def test_leaf_parser_ignores_comment_delimiters_inside_strings(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "a-route.tf").write_text(
                'resource "example_route" "all" { route_pattern = "/*" }\n',
                encoding="utf-8",
            )
            (root / "versions.tf").write_text(
                'terraform {\n  cloud {\n    organization = "acme"\n'
                '    workspaces { name = "gcp" }\n  }\n}\n',
                encoding="utf-8",
            )
            all_settings = subprocess.run(
                ["/bin/sh", str(LEAF_CLOUD), str(root), "all"],
                capture_output=True,
                text=True,
                check=True,
            ).stdout
        self.assertIn("organization=acme", all_settings)
        self.assertIn("workspaces.name=gcp", all_settings)

    @unittest.skipUnless(os.name == "posix", "the check is a POSIX shell script")
    def test_leaf_parser_ignores_heredoc_markers_inside_strings(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "a-command.tf").write_text(
                'locals { example = "example command: cat <<EOF" }\n', encoding="utf-8"
            )
            (root / "versions.tf").write_text(
                'terraform {\n  cloud {\n    organization = "acme"\n'
                '    workspaces { name = "gcp" }\n  }\n}\n',
                encoding="utf-8",
            )
            all_settings = subprocess.run(
                ["/bin/sh", str(LEAF_CLOUD), str(root), "all"],
                capture_output=True,
                text=True,
                check=True,
            ).stdout
        self.assertIn("organization=acme", all_settings)
        self.assertIn("workspaces.name=gcp", all_settings)

    @unittest.skipUnless(os.name == "posix", "the check is a POSIX shell script")
    def test_leaf_parser_ignores_escaped_braces_inside_strings(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "versions.tf").write_text(
                'locals { decoy = "quoted \\\" } cloud { \\\" text" }\n'
                'terraform {\n  cloud { organization = "acme"\n'
                '    workspaces { name = "gcp" }\n  }\n}\n',
                encoding="utf-8",
            )
            all_settings = subprocess.run(
                ["/bin/sh", str(LEAF_CLOUD), str(root), "all"],
                capture_output=True,
                text=True,
                check=True,
            ).stdout
        self.assertIn("organization=acme", all_settings)
        self.assertIn("workspaces.name=gcp", all_settings)

    def test_toolchain_retrusts_after_the_leaf_before_provider_commands(self) -> None:
        leaf = self.steps["new-provider-leaf"]
        toolchain = self.steps["new-provider-toolchain"]
        self.assertIn("do not execute the CLI", leaf)
        self.assertIn("    actor: HUMAN", toolchain)
        self.assertIn("commit all four reviewed files", toolchain)
        self.assertIn("NEW_PROVIDER_MISE_CONFIG_BLOB", toolchain)
        self.assertIn("NEW_PROVIDER_MISE_LOCK_BLOB", toolchain)
        self.assertIn("git hash-object -- mise.toml", toolchain)
        self.assertIn("git hash-object -- mise.lock", toolchain)
        self.assertIn("README.md", toolchain)
        self.assertIn("mise trust mise.toml", toolchain)
        self.assertIn("mise trust --show", toolchain)
        self.assertIn('$repo_dir: trusted', toolchain)
        self.assertIn("MISE_LOCKED=1", toolchain)
        self.assertIn("NEW_PROVIDER_MISE_TOOLS", toolchain)
        self.assertIn("--dry-run-code", toolchain)
        self.assertIn('mise which "$tool" --version', toolchain)
        self.assertIn('mise exec "$tool"', toolchain)
        self.assertIn("complete preflight", toolchain)

    def test_leaf_must_be_tracked_and_clean(self) -> None:
        leaf = self.steps["new-provider-leaf"]
        lock = self.steps["new-provider-lock"]
        self.assertIn("git ls-files --error-unmatch", leaf)
        self.assertIn(".terraform.lock.hcl", leaf)
        self.assertIn("terraform init -backend=false", leaf)
        self.assertIn("git --no-optional-locks status --porcelain", leaf)
        self.assertIn('checks/provider-requirements.sh', lock)
        self.assertIn('tri_state: true', lock)
        self.assertIn("version && checksum", lock)
        self.assertNotIn('terraform -chdir="terraform/$NEW_PROVIDER" providers', leaf)

    @unittest.skipUnless(os.name == "posix", "manifest checks are POSIX shell")
    def test_leaf_rejects_a_lock_without_required_provider_selection(self) -> None:
        lock_check = self.steps["new-provider-lock"]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            provider_dir = root / "terraform/gcp"
            provider_dir.mkdir(parents=True)
            (provider_dir / "versions.tf").write_text(
                'terraform {\n  cloud {\n    organization = "acme"\n'
                '    workspaces { name = "gcp" }\n  }\n}\n',
                encoding="utf-8",
            )
            lock = provider_dir / ".terraform.lock.hcl"
            lock.write_text(
                'provider "registry.terraform.io/hashicorp/google" {\n'
                '  version = "6.0.0"\n  hashes = [\n    "h1:fixture",\n  ]\n}\n',
                encoding="utf-8",
            )
            bin_dir = root / "bin"
            bin_dir.mkdir()
            terraform = bin_dir / "terraform"
            terraform.write_text(
                "#!/bin/sh\necho 'Providers required by configuration:'\n"
                "echo 'provider[registry.terraform.io/hashicorp/google] 6.0.0'\n"
                'exit "${TERRAFORM_PROVIDERS_EXIT:-0}"\n',
                encoding="utf-8",
            )
            terraform.chmod(0o755)
            git_env = os.environ | {
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_SYSTEM": os.devnull,
            }
            subprocess.run(["git", "init", "-q"], cwd=root, env=git_env, check=True)
            subprocess.run(["git", "add", "."], cwd=root, env=git_env, check=True)
            subprocess.run(
                ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com",
                 "commit", "-qm", "valid lock"],
                cwd=root, env=git_env, check=True,
            )
            env = os.environ | {
                "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
                "NEW_PROVIDER": "gcp",
                "NEW_PROVIDER_WORKSPACE": "gcp",
                "ORG": "acme",
                "INFRA_REFERENCES": str(LEAF_CLOUD.parent.parent),
            }
            valid = subprocess.run(
                ["/bin/sh", "-c", literal_check(lock_check)], cwd=root, env=env,
                capture_output=True, text=True,
            )
            failed_provider_query = subprocess.run(
                ["/bin/sh", "-c", literal_check(lock_check)], cwd=root,
                env={**env, "TERRAFORM_PROVIDERS_EXIT": "1"},
                capture_output=True, text=True,
            )
            lock.write_text("# empty lock\n", encoding="utf-8")
            subprocess.run(["git", "add", str(lock)], cwd=root, env=git_env, check=True)
            subprocess.run(
                ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com",
                 "commit", "-qm", "empty lock"],
                cwd=root, env=git_env, check=True,
            )
            empty = subprocess.run(
                ["/bin/sh", "-c", literal_check(lock_check)], cwd=root, env=env,
                capture_output=True, text=True,
            )
        self.assertEqual(valid.returncode, 0, valid.stderr)
        self.assertNotEqual(empty.returncode, 0)
        self.assertEqual(failed_provider_query.returncode, 2)

    def test_workspace_bootstrap_makes_the_creation_handoff_reachable(self) -> None:
        bootstrap = self.steps["new-provider-workspace-bootstrap"]
        self.assertIn("    tri_state: true", bootstrap)
        self.assertIn("404) exit 1", bootstrap)
        self.assertIn("*) exit 2", bootstrap)
        self.assertIn("create_ws", bootstrap)
        self.assertIn("resolve_vcs_connection", bootstrap)

    def test_plan_access_reuses_repository_derived_inventory(self) -> None:
        access = self.steps["new-provider-plan-access"]
        self.assertIn("hcp-apply-scope.sh", access)
        self.assertIn('HCP_SCOPE_WORKSPACE="$NEW_PROVIDER_WORKSPACE"', access)
        self.assertIn("    tri_state: true", access)
        self.assertIn("`Plan`", access)
        self.assertIn("`Write`", access)
        self.assertNotIn("create_ws", access)

    def test_fork_plan_safety_is_durable_and_precedes_credentials(self) -> None:
        safety = self.steps["new-provider-fork-safety"]
        self.assertIn("    actor: HUMAN", safety)
        self.assertIn("NEW_PROVIDER_FORK_PLANS_DISABLED", safety)
        self.assertIn("NEW_PROVIDER_FORK_PLANS_WORKSPACE_ID", safety)
        self.assertIn("Version Control", safety)
        self.assertIn("fork", safety.lower())
        self.assertIn("git diff --quiet HEAD -- README.md", safety)
        self.assertIn("actual_id", safety)

    def test_credentials_check_matches_declared_metadata(self) -> None:
        credentials = self.steps["new-provider-credentials"]
        self.assertIn("/vars", credentials)
        self.assertIn("NEW_PROVIDER_CREDENTIALS", credentials)
        for attribute in (".key", ".category", ".sensitive"):
            with self.subTest(attribute=attribute):
                self.assertIn(attribute, credentials)
        self.assertNotIn(".attributes.value", credentials)
        self.assertIn('test "$hcp_api" = "https://app.terraform.io/api/v2"', credentials)
        self.assertIn("    tri_state: true", credentials)
        # Not paginated (#90): one request, and a named next page fails closed.
        self.assertIn('curl -sf "$hcp_api/workspaces/$WS_ID/vars" \\', credentials)
        self.assertNotIn("/vars?", credentials)
        self.assertIn('.meta.pagination["next-page"] == null', credentials)
        self.assertIn("NEW_PROVIDER_CREDENTIALS_VERIFIED_AT", credentials)
        self.assertIn("fromdateiso8601", credentials)
        self.assertIn('strftime("%Y-%m-%dT%H:%M:%SZ")', credentials)
        self.assertIn("$epoch <= now", credentials)
        self.assertIn("git diff --quiet HEAD -- README.md", credentials)
        self.assertIn("($actual == $wanted)", credentials)
        self.assertIn("/varsets?page%5Bsize%5D=1", credentials)
        self.assertIn("varset_count=", credentials)
        self.assertIn('test "$varset_count" -eq 0 || exit 1', credentials)
        self.assertNotIn("all($expected[]", credentials)

    def test_first_plan_targets_the_parameterized_leaf(self) -> None:
        plan = self.steps["new-provider-plan"]
        self.assertIn("hcp-current-plan.sh", plan)
        self.assertIn("configuration-version relationship", plan)
        self.assertIn("configured upstream", plan)
        self.assertIn("gh pr create --draft", plan)
        self.assertIn("    tri_state: true", plan)
        helper = HCP_CURRENT_PLAN.read_text(encoding="utf-8")
        self.assertIn('sha: .attributes["commit-sha"]', helper)
        self.assertIn('"plan-only":true', helper)
        self.assertIn('"configuration-version":{data:', helper)
        self.assertIn("json-output-redacted", helper)
        self.assertIn('index("delete")', helper)
        self.assertIn('index("create")', helper)
        self.assertIn(".format_version", helper)
        self.assertIn(".terraform_version", helper)
        self.assertIn("truncated=true", helper)
        self.assertIn("bounded 500-run scan", helper)
        self.assertIn("still in flight", helper)
        self.assertIn("planned_and_saved|applied", helper)
        self.assertIn('attributes["created-at"]', helper)
        self.assertIn('"_created_key"', helper)
        self.assertIn("did not join one-to-one to ingress data", helper)
        self.assertIn('sub("Z$"; ".999999999Z")', helper)
        self.assertIn("NEW_PROVIDER_CREDENTIALS_VERIFIED_AT", helper)
        self.assertIn("terraform/modules", helper)
        self.assertIn("mise.toml", helper)
        self.assertIn('attributes["updated-at"]', helper)
        self.assertIn("workspace updated-at is invalid or in the future", helper)
        self.assertIn("resource_exists=", helper)
        self.assertNotIn('[ "$resource_count" -eq', helper)
        self.assertIn("git --no-optional-locks status --porcelain", helper)
        self.assertIn("candidate run has a malformed created-at timestamp", helper)
        self.assertIn('// error("timestamp does not match RFC3339 UTC")', helper)
        self.assertIn("$epoch <= now", helper)
        self.assertIn('test("^[0-9a-f]{40}$")', helper)
        self.assertIn("pre_plan_errored", helper)
        self.assertIn("cost_estimation_errored", helper)
        self.assertIn("UNSAFE PLAN", helper)
        self.assertIn("could supersede the selected matching run", helper)
        self.assertIn("an ingress-less run could supersede", helper)
        self.assertIn("multiple newest runs for the current relevant tree", helper)
        self.assertIn("the run-list head changed during pagination", helper)
        self.assertIn('git diff --quiet "$sha" HEAD', helper)
        self.assertIn('[ "$status" = policy_soft_failed ]', helper)
        self.assertIn("POLICY INTERVENTION", helper)
        self.assertLess(helper.index("status=$("), helper.index('if [ "$mode" = queue ]'))
        self.assertNotIn('git log -1 --format=%H -- "terraform/$NEW_PROVIDER"', helper)
        self.assertIn(
            "plan_only,plan_and_apply,save_plan,refresh_only,destroy,empty_apply,action_only&",
            helper,
        )
        self.assertIn("UNSAFE RUN", helper)
        self.assertLess(
            helper.index("fresh=$(printf"),
            helper.index('if [ "$fresh" = true ]; then'),
        )
        self.assertIn('(has("complete") | not) or .complete == true', helper)
        self.assertIn(".deferred_changes", helper)
        self.assertIn('test("^1\\\\.[0-9]+$")', helper)
        self.assertIn('(.resource_changes | type) == "array"', helper)

    @unittest.skipUnless(os.name == "posix", "the parser is a POSIX shell script")
    def test_leaf_parser_reads_terraform_json_cloud_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            leaf = Path(directory)
            (leaf / "versions.tf.json").write_text(
                '{"terraform":{"cloud":{"hostname":"app.terraform.io",'
                '"organization":"acme","workspaces":{"name":"gcp"}}}}',
                encoding="utf-8",
            )
            result = subprocess.run(
                ["/bin/sh", str(LEAF_CLOUD), str(leaf), "all"],
                capture_output=True,
                text=True,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("cloud=present", result.stdout)
        self.assertIn("hostname=app.terraform.io", result.stdout)
        self.assertIn("organization=acme", result.stdout)
        self.assertIn("workspaces.name=gcp", result.stdout)

    @unittest.skipUnless(os.name == "posix", "the parser is a POSIX shell script")
    def test_leaf_parser_does_not_invent_a_json_cloud_block(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            leaf = Path(directory)
            (leaf / "main.tf.json").write_text(
                '{"resource":{"example":{"fixture":{"name":"test"}}}}',
                encoding="utf-8",
            )
            result = subprocess.run(
                ["/bin/sh", str(LEAF_CLOUD), str(leaf), "all"],
                capture_output=True,
                text=True,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("cloud=present", result.stdout)

    @unittest.skipUnless(os.name == "posix", "the parser is a POSIX shell script")
    def test_leaf_parser_ignores_terraform_syntax_inside_heredocs(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            leaf = Path(directory)
            (leaf / "versions.tf").write_text(
                '''locals {
  decoy = <<-CONFIG
    terraform { cloud { organization = "spoofed" workspaces { name = "spoofed" } } }
    CONFIG
}
terraform {
  cloud {
    organization = "acme"
    workspaces { name = "gcp" }
  }
}
''',
                encoding="utf-8",
            )
            result = subprocess.run(
                ["/bin/sh", str(LEAF_CLOUD), str(leaf), "all"],
                capture_output=True,
                text=True,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("organization=acme", result.stdout)
        self.assertIn("workspaces.name=gcp", result.stdout)
        self.assertNotIn("spoofed", result.stdout)

    @unittest.skipUnless(os.name == "posix", "the parser is a POSIX shell script")
    def test_leaf_parser_handles_hyphenated_heredoc_delimiters(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            leaf = Path(directory)
            (leaf / "versions.tf").write_text(
                '''locals {
  decoy = <<END-JSON
    terraform { cloud { organization = "spoofed" } }
END-JSON
}
terraform {
  cloud {
    organization = "acme"
    workspaces { name = "gcp" }
  }
}
''',
                encoding="utf-8",
            )
            result = subprocess.run(
                ["/bin/sh", str(LEAF_CLOUD), str(leaf), "all"],
                capture_output=True,
                text=True,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("organization=acme", result.stdout)
        self.assertIn("workspaces.name=gcp", result.stdout)
        self.assertNotIn("spoofed", result.stdout)

    @unittest.skipUnless(os.name == "posix", "the parser is a POSIX shell script")
    def test_leaf_parser_handles_compact_nested_cloud_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            leaf = Path(directory)
            (leaf / "versions.tf").write_text(
                'terraform { cloud { organization = "acme" '
                'workspaces { name = "gcp" } } }\n',
                encoding="utf-8",
            )
            result = subprocess.run(
                ["/bin/sh", str(LEAF_CLOUD), str(leaf), "all"],
                capture_output=True,
                text=True,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("cloud=present", result.stdout)
        self.assertIn("organization=acme", result.stdout)
        self.assertIn("workspaces.name=gcp", result.stdout)

    def test_plan_rejects_malformed_change_action_arrays(self) -> None:
        helper = HCP_CURRENT_PLAN.read_text(encoding="utf-8")
        self.assertIn('(.change.actions | type) == "array"', helper)
        self.assertIn('. == "forget"', helper)
        self.assertIn('select(index("forget"))', helper)
        self.assertIn('[ "$forgets" -ne 0 ]', helper)

    @unittest.skipUnless(os.name == "posix", "the helper uses jq")
    def test_plan_join_preserves_paginated_run_documents(self) -> None:
        helper = HCP_CURRENT_PLAN.read_text(encoding="utf-8")
        join_program = helper.split("candidates=$(jq -scer '\n", 1)[1].split(
            "' \"$pages\"", 1
        )[0]
        page = (
            '{"included":['
            '{"type":"ingress-attributes","id":"ia-1","attributes":'
            '{"commit-sha":"0123456789abcdef0123456789abcdef01234567"}},'
            '{"type":"configuration-versions","id":"cv-1","relationships":'
            '{"ingress-attributes":{"data":{"id":"ia-1"}}}},'
            '{"type":"configuration-versions","id":"cv-cli","relationships":{}}],'
            '"data":[{"id":"run-1","relationships":'
            '{"configuration-version":{"data":{"id":"cv-1"}}}},'
            '{"id":"run-cli","relationships":'
            '{"configuration-version":{"data":{"id":"cv-cli"}}}}]}'
        )
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8") as fixture:
            fixture.write(page)
            fixture.flush()
            result = subprocess.run(
                ["jq", "-scer", join_program, fixture.name],
                capture_output=True,
                text=True,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.count('"id":"run-1"'), 1)
        self.assertIn(
            '"_commit_sha":"0123456789abcdef0123456789abcdef01234567"',
            result.stdout,
        )
        self.assertIn('"id":"run-cli"', result.stdout)
        self.assertIn('"_commit_sha":null', result.stdout)

    def test_inventory_covers_actual_provider_tool_keys(self) -> None:
        inventory = self.steps["new-provider-inventory"]
        self.assertIn("ADDITIONAL_PROVIDER_MISE_TOOLS", inventory)
        self.assertIn("mise config get --file ./mise.toml tools", inventory)
        self.assertIn("infra-skills:provider-cli", inventory)
        self.assertIn("infra-skills:general-tool", inventory)
        self.assertIn(
            "terraform|gh|jq|github:cloudflare/cf-terraforming", inventory
        )
        self.assertIn("($actual - $declared | length) == 0", inventory)

    @unittest.skipUnless(os.name == "posix", "manifest checks are POSIX shell")
    def test_inventory_rejects_an_undeclared_provider_tool(self) -> None:
        inventory = self.steps["new-provider-inventory"]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            (root / "terraform").mkdir()
            (root / "mise.toml").write_text(
                '[tools]\nterraform = "1.14.0"\ngh = "2.80.0"\n'
                'jq = "1.8.1"\n# infra-skills:general-tool node\nnode = "24.0.0"\n'
                '# infra-skills:provider-cli gcloud\ngcloud = "551.0.0"\n',
                encoding="utf-8",
            )
            fake_mise = bin_dir / "mise"
            fake_mise.write_text(
                "#!/bin/sh\n"
                "echo 'terraform = \"1.14.0\"'\n"
                "echo 'gh = \"2.80.0\"'\n"
                "echo 'jq = \"1.8.1\"'\n"
                "echo 'node = \"24.0.0\"'\n"
                "if [ -z \"${OMIT_GCLOUD:-}\" ]; then "
                "echo 'gcloud = \"551.0.0\"'; fi\n",
                encoding="utf-8",
            )
            fake_mise.chmod(0o755)
            env = {
                **self.env,
                "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
                "ADDITIONAL_PROVIDER_NAMES": "[]",
                "ADDITIONAL_PROVIDER_WORKSPACES": "[]",
                "INFRA_REFERENCES": str(LEAF_CLOUD.parent.parent),
            }
            omitted = subprocess.run(
                ["/bin/sh", "-c", literal_check(inventory)],
                cwd=root,
                env={**env, "ADDITIONAL_PROVIDER_MISE_TOOLS": "[]"},
                capture_output=True,
                text=True,
            )
            declared = subprocess.run(
                ["/bin/sh", "-c", literal_check(inventory)],
                cwd=root,
                env={**env, "ADDITIONAL_PROVIDER_MISE_TOOLS": '["gcloud"]'},
                capture_output=True,
                text=True,
            )
            (root / "mise.toml").write_text(
                '[tools]\nterraform = "1.14.0"\ngh = "2.80.0"\n'
                'jq = "1.8.1"\n# infra-skills:general-tool node\nnode = "24.0.0"\n',
                encoding="utf-8",
            )
            before_scaffolding = subprocess.run(
                ["/bin/sh", "-c", literal_check(inventory)],
                cwd=root,
                env={
                    **env,
                    "OMIT_GCLOUD": "1",
                    "ADDITIONAL_PROVIDER_MISE_TOOLS": '["gcloud"]',
                },
                capture_output=True,
                text=True,
            )
        self.assertNotEqual(omitted.returncode, 0)
        self.assertEqual(declared.returncode, 0, declared.stderr)
        self.assertEqual(before_scaffolding.returncode, 0, before_scaffolding.stderr)

    @unittest.skipUnless(os.name == "posix", "manifest checks are POSIX shell")
    def test_inventory_rejects_an_unclassified_non_bootstrap_pin(self) -> None:
        inventory = self.steps["new-provider-inventory"]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            (root / "terraform").mkdir()
            (root / "mise.toml").write_text(
                '[tools]\nterraform = "1.14.0"\ngh = "2.80.0"\n'
                'jq = "1.8.1"\ngcloud = "551.0.0"\n',
                encoding="utf-8",
            )
            fake_mise = bin_dir / "mise"
            fake_mise.write_text(
                "#!/bin/sh\n"
                "sed -n '/^[A-Za-z0-9]/p' mise.toml\n",
                encoding="utf-8",
            )
            fake_mise.chmod(0o755)
            result = subprocess.run(
                ["/bin/sh", "-c", literal_check(inventory)],
                cwd=root,
                env={
                    **self.env,
                    "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
                    "ADDITIONAL_PROVIDER_NAMES": "[]",
                    "ADDITIONAL_PROVIDER_WORKSPACES": "[]",
                    "ADDITIONAL_PROVIDER_MISE_TOOLS": "[]",
                    "INFRA_REFERENCES": str(LEAF_CLOUD.parent.parent),
                },
                capture_output=True,
                text=True,
            )
        self.assertNotEqual(result.returncode, 0)

    def test_provider_preflight_is_activated_by_the_reviewed_entry(self) -> None:
        manifest = STEPS.read_text(encoding="utf-8")
        gcloud = manifest.split("  - tool: gcloud\n", 1)[1].split(
            "  - tool: infra-references\n", 1
        )[0]
        self.assertIn("NEW_PROVIDER_MISE_TOOLS", gcloud)
        self.assertNotIn("test -d terraform/gcp", gcloud)

    @unittest.skipUnless(os.name == "posix", "manifest checks are POSIX shell")
    def test_wif_trust_step_skips_key_based_adoption(self) -> None:
        step = self.steps["new-provider-gcp-wif-trust"]
        when = re.search(r"^    when: >-\n(?P<body>(?:      .*\n)+)", step, re.MULTILINE)
        self.assertIsNotNone(when)
        condition = " ".join(line.strip() for line in when.group("body").splitlines())
        wif = '[{"key":"TFC_GCP_PROVIDER_AUTH","category":"env","sensitive":false}]'
        key = '[{"key":"GOOGLE_CREDENTIALS","category":"env","sensitive":true}]'
        # (provider name, inventory, backend, runs?) — run in an empty directory, so no
        # README decision can trigger (or hide) the step: only the inventory can.
        empty = tempfile.TemporaryDirectory()
        self.addCleanup(empty.cleanup)
        for name, credentials, backend, runs in (
            ("gcp", wif, "hcp", True),
            ("gcp-prod", wif, "hcp", True),      # keyed on the inventory, not the name
            ("gcp", key, "hcp", True),           # key-based adoption: key mode
            ("aws", '[{"key":"AWS_ROLE_ARN","category":"env","sensitive":false}]', "hcp", False),
            ("gcp", "not json", "hcp", True),    # unreadable: run, never silently skip
            ("gcp", "", "hcp", True),
            ("gcp", wif, "object-storage", False),
            ("gcp", '[{"key":"GCP_KEY","category":"terraform","sensitive":true}]', "hcp", False),
        ):
            with self.subTest(name=name, credentials=credentials, backend=backend):
                result = subprocess.run(
                    ["/bin/sh", "-c", condition],
                    cwd=empty.name,
                    env={**self.env, "NEW_PROVIDER": name, "BACKEND": backend, "NEW_PROVIDER_BACKEND": backend,
                         "NEW_PROVIDER_CREDENTIALS": credentials},
                    capture_output=True, text=True,
                )
                self.assertEqual(result.returncode == 0, runs, result.stderr)
        # A locked WIF decision runs the check even over a key-shaped inventory, so a
        # terraform-category google_credentials cannot hide a static key behind it.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ReadmeFixture(root).decisions(
                "| Decision | Choice | Status |\n"
                "| GCP authentication | Workload Identity Federation | locked |\n"
            )
            # Only the decision can trigger here: the inventory holds no Google-family
            # key and neither entry pins gcloud.
            for name, runs in (("gcp", True), ("aws", False)):
                with self.subTest(decision_for=name):
                    result = subprocess.run(
                        ["/bin/sh", "-c", condition],
                        cwd=root,
                        env={**self.env, "NEW_PROVIDER": name, "BACKEND": "hcp",
                             "NEW_PROVIDER_MISE_TOOLS": "[]",
                             "NEW_PROVIDER_CREDENTIALS":
                                 '[{"key":"SOME_TOKEN","category":"terraform",'
                                 '"sensitive":true}]'},
                        capture_output=True, text=True,
                    )
                    self.assertEqual(result.returncode == 0, runs, result.stderr)

    def test_router_and_status_use_the_durable_inventory(self) -> None:
        for path in (CONFIG, STATUS_RUNBOOK):
            with self.subTest(path=path.name):
                self.assertIn("additional_providers", path.read_text(encoding="utf-8"))
        add = ADD.read_text(encoding="utf-8")
        self.assertNotIn("None of steps 2–5 have `steps.yaml` entries", add)
        self.assertIn("shared resume protocol", add)
        self.assertNotIn("Workspace creation remains", add)
        status = STATUS_RUNBOOK.read_text(encoding="utf-8")
        self.assertIn("every Phase 6 step", status)
        self.assertIn("Phase 6 plan contents and durable completion", status)
        self.assertIn("resource-count", status)
        self.assertIn("destroys are\n   zero", status)
        self.assertIn("If that HUMAN trust gate is red", status)
        self.assertIn(
            "terraform/cloudflare terraform/modules README.md mise.toml",
            status,
        )
        router = STATUS.read_text(encoding="utf-8")
        self.assertIn("references/status.md", router)
        self.assertNotIn("Phase 6 plan contents and durable completion", router)

    def test_legacy_config_defaults_only_a_missing_provider_list(self) -> None:
        config = CONFIG.read_text(encoding="utf-8")
        self.assertIn(
            "additional_providers` is absent (legacy config), default it to `[]`",
            config,
        )
        self.assertIn("reject it unless its value is an array", config)
        for marker in (
            "ADDITIONAL_PROVIDER_WORKSPACES",
            "NEW_PROVIDER_MISE_TOOLS",
            "NEW_PROVIDER_MISE_CONFIG_BLOB",
            "NEW_PROVIDER_MISE_LOCK_BLOB",
            "NEW_PROVIDER_FORK_PLANS_DISABLED",
            "NEW_PROVIDER_FORK_PLANS_WORKSPACE_ID",
        ):
            self.assertIn(marker, config)

    def test_hcp_workspace_creation_selects_a_repository_specific_connection(self) -> None:
        hcp = HCP.read_text(encoding="utf-8")
        self.assertNotIn('.data[0].relationships["oauth-tokens"]', hcp)
        self.assertIn('select(.identifier == $repo)', hcp)
        self.assertIn("resolve_vcs_connection", hcp)
        self.assertIn("select(length == 1)", hcp)
        self.assertIn("export the intended OAUTH_TOKEN_ID", hcp)


if __name__ == "__main__":
    unittest.main()
