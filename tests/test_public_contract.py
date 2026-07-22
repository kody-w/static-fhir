from __future__ import annotations

import json
import re
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"

ACTION_PINS = {
    "actions/checkout": (
        "3d3c42e5aac5ba805825da76410c181273ba90b1",
        "v7.0.1",
    ),
    "actions/setup-python": (
        "5fda3b95a4ea91299a34e894583c3862153e4b97",
        "v7.0.0",
    ),
    "actions/configure-pages": (
        "45bfe0192ca1faeb007ade9deae92b16b8254a0d",
        "v6.0.0",
    ),
    "actions/upload-pages-artifact": (
        "fc324d3547104276b827a68afc52ff2a11cc49c9",
        "v5.0.0",
    ),
    "actions/deploy-pages": (
        "cd2ce8fcbc39b97be8ca5fce6e763baed58fa128",
        "v5.0.0",
    ),
}


def run_blocks(workflow: str) -> list[str]:
    lines = workflow.splitlines()
    blocks: list[str] = []
    index = 0
    while index < len(lines):
        match = re.match(r"^(\s*)run:\s*\|\s*$", lines[index])
        if not match:
            index += 1
            continue
        indentation = len(match.group(1))
        index += 1
        block: list[str] = []
        while index < len(lines):
            line = lines[index]
            if line.strip() and len(line) - len(line.lstrip()) <= indentation:
                break
            block.append(line)
            index += 1
        blocks.append("\n".join(block))
    return blocks


class WorkflowContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.ci = (WORKFLOWS / "ci.yml").read_text(encoding="utf-8")
        cls.pages = (WORKFLOWS / "pages.yml").read_text(encoding="utf-8")
        cls.write = (WORKFLOWS / "write-api.yml").read_text(encoding="utf-8")

    def test_every_external_action_is_current_and_immutable(self) -> None:
        combined = "\n".join((self.ci, self.pages, self.write))
        matches = re.findall(
            r"uses:\s+([^@\s]+)@([0-9a-f]{40})\s+#\s+(v[0-9.]+)",
            combined,
        )
        self.assertGreaterEqual(len(matches), 8)
        for action, sha, version in matches:
            self.assertIn(action, ACTION_PINS)
            self.assertEqual((sha, version), ACTION_PINS[action])
        self.assertNotRegex(combined, r"uses:\s+[^@\s]+@v\d")

    def test_untrusted_values_are_only_interpolated_into_environment(self) -> None:
        self.assertIn("ISSUE_TITLE: ${{ github.event.issue.title }}", self.write)
        self.assertIn(
            "WRITE_RECEIPT: ${{ steps.write.outputs.receipt }}", self.write
        )
        for block in run_blocks(self.write):
            self.assertNotIn("${{", block)
        self.assertIn('printf \'%s\' "$ISSUE_TITLE"', self.write)
        self.assertIn('json.loads(os.environ["WRITE_RECEIPT"])', self.write)

    def test_write_gate_and_actor_authorization_precede_checkout(self) -> None:
        self.assertIn("types: [labeled]", self.write)
        self.assertIn("github.event.label.name == 'write-approved'", self.write)
        self.assertIn("github.event.issue.state == 'open'", self.write)
        self.assertIn("startsWith(github.event.issue.title, '[FHIR]')", self.write)
        self.assertIn("admin|maintain|write", self.write)
        authorize_section = self.write.split("  process:", 1)[0]
        self.assertIn("GH_REPO: ${{ github.repository }}", authorize_section)
        self.assertLess(
            authorize_section.index("GH_REPO: ${{ github.repository }}"),
            authorize_section.index('gh issue comment "$ISSUE_NUMBER"'),
        )
        self.assertLess(
            self.write.index("Verify labeling actor can write"),
            self.write.index("Check out main"),
        )
        self.assertLess(
            self.write.index("needs: authorize"),
            self.write.index("Check out main"),
        )

    def test_write_queue_refresh_exact_push_replay_and_deploy_wait(self) -> None:
        self.assertIn("queue: max", self.write)
        self.assertIn("cancel-in-progress: false", self.write)
        self.assertLess(
            self.write.index("Refresh from origin/main"),
            self.write.index("Process approved write command"),
        )
        self.assertNotIn("git pull", self.write)
        self.assertIn("unexpected repository state", self.write)
        self.assertIn("git diff --check", self.write)
        self.assertIn("HEAD:refs/heads/main", self.write)
        self.assertIn('test "$WRITE_REPLAY" = "true"', self.write)
        self.assertIn("noop=true", self.write)
        self.assertIn("expected_sha=$deploy_sha", self.write)
        self.assertIn('gh run watch "$run_id" --exit-status', self.write)
        self.assertIn("stage-specific failure", self.write)
        self.assertIn("No commit was confirmed", self.write)
        self.assertIn("not confirmed live", self.write)

    def test_pages_has_serial_non_canceling_least_privilege_deploy(self) -> None:
        self.assertIn("group: pages-${{ github.repository }}", self.pages)
        self.assertIn("queue: max", self.pages)
        self.assertIn("cancel-in-progress: false", self.pages)
        self.assertRegex(self.pages, r"(?m)^permissions: \{\}$")
        verify_section, deploy_section = self.pages.split("  deploy:", 1)
        self.assertIn("contents: read", verify_section)
        self.assertNotIn("id-token: write", verify_section)
        self.assertIn("pages: write", deploy_section)
        self.assertIn("id-token: write", deploy_section)
        self.assertIn("contents: read", deploy_section)
        self.assertIn('actual_sha="$(git rev-parse HEAD)"', self.pages)
        self.assertIn("required: true", self.pages)
        self.assertIn("Refuse stale Pages publication", self.pages)
        self.assertIn(
            'current_main="$(git rev-parse refs/remotes/origin/main)"',
            self.pages,
        )
        self.assertIn('test "$current_main" = "$EXPECTED_SHA"', self.pages)
        self.assertIn('test "$DISPATCHED_SHA" = "$EXPECTED_SHA"', self.pages)
        self.assertIn("python3 build.py --check", self.pages)


