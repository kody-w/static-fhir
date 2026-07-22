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
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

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
    "ClaimResponse",
    "Coverage",
)
GUID = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-5[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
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
        first = build.build_outputs(build.load_source())
        second = build.build_outputs(build.load_source())
        self.assertEqual(first, second)
        for path, payload in first.items():
            if path.name == ".nojekyll":
                self.assertEqual(payload, b"")
            elif path.suffix == ".json" or build.FHIR_ROOT in path.parents:
                self.assertTrue(payload.endswith(b"\n"), path)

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
            "ClaimResponse": sum(
                row["adjudication"] == "denied" for row in self.source["claims"]
            ),
            "Coverage": len(self.source["patients"]),
        }
        for resource_type, bundle in self.bundles.items():
            self.assertEqual(bundle["total"], expected[resource_type])
            self.assertEqual(len(bundle["entry"]), expected[resource_type])
        registry = json.loads((ROOT / "registry.json").read_text(encoding="utf-8"))
        self.assertEqual(registry["extensions"]["counts"], expected)

    def test_registry_uses_exact_shared_closed_core(self) -> None:
        root_payload = (ROOT / "registry.json").read_bytes()
        self.assertEqual(root_payload, (ROOT / "site" / "registry.json").read_bytes())
        registry = json.loads(root_payload)
        self.assertEqual(set(registry), build.REGISTRY_ROOT_FIELDS)
        self.assertEqual(registry["schema"], "static-simulator-registry/1.0")
        self.assertEqual(registry["profile"], "static-fhir/1.0")
        self.assertEqual(registry["revision"], build.source_revision(self.source))
        self.assertRegex(registry["revision"], r"^sha256:[0-9a-f]{64}$")
        self.assertEqual(set(registry["license"]), {"spdx", "path"})
        self.assertEqual(registry["license"], {"spdx": "MIT", "path": "LICENSE"})
        self.assertEqual(
            set(registry["bases"]), {"repository", "pages", "raw", "api"}
        )
        self.assertEqual(registry["bases"]["api"], build.FHIR_BASE)
        self.assertEqual(
            set(registry["mediaTypes"]),
            {"semanticJson", "pagesJson", "rawJson", "semanticSchema"},
        )
        self.assertEqual(registry["mediaTypes"]["semanticJson"], build.SEMANTIC_JSON)
        self.assertEqual(registry["mediaTypes"]["pagesJson"], build.PAGES_JSON)
        self.assertEqual(registry["mediaTypes"]["rawJson"], build.RAW_JSON)
        self.assertEqual(
            registry["mediaTypes"]["semanticSchema"], build.SEMANTIC_SCHEMA
        )
        for entry in registry["files"]:
            self.assertEqual(set(entry), build.REGISTRY_FILE_FIELDS)
        for entry in registry["contracts"]:
            self.assertEqual(set(entry), build.REGISTRY_CONTRACT_FIELDS)
        for entry in registry["joins"]:
            self.assertEqual(set(entry), build.REGISTRY_JOIN_FIELDS)

    def test_registry_inventory_has_every_artifact_schema_and_contract(self) -> None:
        outputs = build.build_outputs(build.load_source())
        registry = json.loads(outputs[ROOT / "registry.json"])
        expected_paths = {
            path.relative_to(build.SITE_ROOT).as_posix()
            for path in outputs
            if build.SITE_ROOT in path.parents
            and path not in (
                build.SITE_ROOT / "registry.json",
                build.SITE_ROOT / ".nojekyll",
            )
            and (
                build.FHIR_ROOT in path.parents
                or build.SCHEMA_ROOT in path.parents
            )
        }
        entries = {entry["path"]: entry for entry in registry["files"]}
        self.assertEqual(set(entries), expected_paths)
        self.assertNotIn("registry.json", entries)
        for path, entry in entries.items():
            self.assertEqual(entry["sourcePath"], f"site/{path}")
            payload = (ROOT / entry["sourcePath"]).read_bytes()
            self.assertEqual(entry["bytes"], len(payload))
            self.assertEqual(entry["sha256"], hashlib.sha256(payload).hexdigest())
            self.assertEqual(
                entry["pagesMediaType"],
                (
                    build.PAGES_JSON
                    if Path(path).suffix == ".json"
                    else "application/octet-stream"
                ),
            )
            self.assertEqual(entry["rawMediaType"], build.RAW_JSON)
            self.assertEqual(entry["pagesUrl"], f"{build.PAGES_BASE}{path}")
            self.assertEqual(entry["rawUrl"], f"{build.RAW_BASE}site/{path}")
            if path.startswith("schemas/"):
                self.assertEqual(entry["semanticMediaType"], build.SEMANTIC_SCHEMA)
            else:
                self.assertEqual(entry["semanticMediaType"], build.SEMANTIC_JSON)
        contract_paths = {entry["path"] for entry in registry["contracts"]}
        self.assertEqual(
            contract_paths,
            {
                "fhir/metadata.json",
                "schemas/fhir-write-1.0.schema.json",
                "schemas/fhir-write-receipt-1.0.schema.json",
                "schemas/fhir-write-rejection-1.0.schema.json",
                "schemas/static-simulator-registry-1.0.schema.json",
            },
        )
        for contract in registry["contracts"]:
            self.assertEqual(contract["sha256"], entries[contract["path"]]["sha256"])

    def test_registry_schema_is_closed_at_every_shared_core_level(self) -> None:
        schema = json.loads(
            (
                ROOT
                / "site"
                / "schemas"
                / "static-simulator-registry-1.0.schema.json"
            ).read_text(encoding="utf-8")
        )
        self.assertFalse(schema["additionalProperties"])
        properties = schema["properties"]
        for name in ("license", "bases", "mediaTypes"):
            self.assertFalse(properties[name]["additionalProperties"])
        self.assertFalse(
            properties["files"]["items"]["additionalProperties"]
        )
        self.assertFalse(
            properties["contracts"]["items"]["additionalProperties"]
        )
        self.assertFalse(
            properties["joins"]["items"]["additionalProperties"]
        )
        self.assertEqual(set(schema["required"]), build.REGISTRY_ROOT_FIELDS)

    def test_standard_identity_fullurls_and_references_have_read_mirrors(self) -> None:
        self.assertEqual((ROOT / "site" / ".nojekyll").read_bytes(), b"")
        references: set[str] = set()
        for resource_type, bundle in self.bundles.items():
            self.assertEqual(
                bundle["link"][0]["url"], f"{build.FHIR_BASE}{resource_type}.json"
            )
            for entry in bundle["entry"]:
                resource = entry["resource"]
                identity = f"{build.FHIR_BASE}{resource_type}/{resource['id']}"
                self.assertEqual(entry["fullUrl"], identity)
                self.assertFalse(entry["fullUrl"].endswith(".json"))
                extensionless = (
                    ROOT / "site" / "fhir" / resource_type / resource["id"]
                )
                json_mirror = extensionless.with_name(extensionless.name + ".json")
                self.assertEqual(extensionless.read_bytes(), json_mirror.read_bytes())
                self.assertEqual(
                    json.loads(extensionless.read_text(encoding="utf-8")), resource
                )
        for appointment in self.resources["Appointment"]:
            references.update(
                participant["actor"]["reference"]
                for participant in appointment["participant"]
            )
        for claim in self.resources["Claim"]:
            references.update(
                (
                    claim["patient"]["reference"],
                    claim["provider"]["reference"],
                    claim["insurer"]["reference"],
                )
            )
            references.update(
                insurance["coverage"]["reference"]
                for insurance in claim["insurance"]
            )
            references.update(
                info["valueReference"]["reference"]
                for info in claim.get("supportingInfo", ())
                if "valueReference" in info
            )
        for response in self.resources["ClaimResponse"]:
            references.update(
                (
                    response["patient"]["reference"],
                    response["insurer"]["reference"],
                    response["request"]["reference"],
                )
            )
        for coverage in self.resources["Coverage"]:
            references.update(
                (
                    coverage["beneficiary"]["reference"],
                    coverage["subscriber"]["reference"],
                    *(payor["reference"] for payor in coverage["payor"]),
                )
            )
        for patient in self.resources["Patient"]:
            references.add(patient["managingOrganization"]["reference"])
        for reference in references:
            self.assertRegex(reference, r"^[A-Za-z]+/[0-9a-f-]{36}$")
            self.assertTrue((ROOT / "site" / "fhir" / reference).is_file())
            self.assertTrue(
                (ROOT / "site" / "fhir" / f"{reference}.json").is_file()
            )

    def test_namespace_and_golden_ids_are_pinned_and_reorder_stable(self) -> None:
        self.assertEqual(self.source["namespace"], build.RELEASED_NAMESPACE)
        by_key = {
            resource_type: {
                record["identifier"][0]["value"]: record for record in records
            }
            for resource_type, records in self.resources.items()
        }
        for (resource_type, source_key), (
            expected_id,
            expected_business,
        ) in build.GOLDEN_IDENTITIES.items():
            resource = by_key[resource_type][source_key]
            self.assertEqual(resource["id"], expected_id)
            self.assertIn(
                expected_business,
                {identifier["value"] for identifier in resource["identifier"]},
            )
        reordered = copy.deepcopy(self.source)
        for field in (
            "organizations",
            "practitioners",
            "patients",
            "appointments",
            "claims",
        ):
            reordered[field].reverse()
        self.assertEqual(
            build.build_outputs(self.source),
            build.build_outputs(reordered),
        )

    def test_metadata_dates_are_bounded_by_creation_and_epoch(self) -> None:
        epoch = build.parse_utc(self.source["epoch"])
        for resource_type, records in self.resources.items():
            for resource in records:
                updated = build.parse_utc(resource["meta"]["lastUpdated"])
                self.assertLessEqual(updated, epoch, resource_type)
                if "created" in resource:
                    self.assertLessEqual(
                        build.parse_utc(resource["created"]),
                        updated,
                        resource_type,
                    )
        capability = json.loads(
            (ROOT / "site" / "fhir" / "metadata.json").read_text(encoding="utf-8")
        )
        self.assertLessEqual(
            build.parse_utc(capability["meta"]["lastUpdated"]), epoch
        )

    def test_claim_and_preauthorization_dates_are_coherent(self) -> None:
        claims = {claim["id"]: claim for claim in self.resources["Claim"]}
        for claim in claims.values():
            created = build.parse_utc(claim["created"])
            serviced = datetime.fromisoformat(
                claim["item"][0]["servicedDate"]
            ).replace(tzinfo=timezone.utc)
            if claim["use"] == "preauthorization":
                self.assertLessEqual(created, serviced)
            else:
                self.assertGreaterEqual(created, serviced)
        for response in self.resources["ClaimResponse"]:
            claim_id = response["request"]["reference"].split("/")[1]
            self.assertGreaterEqual(
                build.parse_utc(response["created"]),
                build.parse_utc(claims[claim_id]["created"]),
            )

    def test_denial_has_coded_claim_response_reason(self) -> None:
        self.assertTrue(self.resources["ClaimResponse"])
        claims = {claim["id"]: claim for claim in self.resources["Claim"]}
        for response in self.resources["ClaimResponse"]:
            claim = claims[response["request"]["reference"].split("/")[1]]
            self.assertEqual(claim["status"], "active")
            self.assertNotIn("extension", claim)
            adjudications = response["item"][0]["adjudication"]
            reason_codes = {
                (coding["system"], coding["code"])
                for adjudication in adjudications
                for coding in adjudication.get("reason", {}).get("coding", ())
            }
            self.assertIn(
                (
                    "http://terminology.hl7.org/CodeSystem/adjudication-reason",
                    "ar001",
                ),
                reason_codes,
            )

    def test_lpn_uses_valid_nucc_terminology(self) -> None:
        lpn_records = [
            record
            for record in self.resources["Practitioner"]
            if record["qualification"][0]["code"]["text"]
            == "Licensed Practical Nurse"
        ]
        self.assertTrue(lpn_records)
        for record in lpn_records:
            coding = record["qualification"][0]["code"]["coding"][0]
            self.assertEqual(coding["system"], "http://nucc.org/provider-taxonomy")
            self.assertEqual(coding["code"], "164W00000X")
            self.assertNotEqual(
                coding["system"],
                "http://terminology.hl7.org/CodeSystem/v2-0360",
            )

    def test_d365_joins_use_stable_uuid_identifiers(self) -> None:
        registry = json.loads((ROOT / "registry.json").read_text(encoding="utf-8"))
        joins = {join["name"]: join for join in registry["joins"]}
        self.assertEqual(
            joins["riverbend-d365-accountid"]["targetField"], "accountid"
        )
        self.assertEqual(
            joins["riverbend-d365-accountid"]["targetUrl"],
            f"{build.D365_API_BASE}accounts.json",
        )
        self.assertEqual(
            joins["aster-lane-d365-systemuserid"]["targetField"], "systemuserid"
        )
        self.assertEqual(
            joins["aster-lane-d365-systemuserid"]["targetUrl"],
            f"{build.D365_API_BASE}systemusers.json",
        )
        organizations = {
            record["identifier"][0]["value"]: record
            for record in self.resources["Organization"]
        }
        for key, identifier in build.D365_ACCOUNT_IDS.items():
            self.assertIn(
                (build.D365_ACCOUNT_SYSTEM, identifier),
                {
                    (item["system"], item["value"])
                    for item in organizations[key]["identifier"]
                },
            )
        practitioners = {
            record["identifier"][0]["value"]: record
            for record in self.resources["Practitioner"]
        }
        for key, identifier in build.D365_SYSTEMUSER_IDS.items():
            self.assertIn(
                (build.D365_USER_SYSTEM, identifier),
                {
                    (item["system"], item["value"])
                    for item in practitioners[key]["identifier"]
                },
            )

    def test_capability_statement_is_static_and_truthful(self) -> None:
        json_payload = (ROOT / "site" / "fhir" / "metadata.json").read_bytes()
        self.assertEqual(
            json_payload, (ROOT / "site" / "fhir" / "metadata").read_bytes()
        )
        capability = json.loads(json_payload)
        self.assertEqual(capability["url"], f"{build.FHIR_BASE}metadata")
        self.assertEqual(capability["fhirVersion"], "4.0.1")
        documentation = json.dumps(capability).lower()
        self.assertIn("no dynamic search", documentation)
        self.assertIn("content negotiation", documentation)
        for resource in capability["rest"][0]["resource"]:
            self.assertEqual(resource["interaction"][0]["code"], "read")
            self.assertNotIn("searchParam", resource)

    def test_fixture_uses_reserved_synthetic_contact_data(self) -> None:
        phone = re.compile(r"^\+1-\d{3}-555-01\d{2}$")
        for records in self.resources.values():
            for record in records:
                for telecom in record.get("telecom", ()):
                    if telecom["system"] == "phone":
                        self.assertRegex(telecom["value"], phone)
                    if telecom["system"] == "email":
                        self.assertTrue(telecom["value"].endswith(".example"))
                self.assertEqual(record["meta"]["security"][0]["code"], "HTEST")

    def test_all_generated_json_content_parses_strictly(self) -> None:
        outputs = build.build_outputs(build.load_source())
        for path, payload in outputs.items():
            if path.name == ".nojekyll":
                continue
            if path.suffix == ".json" or build.FHIR_ROOT in path.parents:
                build.strict_json_loads(payload.decode("utf-8"), str(path))

    def test_recursive_stale_managed_artifact_is_reported(self) -> None:
        outputs = build.build_outputs(build.load_source())
        stale = (
            ROOT / "site" / "fhir" / "Patient" / "nested" / "stale"
        ).resolve()
        with mock.patch.object(
            build,
            "generated_managed_paths",
            return_value={
                *(
                    path.resolve()
                    for path in outputs
                    if path in (
                        ROOT / "registry.json",
                        ROOT / "site" / "registry.json",
                    )
                    or build.FHIR_ROOT in path.parents
                    or build.SCHEMA_ROOT in path.parents
                ),
                stale,
            },
        ):
            self.assertIn(
                "stale: site/fhir/Patient/nested/stale",
                build.check_outputs(outputs),
            )

    def test_malformed_membership_extreme_epoch_and_namespace_are_builderrors(self) -> None:
        mutations = [
            lambda source: source.__setitem__("extra", True),
            lambda source: source["practitioners"][0].__setitem__(
                "qualification", []
            ),
            lambda source: source["patients"][0].__setitem__("payer", {}),
            lambda source: source["appointments"][0].__setitem__("patient", []),
            lambda source: source["claims"][0].__setitem__("appointment", {}),
            lambda source: source["claims"][0].__setitem__("amountCents", math.nan),
            lambda source: source.__setitem__(
                "epoch", "0001-01-01T00:00:00.000Z"
            ),
            lambda source: source.__setitem__(
                "epoch", "9999-12-31T23:59:59.999Z"
            ),
            lambda source: source.__setitem__(
                "namespace", "00000000-0000-0000-0000-000000000000"
            ),
        ]
        for mutate in mutations:
            source = copy.deepcopy(self.source)
            mutate(source)
            with self.subTest(source=source):
                with self.assertRaises(build.BuildError):
                    build.build_outputs(source)


if __name__ == "__main__":
    unittest.main()
