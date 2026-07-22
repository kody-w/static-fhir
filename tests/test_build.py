from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import math
import re
import subprocess
import sys
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("static_build", ROOT / "build.py")
assert SPEC and SPEC.loader
build = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(build)

RESOURCE_TYPES = (
    "Patient",
    "Practitioner",
    "Organization",
    "Appointment",
    "Claim",
    "Coverage",
)
GUID = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-5[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
)
EXPLICIT_UTC = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{3})?(?:Z|[+-]\d{2}:\d{2})$"
)


class BuildTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.source = build.load_source()
        cls.bundles = {
            resource_type: json.loads(
                (ROOT / "site" / "fhir" / f"{resource_type}.json").read_text(
                    encoding="utf-8"
                )
            )
            for resource_type in RESOURCE_TYPES
        }
        cls.resources = {
            resource_type: [entry["resource"] for entry in bundle["entry"]]
            for resource_type, bundle in cls.bundles.items()
        }

    def test_two_builds_are_byte_identical(self) -> None:
        source = build.load_source()
        first = build.build_outputs(source)
        second = build.build_outputs(source)
        self.assertEqual(first, second)
        for payload in first.values():
            self.assertTrue(payload.endswith(b"\n"))

    def test_check_matches_every_committed_output(self) -> None:
        result = subprocess.run(
            [sys.executable, "build.py", "--check"],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        expected = len(build.build_outputs(build.load_source()))
        self.assertIn(
            f"verified {expected} deterministic generated files", result.stdout
        )

    def test_collection_counts_derive_from_source(self) -> None:
        expected = {
            "Patient": len(self.source["patients"]),
            "Practitioner": len(self.source["practitioners"]),
            "Organization": len(self.source["organizations"]),
            "Appointment": len(self.source["appointments"]),
            "Claim": len(self.source["claims"]),
            "Coverage": len(self.source["patients"]),
        }
        for resource_type, bundle in self.bundles.items():
            self.assertEqual(bundle["total"], expected[resource_type], resource_type)
            self.assertEqual(
                len(bundle["entry"]), expected[resource_type], resource_type
            )
        registry = json.loads((ROOT / "registry.json").read_text(encoding="utf-8"))
        self.assertEqual(registry["counts"], expected)
        for entry in registry["files"]:
            payload = (ROOT / entry["path"]).read_bytes()
            self.assertEqual(entry["bytes"], len(payload))
            self.assertEqual(entry["sha256"], hashlib.sha256(payload).hexdigest())

    def test_bundles_are_valid_searchsets(self) -> None:
        for resource_type, bundle in self.bundles.items():
            self.assertEqual(bundle["resourceType"], "Bundle")
            self.assertEqual(bundle["type"], "searchset")
            self.assertEqual(bundle["total"], len(bundle["entry"]))
            self.assertRegex(bundle["meta"]["lastUpdated"], EXPLICIT_UTC)
            for entry in bundle["entry"]:
                resource = entry["resource"]
                self.assertEqual(resource["resourceType"], resource_type)
                self.assertTrue(
                    entry["fullUrl"].endswith(f"{resource_type}/{resource['id']}")
                )
                self.assertRegex(resource["meta"]["lastUpdated"], EXPLICIT_UTC)

    def test_every_id_is_rederivable_uuid5(self) -> None:
        namespace = uuid.UUID(self.source["namespace"])
        entity_names = {
            "Patient": "patient",
            "Practitioner": "practitioner",
            "Organization": "organization",
            "Appointment": "appointment",
            "Claim": "claim",
            "Coverage": "coverage",
        }
        seen: set[str] = set()
        for resource_type, records in self.resources.items():
            for index, record in enumerate(records):
                expected = str(
                    uuid.uuid5(
                        namespace, f"static-fhir/{entity_names[resource_type]}/{index}"
                    )
                )
                self.assertEqual(record["id"], expected)
                self.assertRegex(record["id"], GUID)
                self.assertNotIn(record["id"], seen)
                seen.add(record["id"])

    def test_all_committed_outputs_parse_as_json(self) -> None:
        paths = list((ROOT / "site").rglob("*.json")) + [ROOT / "registry.json"]
        self.assertGreaterEqual(len(paths), len(RESOURCE_TYPES) + 2)
        for path in paths:
            json.loads(path.read_text(encoding="utf-8"))

    def test_cross_references_resolve_within_dataset(self) -> None:
        ids = {
            resource_type: {record["id"] for record in records}
            for resource_type, records in self.resources.items()
        }

        def resolve(reference: str) -> None:
            resource_type, _, resource_id = reference.partition("/")
            self.assertIn(resource_type, ids, reference)
            self.assertIn(resource_id, ids[resource_type], reference)

        for appointment in self.resources["Appointment"]:
            for participant in appointment["participant"]:
                resolve(participant["actor"]["reference"])
        for claim in self.resources["Claim"]:
            resolve(claim["patient"]["reference"])
            resolve(claim["provider"]["reference"])
            resolve(claim["insurer"]["reference"])
            for insurance in claim["insurance"]:
                resolve(insurance["coverage"]["reference"])
            for info in claim.get("supportingInfo", ()):
                if "valueReference" in info:
                    resolve(info["valueReference"]["reference"])
        for coverage in self.resources["Coverage"]:
            resolve(coverage["beneficiary"]["reference"])
            resolve(coverage["subscriber"]["reference"])
            for payor in coverage["payor"]:
                resolve(payor["reference"])
        for patient in self.resources["Patient"]:
            resolve(patient["managingOrganization"]["reference"])

    def test_status_codes_come_from_r4_value_sets(self) -> None:
        appointment_statuses = {
            "proposed",
            "pending",
            "booked",
            "arrived",
            "fulfilled",
            "cancelled",
            "noshow",
            "entered-in-error",
            "checked-in",
            "waitlist",
        }
        fm_statuses = {"active", "cancelled", "draft", "entered-in-error"}
        participant_statuses = {"accepted", "declined", "tentative", "needs-action"}
        for appointment in self.resources["Appointment"]:
            self.assertIn(appointment["status"], appointment_statuses)
            for participant in appointment["participant"]:
                self.assertIn(participant["status"], participant_statuses)
        for claim in self.resources["Claim"]:
            self.assertIn(claim["status"], fm_statuses)
            self.assertIn(
                claim["use"], {"claim", "preauthorization", "predetermination"}
            )
        for coverage in self.resources["Coverage"]:
            self.assertIn(coverage["status"], fm_statuses)
        for patient in self.resources["Patient"]:
            self.assertIn(patient["gender"], {"male", "female", "other", "unknown"})
            self.assertRegex(patient["birthDate"], r"^\d{4}-\d{2}-\d{2}$")

    def test_appointment_status_mix_matches_source(self) -> None:
        for status in ("booked", "fulfilled", "cancelled"):
            self.assertEqual(
                sum(
                    1
                    for appointment in self.resources["Appointment"]
                    if appointment["status"] == status
                ),
                sum(1 for row in self.source["appointments"] if row[2] == status),
            )

    def test_denied_preauthorization_claim_links_the_deferred_appointment(self) -> None:
        expected_denied = sum(
            1
            for row in self.source["claims"]
            if row[1] == "cancelled" and row[2] == "preauthorization"
        )
        self.assertGreaterEqual(expected_denied, 1)
        denied = [
            claim
            for claim in self.resources["Claim"]
            if any(
                extension.get("valueCode") == "denied"
                for extension in claim.get("extension", ())
            )
        ]
        self.assertEqual(len(denied), expected_denied)
        appointment_ids = {
            appointment["id"]: appointment
            for appointment in self.resources["Appointment"]
        }
        for claim in denied:
            self.assertEqual(claim["status"], "cancelled")
            self.assertEqual(claim["use"], "preauthorization")
            references = [
                info["valueReference"]["reference"]
                for info in claim["supportingInfo"]
                if "valueReference" in info
            ]
            self.assertEqual(len(references), 1)
            appointment = appointment_ids[references[0].partition("/")[2]]
            self.assertEqual(appointment["status"], "cancelled")
            self.assertIn("prior authorization", appointment["description"])

    def test_fixture_uses_reserved_synthetic_contact_data(self) -> None:
        phone = re.compile(r"^\+1-\d{3}-555-01\d{2}$")
        for records in self.resources.values():
            for record in records:
                for telecom in record.get("telecom", ()):
                    if telecom["system"] == "phone":
                        self.assertRegex(telecom["value"], phone)
                    if telecom["system"] == "email":
                        self.assertTrue(telecom["value"].endswith(".example"))

    def test_claim_money_is_consistent(self) -> None:
        for index, claim in enumerate(self.resources["Claim"]):
            cents = self.source["claims"][index][5]
            self.assertEqual(claim["total"]["value"], round(cents / 100, 2))
            self.assertEqual(claim["total"]["currency"], "USD")
            self.assertEqual(claim["item"][0]["net"], claim["total"])

    def test_invalid_source_is_rejected_before_output_construction(self) -> None:
        mutations = [
            lambda source: source["appointments"][0].__setitem__(0, 999),
            lambda source: source["appointments"][0].__setitem__(2, "maybe"),
            lambda source: source["claims"][0].__setitem__(1, "approved"),
            lambda source: source["claims"][0].__setitem__(5, -5),
            lambda source: source["patients"][0].__setitem__(2, "unspecified"),
            lambda source: source["organizations"][0].__setitem__(0, "Other Clinic"),
            lambda source: source["tenant"].__setitem__("name", "Someone Else"),
            lambda source: source.__setitem__("namespace", "not-a-uuid"),
            lambda source: source["patients"][0].__setitem__(0, math.nan),
            lambda source: source["claims"][0].__setitem__(6, 99),
        ]
        pristine = build.load_source()
        for mutate in mutations:
            source = copy.deepcopy(pristine)
            mutate(source)
            with self.subTest(source=source):
                with self.assertRaises(build.BuildError):
                    build.build_outputs(source)


if __name__ == "__main__":
    unittest.main()