class PublicContractTests(unittest.TestCase):
    def test_docs_are_explicit_about_static_behavior_and_public_issue_risk(self) -> None:
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        api = (ROOT / "API.md").read_text(encoding="utf-8")
        combined = readme + "\n" + api
        for phrase in (
            "not a dynamic FHIR REST server",
            "does not negotiate `application/fhir+json`",
            "Public Issues warning",
            "never include PHI",
            "distributed under MIT",
            "`write-approved`",
            "`cacheBustedResource`",
            "ClaimResponse",
        ):
            self.assertIn(phrase, combined)
        self.assertNotIn("Near-real-time CRUD", combined)

    def test_landing_has_visible_links_focus_and_noscript_fallback(self) -> None:
        page = (ROOT / "site" / "index.html").read_text(encoding="utf-8")
        self.assertIn("text-decoration: underline", page)
        self.assertIn("a:focus-visible", page)
        self.assertIn("<noscript>", page)
        self.assertIn("registry.extensions.counts", page)
        for resource_type in (
            "Patient",
            "Practitioner",
            "Organization",
            "Appointment",
            "Claim",
            "ClaimResponse",
            "Coverage",
        ):
            self.assertIn(f"./fhir/{resource_type}.json", page)
        self.assertIn("never PHI", page)

    def test_published_schemas_close_objects_at_every_command_level(self) -> None:
        schema_root = ROOT / "site" / "schemas"
        command = json.loads(
            (schema_root / "fhir-write-1.0.schema.json").read_text(
                encoding="utf-8"
            )
        )
        for branch in command["oneOf"]:
            self.assertFalse(branch["additionalProperties"])
            self.assertFalse(
                branch["properties"]["record"]["additionalProperties"]
            )
        for name in (
            "fhir-write-receipt-1.0.schema.json",
            "fhir-write-rejection-1.0.schema.json",
        ):
            schema = json.loads((schema_root / name).read_text(encoding="utf-8"))
            self.assertFalse(schema["additionalProperties"])

    def test_every_documented_json_fence_parses_and_uses_valid_uuid_examples(self) -> None:
        payloads = []
        for path in (ROOT / "README.md", ROOT / "API.md"):
            lines = path.read_text(encoding="utf-8").splitlines()
            index = 0
            while index < len(lines):
                if "```json" not in lines[index]:
                    index += 1
                    continue
                self.assertEqual(lines[index], "```json", f"{path}:{index + 1}")
                closing = index + 1
                while closing < len(lines) and lines[closing] != "```":
                    self.assertNotIn("```", lines[closing], f"{path}:{closing + 1}")
                    closing += 1
                self.assertLess(closing, len(lines), f"unclosed fence in {path}")
                payloads.append(
                    json.loads("\n".join(lines[index + 1 : closing]))
                )
                index = closing + 1
        self.assertGreaterEqual(len(payloads), 3)

        def verify_ids(value):
            if isinstance(value, dict):
                for key, child in value.items():
                    if key == "id":
                        parsed = uuid.UUID(child)
                        self.assertEqual(str(parsed), child)
                        self.assertEqual(parsed.version, 5)
                    verify_ids(child)
            elif isinstance(value, list):
                for child in value:
                    verify_ids(child)

        for payload in payloads:
            verify_ids(payload)


if __name__ == "__main__":
    unittest.main()
