#!/usr/bin/env python3
"""Build deterministic, synthetic FHIR R4-subset fixtures with Python stdlib."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
SOURCE_PATH = ROOT / "data" / "source.json"
SITE_ROOT = ROOT / "site"
FHIR_ROOT = SITE_ROOT / "fhir"
SCHEMA_ROOT = SITE_ROOT / "schemas"

REPO_SLUG = "static-fhir"
REPOSITORY = "kody-w/static-fhir"
REPOSITORY_URL = f"https://github.com/{REPOSITORY}"
TENANT_NAME = "Riverbend Medical Group"
TENANT_BASE_URL = "https://fhir.riverbendmedical.example"
PAGES_BASE = "https://kody-w.github.io/static-fhir/"
RAW_BASE = "https://raw.githubusercontent.com/kody-w/static-fhir/main/"
FHIR_BASE = f"{PAGES_BASE}fhir/"
SOURCE_KEY_SYSTEM = f"{PAGES_BASE}identifier/source-key"
FHIR_VERSION = "4.0.1"
RELEASED_NAMESPACE = "5fd6cee3-00d2-46cb-854e-da198abd3fc4"
D365_API_BASE = "https://kody-w.github.io/static-dynamics-365/api/data/v9.2/"
D365_ACCOUNT_SYSTEM = f"{D365_API_BASE}accounts.json#accountid"
D365_USER_SYSTEM = f"{D365_API_BASE}systemusers.json#systemuserid"

SEMANTIC_JSON = "application/fhir+json"
PAGES_JSON = "application/json; charset=utf-8"
RAW_JSON = "text/plain; charset=utf-8"
SEMANTIC_SCHEMA = "application/schema+json"

APPOINTMENT_STATUSES = ("booked", "fulfilled", "cancelled")
CLAIM_STATUSES = ("active", "cancelled", "draft", "entered-in-error")
CLAIM_USES = ("claim", "preauthorization", "predetermination")
GENDERS = ("male", "female", "other", "unknown")
ORG_TYPES = ("prov", "pay")
QUALIFICATIONS = {
    "MD": (f"http://terminology.hl7.org/CodeSystem/v2-0360", "MD", "Doctor of Medicine"),
    "DO": (f"http://terminology.hl7.org/CodeSystem/v2-0360", "DO", "Doctor of Osteopathy"),
    "NP": (f"http://terminology.hl7.org/CodeSystem/v2-0360", "NP", "Nurse Practitioner"),
    "PA": (f"http://terminology.hl7.org/CodeSystem/v2-0360", "PA", "Physician Assistant"),
    "RN": (f"http://terminology.hl7.org/CodeSystem/v2-0360", "RN", "Registered Nurse"),
    "LPN": ("http://nucc.org/provider-taxonomy", "164W00000X", "Licensed Practical Nurse"),
    "EMT": (f"http://terminology.hl7.org/CodeSystem/v2-0360", "EMT", "Emergency Medical Technician"),
}

D365_ACCOUNT_IDS = {
    "riverbend-medical-group": "50e22d17-cf61-5b3c-9729-e1abb3997016",
}
D365_SYSTEMUSER_IDS = {
    "aster-casey-rivera": "13705832-1253-5bcd-afd8-c7a759a16d4d",
    "aster-morgan-ellis": "8b9bc9fd-005a-5266-a1af-ad79e9d499f0",
    "aster-taylor-brooks": "a9d33055-32e6-5320-b3ef-570165f956ec",
    "aster-riley-chen": "aa8c93ac-7561-5cba-a74b-5fcc40615c89",
    "aster-sam-patel": "b64f783d-7ef1-524b-8b9c-401a2de0bd08",
    "aster-cameron-wells": "b9f908d9-d77d-5852-8504-0390c65005f6",
    "aster-jordan-lee": "be4368f9-2d8f-5a72-aad0-7e400a346005",
    "aster-jamie-ortiz": "dfebd12b-a994-5824-96db-86aace483401",
    "aster-alex-kim": "effe48eb-4bc9-5721-b0c3-cc7beb01ca39",
    "aster-drew-morgan": "f64c7f03-b5b0-55b9-81af-8c24e8001648",
}

GOLDEN_IDENTITIES = {
    ("Organization", "riverbend-medical-group"): (
        "6fc83eac-ccba-590a-9526-7f0b853a7420",
        "RMG-ORG-0C2A22B0BBDB",
    ),
    ("Patient", "nora-kowalski"): (
        "07d5b47e-a108-572c-afde-7c1ea84f6552",
        "RMG-MRN-C8813BC197F5",
    ),
    ("Practitioner", "clinician-priya-raghavan"): (
        "24072cc6-8887-517a-bb89-41c45a68a04d",
        "RMG-CL-FDD85DE005E8",
    ),
    ("Appointment", "annual-wellness-nora"): (
        "7688e793-3c4c-5f0c-91e6-4be1858e86b8",
        "RMG-APT-2D72F1AA9062",
    ),
    ("Claim", "claim-cardiac-mri-preauthorization-odessa"): (
        "882058d2-03ab-56ed-ad54-5003bbbb7528",
        "RMG-CLM-82321DC2A324",
    ),
    ("ClaimResponse", "claim-cardiac-mri-preauthorization-odessa-denial"): (
        "29aef2c1-2289-561e-bfa6-856ff5cbaf8d",
        "RMG-CLR-C90C72B1461F",
    ),
    ("Coverage", "coverage-nora-kowalski"): (
        "e3415171-f7d1-571d-afa9-9bbe28c634dc",
        "RMG-MEM-EFFBCDA6E948",
    ),
}

TERMINOLOGY = "http://terminology.hl7.org/CodeSystem"
SERVICE_SYSTEM = f"{TENANT_BASE_URL}/CodeSystem/service-codes"
SECURITY_SYSTEM = f"{TERMINOLOGY}/v3-ActReason"
KEY_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
NAME_RE = re.compile(r"^[A-Za-z][A-Za-z .'\-]{1,79}$")
DESCRIPTION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 .,'&()\-]{1,159}$")
ISSUE_IDENTITY_RE = re.compile(
    r"^github:repository:[1-9][0-9]*:[A-Za-z0-9_=-]+:issue:[A-Za-z0-9_=-]+$"
)
HASH_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
GUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-5[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
)
SERVICE_CODE_RE = re.compile(r"^RMG-[A-Z]{2,6}(?:-[A-Z]{2,6})?$")
UTC_PATTERN = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$"
)
MAX_SAFE_INTEGER = 9_007_199_254_740_991

SOURCE_FIELDS = {
    "schemaVersion",
    "revision",
    "epoch",
    "namespace",
    "tenant",
    "writeReceipts",
    "organizations",
    "practitioners",
    "patients",
    "appointments",
    "claims",
}
ORGANIZATION_FIELDS = {"key", "name", "type"}
PRACTITIONER_FIELDS = {"key", "given", "family", "title", "qualification"}
PATIENT_FIELDS = {
    "key",
    "given",
    "family",
    "gender",
    "birthYear",
    "city",
    "region",
    "postalCode",
    "payer",
}
APPOINTMENT_FIELDS = {
    "key",
    "patient",
    "practitioner",
    "status",
    "description",
    "dayOffset",
}
CLAIM_FIELDS = {
    "key",
    "patient",
    "status",
    "use",
    "serviceCode",
    "serviceDisplay",
    "amountCents",
    "appointment",
    "adjudication",
}
RECEIPT_FIELDS = {
    "schema",
    "ok",
    "issueIdentity",
    "commandHash",
    "revision",
    "operation",
    "entity",
    "resource",
    "urls",
}
RECEIPT_RESOURCE_FIELDS = {
    "resourceType",
    "id",
    "sourceKey",
    "status",
    "previousStatus",
    "description",
}
RECEIPT_URL_FIELDS = {"collection", "resource", "cacheBustedResource"}
REGISTRY_ROOT_FIELDS = {
    "$schema",
    "schema",
    "profile",
    "name",
    "revision",
    "epoch",
    "synthetic",
    "license",
    "bases",
    "mediaTypes",
    "files",
    "contracts",
    "joins",
    "extensions",
}
REGISTRY_FILE_FIELDS = {
    "path",
    "sourcePath",
    "bytes",
    "count",
    "sha256",
    "semanticMediaType",
    "pagesMediaType",
    "rawMediaType",
    "pagesUrl",
    "rawUrl",
}
REGISTRY_CONTRACT_FIELDS = {"name", "version", "kind", "path", "sha256"}
REGISTRY_JOIN_FIELDS = {
    "name",
    "sourceCollection",
    "sourceField",
    "targetRepository",
    "targetCollection",
    "targetField",
    "targetUrl",
    "cardinality",
    "description",
}


class BuildError(ValueError):
    """Raised when source data or generated artifacts violate the contract."""


def canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        allow_nan=False,
        ensure_ascii=False,
        sort_keys=True,
        indent=2,
        separators=(",", ": "),
    ) + "\n"


def compact_canonical(value: Any) -> str:
    return json.dumps(
        value,
        allow_nan=False,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise BuildError(f"duplicate JSON object key: {key!r}")
        result[key] = value
    return result


def strict_json_loads(payload: str, label: str = "JSON") -> Any:
    try:
        return json.loads(
            payload,
            object_pairs_hook=_unique_object,
            parse_constant=lambda value: (_ for _ in ()).throw(
                BuildError(f"{label} contains non-finite number {value}")
            ),
        )
    except BuildError:
        raise
    except json.JSONDecodeError as error:
        raise BuildError(f"{label} is not valid JSON: {error}") from error


def parse_utc(value: str) -> datetime:
    if not isinstance(value, str) or not UTC_PATTERN.fullmatch(value):
        raise BuildError(f"datetime must be canonical UTC milliseconds: {value!r}")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, OverflowError) as error:
        raise BuildError(f"datetime is not a real calendar value: {value!r}") from error
    return parsed.astimezone(timezone.utc)


def iso(value: datetime) -> str:
    return (
        value.astimezone(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def record_guid(namespace: uuid.UUID, entity: str, logical_key: str) -> str:
    return str(uuid.uuid5(namespace, f"{REPO_SLUG}/{entity}/{logical_key}"))


def stable_number(
    namespace: uuid.UUID, purpose: str, logical_key: str, modulus: int
) -> int:
    digest = hashlib.sha256(
        f"{namespace}/{purpose}/{logical_key}".encode("utf-8")
    ).digest()
    return int.from_bytes(digest[:8], "big") % modulus


def business_id(
    namespace: uuid.UUID, entity: str, logical_key: str, prefix: str
) -> str:
    token = uuid.uuid5(
        namespace, f"{REPO_SLUG}/business/{entity}/{logical_key}"
    ).hex[:12]
    return f"{prefix}-{token.upper()}"


def meta_at(
    epoch: datetime,
    namespace: uuid.UUID,
    entity: str,
    key: str,
    *,
    created: datetime | None = None,
) -> dict:
    hours = 1 + stable_number(namespace, f"{entity}-updated", key, 24 * 120)
    last_updated = epoch - timedelta(hours=hours)
    if created is not None:
        if created > epoch:
            raise BuildError(f"{entity}/{key} is created after the fixture epoch")
        last_updated = max(last_updated, created)
    return {
        "lastUpdated": iso(last_updated),
        "security": [
            {
                "system": SECURITY_SYSTEM,
                "code": "HTEST",
                "display": "test health data",
            }
        ],
    }


def money(cents: int) -> dict[str, Any]:
    return {"value": round(cents / 100, 2), "currency": "USD"}


def validate_json_value(value: Any, path: str = "$") -> None:
    if value is None or isinstance(value, bool):
        return
    if isinstance(value, str):
        if any(0xD800 <= ord(character) <= 0xDFFF for character in value):
            raise BuildError(f"{path} contains an unpaired Unicode surrogate")
        return
    if type(value) is int:
        if abs(value) > MAX_SAFE_INTEGER:
            raise BuildError(f"{path} exceeds the JSON safe-integer range")
        return
    if type(value) is float:
        if not math.isfinite(value):
            raise BuildError(f"{path} must be a finite JSON number")
        return
    if isinstance(value, list):
        for index, item in enumerate(value):
            validate_json_value(item, f"{path}[{index}]")
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise BuildError(f"{path} contains a non-string object key")
            if any(0xD800 <= ord(character) <= 0xDFFF for character in key):
                raise BuildError(f"{path} contains a surrogate in an object key")
            validate_json_value(item, f"{path}.{key}")
        return
    raise BuildError(f"{path} contains non-JSON value {type(value).__name__}")


def require_object(value: Any, path: str, fields: set[str]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise BuildError(f"{path} must be an object")
    actual = set(value)
    if actual != fields:
        missing = sorted(fields - actual)
        extra = sorted(actual - fields)
        raise BuildError(f"{path} has wrong keys; missing={missing}, extra={extra}")
    return value


def require_list(value: Any, path: str, *, minimum: int = 0) -> list[Any]:
    if not isinstance(value, list) or len(value) < minimum:
        raise BuildError(f"{path} must be an array with at least {minimum} item(s)")
    return value


def require_string(value: Any, path: str, *, maximum: int = 200) -> str:
    if not isinstance(value, str) or not value or value != value.strip():
        raise BuildError(f"{path} must be a non-empty trimmed string")
    if len(value) > maximum:
        raise BuildError(f"{path} exceeds {maximum} characters")
    return value


def require_key(value: Any, path: str) -> str:
    key = require_string(value, path, maximum=96)
    if not KEY_RE.fullmatch(key):
        raise BuildError(f"{path} must be a lowercase kebab-case stable key")
    return key


def require_int(
    value: Any, path: str, *, minimum: int, maximum: int
) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise BuildError(f"{path} must be an integer from {minimum} through {maximum}")
    return value


def validate_stored_receipt(
    identity: str, ledger_entry: Any, path: str
) -> None:
    if not ISSUE_IDENTITY_RE.fullmatch(identity):
        raise BuildError(f"{path} key is not a canonical issue identity")
    entry = require_object(ledger_entry, path, {"commandHash", "receipt"})
    command_hash = require_string(entry["commandHash"], f"{path}.commandHash", maximum=71)
    if not HASH_RE.fullmatch(command_hash):
        raise BuildError(f"{path}.commandHash is not a canonical SHA-256")
    receipt = require_object(entry["receipt"], f"{path}.receipt", RECEIPT_FIELDS)
    if receipt["schema"] != "fhir-write-receipt/1.0" or receipt["ok"] is not True:
        raise BuildError(f"{path}.receipt has the wrong schema or success flag")
    if receipt["issueIdentity"] != identity:
        raise BuildError(f"{path}.receipt issue identity does not match its ledger key")
    if receipt["commandHash"] != command_hash:
        raise BuildError(f"{path}.receipt command hash does not match its ledger entry")
    require_int(receipt["revision"], f"{path}.receipt.revision", minimum=1, maximum=MAX_SAFE_INTEGER)
    if receipt["operation"] not in ("create", "update"):
        raise BuildError(f"{path}.receipt.operation is invalid")
    if receipt["entity"] != "Appointment":
        raise BuildError(f"{path}.receipt.entity is invalid")
    resource = require_object(
        receipt["resource"], f"{path}.receipt.resource", RECEIPT_RESOURCE_FIELDS
    )
    if resource["resourceType"] != "Appointment":
        raise BuildError(f"{path}.receipt.resource.resourceType is invalid")
    resource_id = require_string(resource["id"], f"{path}.receipt.resource.id", maximum=36)
    if not GUID_RE.fullmatch(resource_id):
        raise BuildError(f"{path}.receipt.resource.id is not a UUIDv5")
    require_key(resource["sourceKey"], f"{path}.receipt.resource.sourceKey")
    if resource["status"] not in APPOINTMENT_STATUSES:
        raise BuildError(f"{path}.receipt.resource.status is invalid")
    if resource["previousStatus"] is not None and resource["previousStatus"] not in APPOINTMENT_STATUSES:
        raise BuildError(f"{path}.receipt.resource.previousStatus is invalid")
    require_string(resource["description"], f"{path}.receipt.resource.description")
    urls = require_object(receipt["urls"], f"{path}.receipt.urls", RECEIPT_URL_FIELDS)
    for name, url in urls.items():
        if not isinstance(url, str) or not url.startswith(PAGES_BASE):
            raise BuildError(f"{path}.receipt.urls.{name} is not a distribution URL")


def validate_source(source: dict[str, Any]) -> None:
    validate_json_value(source)
    require_object(source, "source", SOURCE_FIELDS)
    if source["schemaVersion"] != 2:
        raise BuildError("source.schemaVersion must be 2")
    require_int(source["revision"], "source.revision", minimum=1, maximum=MAX_SAFE_INTEGER)
    epoch_text = require_string(source["epoch"], "source.epoch", maximum=40)
    epoch = parse_utc(epoch_text)
    if iso(epoch) != epoch_text:
        raise BuildError("source.epoch must be canonical UTC milliseconds")
    if not datetime(2000, 1, 1, tzinfo=timezone.utc) <= epoch <= datetime(
        2100, 1, 1, tzinfo=timezone.utc
    ):
        raise BuildError("source.epoch must be between 2000 and 2100")
    namespace_text = require_string(source["namespace"], "source.namespace", maximum=36)
    try:
        namespace = uuid.UUID(namespace_text)
    except (ValueError, AttributeError) as error:
        raise BuildError("source.namespace must be a UUID") from error
    if str(namespace) != namespace_text:
        raise BuildError("source.namespace must be a canonical lowercase UUID")
    if namespace_text != RELEASED_NAMESPACE:
        raise BuildError(
            f"source.namespace must remain the released namespace {RELEASED_NAMESPACE}"
        )
    tenant = require_object(source["tenant"], "source.tenant", {"name", "baseUrl"})
    if tenant["name"] != TENANT_NAME or tenant["baseUrl"] != TENANT_BASE_URL:
        raise BuildError("source.tenant does not match the public fixture contract")

    ledger = source["writeReceipts"]
    if not isinstance(ledger, dict):
        raise BuildError("source.writeReceipts must be an object")
    for identity, entry in ledger.items():
        validate_stored_receipt(identity, entry, f"source.writeReceipts[{identity!r}]")

    organizations = require_list(source["organizations"], "source.organizations", minimum=3)
    organization_keys: set[str] = set()
    organization_names: set[str] = set()
    payer_keys: set[str] = set()
    for index, raw in enumerate(organizations):
        path = f"source.organizations[{index}]"
        row = require_object(raw, path, ORGANIZATION_FIELDS)
        key = require_key(row["key"], f"{path}.key")
        name = require_string(row["name"], f"{path}.name")
        org_type = require_string(row["type"], f"{path}.type", maximum=4)
        if key in organization_keys or name.casefold() in organization_names:
            raise BuildError(f"{path} duplicates an organization key or name")
        if org_type not in ORG_TYPES:
            raise BuildError(f"{path}.type must be one of {ORG_TYPES}")
        organization_keys.add(key)
        organization_names.add(name.casefold())
        if org_type == "pay":
            payer_keys.add(key)
    providers = [row for row in organizations if row["type"] == "prov"]
    if len(providers) != 1 or providers[0]["key"] != "riverbend-medical-group":
        raise BuildError("source must have the Riverbend provider as its sole provider")
    if len(payer_keys) < 2:
        raise BuildError("source must define at least two payer organizations")

    practitioners = require_list(
        source["practitioners"], "source.practitioners", minimum=4
    )
    practitioner_keys: set[str] = set()
    person_names: set[str] = set()
    for index, raw in enumerate(practitioners):
        path = f"source.practitioners[{index}]"
        row = require_object(raw, path, PRACTITIONER_FIELDS)
        key = require_key(row["key"], f"{path}.key")
        given = require_string(row["given"], f"{path}.given", maximum=80)
        family = require_string(row["family"], f"{path}.family", maximum=80)
        require_string(row["title"], f"{path}.title")
        qualification = require_string(
            row["qualification"], f"{path}.qualification", maximum=20
        )
        if qualification not in QUALIFICATIONS:
            raise BuildError(f"{path}.qualification is not supported")
        full_name = f"{given} {family}".casefold()
        if key in practitioner_keys or full_name in person_names:
            raise BuildError(f"{path} duplicates a practitioner key or person name")
        practitioner_keys.add(key)
        person_names.add(full_name)

    patients = require_list(source["patients"], "source.patients", minimum=1)
    patient_keys: set[str] = set()
    for index, raw in enumerate(patients):
        path = f"source.patients[{index}]"
        row = require_object(raw, path, PATIENT_FIELDS)
        key = require_key(row["key"], f"{path}.key")
        given = require_string(row["given"], f"{path}.given", maximum=80)
        family = require_string(row["family"], f"{path}.family", maximum=80)
        gender = require_string(row["gender"], f"{path}.gender", maximum=10)
        if gender not in GENDERS:
            raise BuildError(f"{path}.gender is not supported")
        require_int(row["birthYear"], f"{path}.birthYear", minimum=1900, maximum=2020)
        require_string(row["city"], f"{path}.city")
        if not isinstance(row["region"], str) or not re.fullmatch(r"[A-Z]{2}", row["region"]):
            raise BuildError(f"{path}.region must be a two-letter uppercase code")
        if not isinstance(row["postalCode"], str) or not re.fullmatch(r"\d{5}", row["postalCode"]):
            raise BuildError(f"{path}.postalCode must be five digits")
        payer_key = require_key(row["payer"], f"{path}.payer")
        if payer_key not in payer_keys:
            raise BuildError(f"{path}.payer does not identify a payer organization")
        full_name = f"{given} {family}".casefold()
        if key in patient_keys or full_name in person_names:
            raise BuildError(f"{path} duplicates a patient key or person name")
        patient_keys.add(key)
        person_names.add(full_name)

    appointments = require_list(
        source["appointments"], "source.appointments", minimum=1
    )
    appointment_keys: set[str] = set()
    appointments_by_key: dict[str, dict[str, Any]] = {}
    for index, raw in enumerate(appointments):
        path = f"source.appointments[{index}]"
        row = require_object(raw, path, APPOINTMENT_FIELDS)
        key = require_key(row["key"], f"{path}.key")
        if key in appointment_keys:
            raise BuildError(f"{path}.key is duplicated")
        patient_key = require_key(row["patient"], f"{path}.patient")
        practitioner_key = require_key(
            row["practitioner"], f"{path}.practitioner"
        )
        if patient_key not in patient_keys:
            raise BuildError(f"{path}.patient does not identify a patient")
        if practitioner_key not in practitioner_keys:
            raise BuildError(f"{path}.practitioner does not identify a practitioner")
        appointment_status = require_string(
            row["status"], f"{path}.status", maximum=20
        )
        if appointment_status not in APPOINTMENT_STATUSES:
            raise BuildError(f"{path}.status is not supported")
        require_string(row["description"], f"{path}.description")
        require_int(row["dayOffset"], f"{path}.dayOffset", minimum=-366, maximum=366)
        appointment_keys.add(key)
        appointments_by_key[key] = row

    for identity, entry in ledger.items():
        receipt = entry["receipt"]
        receipt_resource = receipt["resource"]
        source_key = receipt_resource["sourceKey"]
        if source_key not in appointment_keys:
            raise BuildError(
                f"source.writeReceipts[{identity!r}] references a missing Appointment key"
            )
        expected_id = record_guid(namespace, "appointment", source_key)
        if receipt_resource["id"] != expected_id:
            raise BuildError(
                f"source.writeReceipts[{identity!r}] has an id/key mismatch"
            )
        if receipt["revision"] > source["revision"]:
            raise BuildError(
                f"source.writeReceipts[{identity!r}] is newer than source.revision"
            )

    claims = require_list(source["claims"], "source.claims", minimum=1)
    claim_keys: set[str] = set()
    for index, raw in enumerate(claims):
        path = f"source.claims[{index}]"
        row = require_object(raw, path, CLAIM_FIELDS)
        key = require_key(row["key"], f"{path}.key")
        if key in claim_keys:
            raise BuildError(f"{path}.key is duplicated")
        claim_keys.add(key)
        patient_key = require_key(row["patient"], f"{path}.patient")
        if patient_key not in patient_keys:
            raise BuildError(f"{path}.patient does not identify a patient")
        claim_status = require_string(row["status"], f"{path}.status", maximum=20)
        claim_use = require_string(row["use"], f"{path}.use", maximum=20)
        if claim_status not in CLAIM_STATUSES:
            raise BuildError(f"{path}.status is not supported")
        if claim_use not in CLAIM_USES:
            raise BuildError(f"{path}.use is not supported")
        if not isinstance(row["serviceCode"], str) or not SERVICE_CODE_RE.fullmatch(row["serviceCode"]):
            raise BuildError(f"{path}.serviceCode is invalid")
        require_string(row["serviceDisplay"], f"{path}.serviceDisplay")
        require_int(
            row["amountCents"],
            f"{path}.amountCents",
            minimum=1,
            maximum=100_000_000,
        )
        appointment_key = row["appointment"]
        if appointment_key is not None:
            appointment_key = require_key(
                appointment_key, f"{path}.appointment"
            )
            if appointment_key not in appointment_keys:
                raise BuildError(
                    f"{path}.appointment does not identify an appointment"
                )
            appointment = appointments_by_key[appointment_key]
            if appointment["patient"] != row["patient"]:
                raise BuildError(f"{path} and its appointment identify different patients")
        if row["adjudication"] not in (None, "denied"):
            raise BuildError(f"{path}.adjudication must be null or 'denied'")
        if row["adjudication"] == "denied":
            if row["use"] != "preauthorization" or row["status"] != "active":
                raise BuildError(
                    f"{path} denial must be an active preauthorization Claim"
                )
            if appointment_key is None or appointments_by_key[appointment_key]["status"] != "cancelled":
                raise BuildError(
                    f"{path} denial must link a cancelled/deferred Appointment"
                )


def source_identifier(key: str) -> dict[str, str]:
    return {"system": SOURCE_KEY_SYSTEM, "value": key}


def relative_reference(resource_type: str, resource_id: str) -> str:
    return f"{resource_type}/{resource_id}"


def person_reference(resource_type: str, resource: dict[str, Any]) -> dict[str, str]:
    name = resource["name"][0]
    return {
        "display": f"{name['given'][0]} {name['family']}",
        "reference": relative_reference(resource_type, resource["id"]),
    }


def build_resources(source: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    namespace = uuid.UUID(source["namespace"])
    epoch = parse_utc(source["epoch"])

    organizations: list[dict[str, Any]] = []
    organizations_by_key: dict[str, dict[str, Any]] = {}
    for row in sorted(source["organizations"], key=lambda item: item["key"]):
        key = row["key"]
        org_type = row["type"]
        name = row["name"]
        stem = re.sub(r"[^a-z0-9]", "", name.lower())[:24]
        suffix = 100 + stable_number(namespace, "organization-phone", key, 100)
        address_number = 400 + stable_number(namespace, "organization-address", key, 500)
        identifiers = [
            source_identifier(key),
            {
                "system": f"{TENANT_BASE_URL}/identifier/organization",
                "value": business_id(namespace, "organization", key, "RMG-ORG"),
            },
        ]
        if key in D365_ACCOUNT_IDS:
            identifiers.append(
                {
                    "system": D365_ACCOUNT_SYSTEM,
                    "value": D365_ACCOUNT_IDS[key],
                }
            )
        record = {
            "resourceType": "Organization",
            "id": record_guid(namespace, "organization", key),
            "meta": meta_at(epoch, namespace, "organization", key),
            "identifier": identifiers,
            "active": True,
            "name": name,
            "type": [
                {
                    "coding": [
                        {
                            "system": f"{TERMINOLOGY}/organization-type",
                            "code": org_type,
                            "display": (
                                "Healthcare Provider" if org_type == "prov" else "Payer"
                            ),
                        }
                    ]
                }
            ],
            "telecom": [
                {
                    "system": "phone",
                    "value": f"+1-458-555-{suffix:04d}",
                    "use": "work",
                },
                {
                    "system": "email",
                    "value": f"contact@{stem}.example",
                    "use": "work",
                },
            ],
            "address": [
                {
                    "use": "work",
                    "line": [f"{address_number} Riverbend Parkway"],
                    "city": "Alder Creek",
                    "state": "OR",
                    "postalCode": "97400",
                    "country": "United States",
                }
            ],
        }
        organizations.append(record)
        organizations_by_key[key] = record
    provider = organizations_by_key["riverbend-medical-group"]

    practitioners: list[dict[str, Any]] = []
    practitioners_by_key: dict[str, dict[str, Any]] = {}
    for row in sorted(source["practitioners"], key=lambda item: item["key"]):
        key = row["key"]
        given = row["given"]
        family = row["family"]
        suffix = 100 + stable_number(namespace, "practitioner-phone", key, 100)
        qualification = row["qualification"]
        qualification_system, qualification_code, qualification_display = (
            QUALIFICATIONS[qualification]
        )
        identifiers = [
            source_identifier(key),
            {
                "system": f"{TENANT_BASE_URL}/identifier/clinician-id",
                "value": business_id(namespace, "practitioner", key, "RMG-CL"),
            },
        ]
        if key in D365_SYSTEMUSER_IDS:
            identifiers.append(
                {
                    "system": D365_USER_SYSTEM,
                    "value": D365_SYSTEMUSER_IDS[key],
                }
            )
        record = {
            "resourceType": "Practitioner",
            "id": record_guid(namespace, "practitioner", key),
            "meta": meta_at(epoch, namespace, "practitioner", key),
            "identifier": identifiers,
            "active": True,
            "name": [{"use": "official", "family": family, "given": [given]}],
            "telecom": [
                {
                    "system": "email",
                    "value": f"{given.lower()}.{family.lower()}@riverbendmedical.example",
                    "use": "work",
                },
                {
                    "system": "phone",
                    "value": f"+1-971-555-{suffix:04d}",
                    "use": "work",
                },
            ],
            "qualification": [
                {
                    "code": {
                        "coding": [
                            {
                                "system": qualification_system,
                                "code": qualification_code,
                                "display": qualification_display,
                            }
                        ],
                        "text": row["title"],
                    }
                }
            ],
        }
        practitioners.append(record)
        practitioners_by_key[key] = record

    patients: list[dict[str, Any]] = []
    patients_by_key: dict[str, dict[str, Any]] = {}
    patient_rows = {row["key"]: row for row in source["patients"]}
    for row in sorted(source["patients"], key=lambda item: item["key"]):
        key = row["key"]
        given = row["given"]
        family = row["family"]
        birth_month = 1 + stable_number(namespace, "patient-birth-month", key, 12)
        birth_day = 1 + stable_number(namespace, "patient-birth-day", key, 28)
        suffix = 100 + stable_number(namespace, "patient-phone", key, 100)
        address_number = 110 + stable_number(namespace, "patient-address", key, 800)
        record = {
            "resourceType": "Patient",
            "id": record_guid(namespace, "patient", key),
            "meta": meta_at(epoch, namespace, "patient", key),
            "identifier": [
                source_identifier(key),
                {
                    "system": f"{TENANT_BASE_URL}/identifier/mrn",
                    "value": business_id(namespace, "patient", key, "RMG-MRN"),
                },
            ],
            "active": True,
            "name": [{"use": "official", "family": family, "given": [given]}],
            "telecom": [
                {
                    "system": "phone",
                    "value": f"+1-503-555-{suffix:04d}",
                    "use": "home",
                },
                {
                    "system": "email",
                    "value": f"{given.lower()}.{family.lower()}@patientmail.example",
                    "use": "home",
                },
            ],
            "gender": row["gender"],
            "birthDate": (
                f"{row['birthYear']:04d}-{birth_month:02d}-{birth_day:02d}"
            ),
            "address": [
                {
                    "use": "home",
                    "line": [f"{address_number} Chestnut Lane"],
                    "city": row["city"],
                    "state": row["region"],
                    "postalCode": row["postalCode"],
                    "country": "United States",
                }
            ],
            "managingOrganization": {
                "display": provider["name"],
                "reference": relative_reference("Organization", provider["id"]),
            },
        }
        patients.append(record)
        patients_by_key[key] = record

    coverages: list[dict[str, Any]] = []
    coverages_by_patient: dict[str, dict[str, Any]] = {}
    for patient_key in sorted(patients_by_key):
        key = f"coverage-{patient_key}"
        patient = patients_by_key[patient_key]
        payer = organizations_by_key[patient_rows[patient_key]["payer"]]
        patient_ref = person_reference("Patient", patient)
        period_shift = stable_number(namespace, "coverage-period", key, 60)
        record = {
            "resourceType": "Coverage",
            "id": record_guid(namespace, "coverage", key),
            "meta": meta_at(epoch, namespace, "coverage", key),
            "identifier": [
                source_identifier(key),
                {
                    "system": f"{TENANT_BASE_URL}/identifier/member-id",
                    "value": business_id(namespace, "coverage", key, "RMG-MEM"),
                },
            ],
            "status": "active",
            "type": {
                "coding": [
                    {
                        "system": f"{TERMINOLOGY}/v3-ActCode",
                        "code": "HIP",
                        "display": "health insurance plan policy",
                    }
                ]
            },
            "subscriber": patient_ref,
            "subscriberId": business_id(namespace, "subscriber", patient_key, "RMG-MEM"),
            "beneficiary": patient_ref,
            "relationship": {
                "coding": [
                    {
                        "system": f"{TERMINOLOGY}/subscriber-relationship",
                        "code": "self",
                        "display": "Self",
                    }
                ]
            },
            "period": {
                "start": iso(epoch - timedelta(days=365 + period_shift)),
                "end": iso(epoch + timedelta(days=180 + period_shift)),
            },
            "payor": [
                {
                    "display": payer["name"],
                    "reference": relative_reference("Organization", payer["id"]),
                }
            ],
            "class": [
                {
                    "type": {
                        "coding": [
                            {
                                "system": f"{TERMINOLOGY}/coverage-class",
                                "code": "group",
                                "display": "Group",
                            }
                        ]
                    },
                    "value": "RVB-2026",
                    "name": "Riverbend Group Plan",
                }
            ],
        }
        coverages.append(record)
        coverages_by_patient[patient_key] = record

    appointments: list[dict[str, Any]] = []
    appointments_by_key: dict[str, dict[str, Any]] = {}
    for row in sorted(source["appointments"], key=lambda item: item["key"]):
        key = row["key"]
        patient = patients_by_key[row["patient"]]
        practitioner = practitioners_by_key[row["practitioner"]]
        hour = 9 + stable_number(namespace, "appointment-hour", key, 7)
        minute = 30 * stable_number(namespace, "appointment-minute", key, 2)
        start = epoch + timedelta(days=row["dayOffset"], hours=hour - 12, minutes=minute)
        duration = 30 + 15 * stable_number(namespace, "appointment-duration", key, 3)
        created = epoch - timedelta(days=abs(row["dayOffset"]) + 7)
        record: dict[str, Any] = {
            "resourceType": "Appointment",
            "id": record_guid(namespace, "appointment", key),
            "meta": meta_at(
                epoch, namespace, "appointment", key, created=created
            ),
            "identifier": [
                source_identifier(key),
                {
                    "system": f"{TENANT_BASE_URL}/identifier/appointment",
                    "value": business_id(namespace, "appointment", key, "RMG-APT"),
                },
            ],
            "status": row["status"],
            "serviceType": [
                {
                    "coding": [
                        {
                            "system": SERVICE_SYSTEM,
                            "code": "RMG-VISIT",
                            "display": "Clinical visit",
                        }
                    ]
                }
            ],
            "description": row["description"],
            "start": iso(start),
            "end": iso(start + timedelta(minutes=duration)),
            "created": iso(created),
            "participant": [
                {
                    "actor": person_reference("Patient", patient),
                    "required": "required",
                    "status": (
                        "declined" if row["status"] == "cancelled" else "accepted"
                    ),
                },
                {
                    "actor": person_reference("Practitioner", practitioner),
                    "required": "required",
                    "status": "accepted",
                },
            ],
        }
        if row["status"] == "cancelled":
            record["cancelationReason"] = {
                "coding": [
                    {
                        "system": f"{TERMINOLOGY}/appointment-cancellation-reason",
                        "code": "prov",
                        "display": "Provider",
                    }
                ]
            }
        appointments.append(record)
        appointments_by_key[key] = record

    claims: list[dict[str, Any]] = []
    claims_by_key: dict[str, dict[str, Any]] = {}
    for row in sorted(source["claims"], key=lambda item: item["key"]):
        key = row["key"]
        patient = patients_by_key[row["patient"]]
        coverage = coverages_by_patient[row["patient"]]
        appointment = (
            appointments_by_key[row["appointment"]]
            if row["appointment"] is not None
            else None
        )
        if appointment is not None:
            service_start = parse_utc(appointment["start"])
            if row["use"] == "preauthorization":
                created = service_start - timedelta(days=14)
            else:
                service_end = parse_utc(appointment["end"])
                created = service_end + timedelta(
                    hours=12
                    + stable_number(namespace, "claim-created-hour", key, 24)
                )
            serviced_date = appointment["start"][:10]
        else:
            service_start = epoch - timedelta(
                days=25 + stable_number(namespace, "claim-service-day", key, 20)
            )
            created = service_start + timedelta(days=2)
            serviced_date = iso(service_start)[:10]
        record: dict[str, Any] = {
            "resourceType": "Claim",
            "id": record_guid(namespace, "claim", key),
            "meta": meta_at(epoch, namespace, "claim", key, created=created),
            "identifier": [
                source_identifier(key),
                {
                    "system": f"{TENANT_BASE_URL}/identifier/claim",
                    "value": business_id(namespace, "claim", key, "RMG-CLM"),
                },
            ],
            "status": row["status"],
            "type": {
                "coding": [
                    {
                        "system": f"{TERMINOLOGY}/claim-type",
                        "code": "professional",
                        "display": "Professional",
                    }
                ]
            },
            "use": row["use"],
            "patient": person_reference("Patient", patient),
            "created": iso(created),
            "insurer": dict(coverage["payor"][0]),
            "provider": {
                "display": provider["name"],
                "reference": relative_reference("Organization", provider["id"]),
            },
            "priority": {
                "coding": [
                    {
                        "system": f"{TERMINOLOGY}/processpriority",
                        "code": "normal",
                        "display": "Normal",
                    }
                ]
            },
            "insurance": [
                {
                    "sequence": 1,
                    "focal": True,
                    "coverage": {
                        "reference": relative_reference("Coverage", coverage["id"])
                    },
                }
            ],
            "item": [
                {
                    "sequence": 1,
                    "productOrService": {
                        "coding": [
                            {
                                "system": SERVICE_SYSTEM,
                                "code": row["serviceCode"],
                                "display": row["serviceDisplay"],
                            }
                        ]
                    },
                    "servicedDate": serviced_date,
                    "unitPrice": money(row["amountCents"]),
                    "net": money(row["amountCents"]),
                }
            ],
            "total": money(row["amountCents"]),
        }
        if appointment is not None:
            record["supportingInfo"] = [
                {
                    "sequence": 1,
                    "category": {
                        "coding": [
                            {
                                "system": f"{TERMINOLOGY}/claiminformationcategory",
                                "code": "info",
                                "display": "Information",
                            }
                        ]
                    },
                    "valueReference": {
                        "reference": relative_reference(
                            "Appointment", appointment["id"]
                        )
                    },
                }
            ]
        claims.append(record)
        claims_by_key[key] = record

    claim_responses: list[dict[str, Any]] = []
    for row in sorted(source["claims"], key=lambda item: item["key"]):
        if row["adjudication"] != "denied":
            continue
        key = f"{row['key']}-denial"
        claim = claims_by_key[row["key"]]
        response_created = parse_utc(claim["created"]) + timedelta(days=2)
        response = {
            "resourceType": "ClaimResponse",
            "id": record_guid(namespace, "claim-response", key),
            "meta": meta_at(
                epoch,
                namespace,
                "claim-response",
                key,
                created=response_created,
            ),
            "identifier": [
                source_identifier(key),
                {
                    "system": f"{TENANT_BASE_URL}/identifier/claim-response",
                    "value": business_id(
                        namespace, "claim-response", key, "RMG-CLR"
                    ),
                },
            ],
            "status": "active",
            "type": claim["type"],
            "use": claim["use"],
            "patient": claim["patient"],
            "created": iso(response_created),
            "insurer": claim["insurer"],
            "request": {
                "reference": relative_reference("Claim", claim["id"])
            },
            "outcome": "complete",
            "disposition": (
                "Denied: prior authorization was not on file before the scheduled "
                "service date. The linked appointment was deferred."
            ),
            "item": [
                {
                    "itemSequence": 1,
                    "adjudication": [
                        {
                            "category": {
                                "coding": [
                                    {
                                        "system": f"{TERMINOLOGY}/adjudication",
                                        "code": "eligible",
                                        "display": "Eligible Amount",
                                    }
                                ]
                            },
                            "amount": money(0),
                            "reason": {
                                "coding": [
                                    {
                                        "system": (
                                            f"{TERMINOLOGY}/adjudication-reason"
                                        ),
                                        "code": "ar001",
                                        "display": "Not covered",
                                    }
                                ]
                            },
                        },
                        {
                            "category": {
                                "coding": [
                                    {
                                        "system": f"{TERMINOLOGY}/adjudication",
                                        "code": "benefit",
                                        "display": "Benefit Amount",
                                    }
                                ]
                            },
                            "amount": money(0),
                        },
                    ],
                }
            ],
            "processNote": [
                {
                    "number": 1,
                    "type": "display",
                    "text": (
                        "Synthetic denial for testing. Resubmit after prior "
                        "authorization is documented."
                    ),
                }
            ],
        }
        claim_responses.append(response)

    return {
        "Patient": patients,
        "Practitioner": practitioners,
        "Organization": organizations,
        "Appointment": appointments,
        "Claim": claims,
        "ClaimResponse": claim_responses,
        "Coverage": coverages,
    }


def reference_target(reference: str) -> tuple[str, str]:
    match = re.fullmatch(r"([A-Za-z][A-Za-z0-9]+)/([0-9a-f-]{36})", reference)
    if not match:
        raise BuildError(f"reference is not a standard relative identity: {reference}")
    return match.group(1), match.group(2)


def validate_resources(
    resources: dict[str, list[dict[str, Any]]], epoch: datetime
) -> None:
    records_by_type_and_id = {
        resource_type: {record["id"]: record for record in records}
        for resource_type, records in resources.items()
    }
    all_ids = [
        record["id"] for records in resources.values() for record in records
    ]
    if len(all_ids) != len(set(all_ids)):
        raise BuildError("resource ids are not globally unique")

    source_keys: set[str] = set()
    business_identifiers: set[tuple[str, str]] = set()
    for resource_type, records in resources.items():
        for record in records:
            if record["resourceType"] != resource_type or not GUID_RE.fullmatch(record["id"]):
                raise BuildError(f"{resource_type} has an invalid resourceType or UUIDv5")
            last_updated = parse_utc(record.get("meta", {}).get("lastUpdated"))
            if last_updated > epoch:
                raise BuildError(
                    f"{resource_type}/{record['id']} is updated after the epoch"
                )
            if "created" in record:
                created = parse_utc(record["created"])
                if created > last_updated:
                    raise BuildError(
                        f"{resource_type}/{record['id']} is updated before creation"
                    )
            security = record.get("meta", {}).get("security", [])
            if not any(
                coding.get("system") == SECURITY_SYSTEM
                and coding.get("code") == "HTEST"
                for coding in security
            ):
                raise BuildError(f"{resource_type}/{record['id']} lacks HTEST security")
            identifiers = record.get("identifier", [])
            keys = [
                identifier["value"]
                for identifier in identifiers
                if identifier.get("system") == SOURCE_KEY_SYSTEM
            ]
            if len(keys) != 1 or keys[0] in source_keys:
                raise BuildError(f"{resource_type}/{record['id']} has a bad source key")
            source_key = keys[0]
            source_keys.add(source_key)
            golden = GOLDEN_IDENTITIES.get((resource_type, source_key))
            if golden is not None:
                expected_id, expected_business_id = golden
                values = {identifier.get("value") for identifier in identifiers}
                if record["id"] != expected_id or expected_business_id not in values:
                    raise BuildError(
                        f"{resource_type}/{source_key} drifted from its golden identity"
                    )
            for identifier in identifiers:
                pair = (identifier["system"], identifier["value"])
                if pair in business_identifiers:
                    raise BuildError(f"duplicate identifier: {pair}")
                business_identifiers.add(pair)

    def resolve(reference: str, path: str) -> dict[str, Any]:
        try:
            resource_type, resource_id = reference_target(reference)
        except BuildError as error:
            raise BuildError(f"{path}: {error}") from error
        try:
            return records_by_type_and_id[resource_type][resource_id]
        except KeyError as error:
            raise BuildError(f"{path} does not resolve: {reference}") from error

    for index, appointment in enumerate(resources["Appointment"]):
        patients = []
        for position, participant in enumerate(appointment["participant"]):
            target = resolve(
                participant["actor"]["reference"],
                f"Appointment[{index}].participant[{position}]",
            )
            if target["resourceType"] == "Patient":
                patients.append(target["id"])
        if len(patients) != 1:
            raise BuildError(f"Appointment[{index}] must identify exactly one patient")

    for index, coverage in enumerate(resources["Coverage"]):
        beneficiary = resolve(
            coverage["beneficiary"]["reference"], f"Coverage[{index}].beneficiary"
        )
        subscriber = resolve(
            coverage["subscriber"]["reference"], f"Coverage[{index}].subscriber"
        )
        if beneficiary["resourceType"] != "Patient" or beneficiary["id"] != subscriber["id"]:
            raise BuildError(f"Coverage[{index}] beneficiary/subscriber mismatch")
        for position, payor in enumerate(coverage["payor"]):
            if resolve(payor["reference"], f"Coverage[{index}].payor[{position}]")[
                "resourceType"
            ] != "Organization":
                raise BuildError(f"Coverage[{index}] payor is not an Organization")

    for index, claim in enumerate(resources["Claim"]):
        patient = resolve(claim["patient"]["reference"], f"Claim[{index}].patient")
        created = parse_utc(claim["created"])
        serviced = datetime.fromisoformat(claim["item"][0]["servicedDate"]).replace(
            tzinfo=timezone.utc
        )
        if claim["use"] == "preauthorization" and created > serviced:
            raise BuildError(
                f"Claim[{index}] preauthorization was created after service"
            )
        if claim["use"] == "claim" and created < serviced:
            raise BuildError(f"Claim[{index}] was created before service")
        resolve(claim["provider"]["reference"], f"Claim[{index}].provider")
        resolve(claim["insurer"]["reference"], f"Claim[{index}].insurer")
        for position, insurance in enumerate(claim["insurance"]):
            coverage = resolve(
                insurance["coverage"]["reference"],
                f"Claim[{index}].insurance[{position}]",
            )
            beneficiary = resolve(
                coverage["beneficiary"]["reference"],
                f"Claim[{index}].insurance[{position}].beneficiary",
            )
            if beneficiary["id"] != patient["id"]:
                raise BuildError(f"Claim[{index}] and Coverage identify different patients")
        for position, info in enumerate(claim.get("supportingInfo", ())):
            if "valueReference" not in info:
                continue
            appointment = resolve(
                info["valueReference"]["reference"],
                f"Claim[{index}].supportingInfo[{position}]",
            )
            appointment_patient = next(
                resolve(participant["actor"]["reference"], "Appointment.participant")
                for participant in appointment["participant"]
                if participant["actor"]["reference"].startswith("Patient/")
            )
            if appointment_patient["id"] != patient["id"]:
                raise BuildError(
                    f"Claim[{index}] and Appointment identify different patients"
                )
        if "extension" in claim:
            raise BuildError(f"Claim[{index}] must not encode adjudication as an extension")

    for index, response in enumerate(resources["ClaimResponse"]):
        claim = resolve(response["request"]["reference"], f"ClaimResponse[{index}].request")
        patient = resolve(response["patient"]["reference"], f"ClaimResponse[{index}].patient")
        claim_patient = resolve(claim["patient"]["reference"], f"ClaimResponse[{index}].claim.patient")
        if patient["id"] != claim_patient["id"]:
            raise BuildError(f"ClaimResponse[{index}] and Claim identify different patients")
        if claim["status"] == "cancelled":
            raise BuildError(f"ClaimResponse[{index}] denial misuses Claim.status")
        if response["outcome"] != "complete" or not response.get("disposition"):
            raise BuildError(f"ClaimResponse[{index}] lacks adjudication disposition")
        if not response.get("item", [{}])[0].get("adjudication"):
            raise BuildError(f"ClaimResponse[{index}] lacks item adjudication")
        response_created = parse_utc(response["created"])
        if response_created < parse_utc(claim["created"]):
            raise BuildError(f"ClaimResponse[{index}] predates its Claim")
        adjudications = response["item"][0]["adjudication"]
        if not any(
            coding.get("system") == f"{TERMINOLOGY}/adjudication-reason"
            and coding.get("code") == "ar001"
            for adjudication in adjudications
            for coding in adjudication.get("reason", {}).get("coding", ())
        ):
            raise BuildError(f"ClaimResponse[{index}] lacks a coded denial reason")

    for index, patient in enumerate(resources["Patient"]):
        resolve(
            patient["managingOrganization"]["reference"],
            f"Patient[{index}].managingOrganization",
        )


def security_meta(epoch: str) -> dict[str, Any]:
    return {
        "lastUpdated": epoch,
        "security": [
            {
                "system": SECURITY_SYSTEM,
                "code": "HTEST",
                "display": "test health data",
            }
        ],
    }


def build_capability(
    source: dict[str, Any], resource_types: list[str]
) -> dict[str, Any]:
    epoch = source["epoch"]
    namespace = uuid.UUID(source["namespace"])
    return {
        "resourceType": "CapabilityStatement",
        "id": record_guid(namespace, "capability", "static-read-subset"),
        "meta": security_meta(epoch),
        "url": f"{FHIR_BASE}metadata",
        "version": "1.0.0",
        "name": "StaticFhirReadSubset",
        "title": "Static FHIR read-only R4 subset",
        "status": "active",
        "experimental": True,
        "date": epoch,
        "publisher": TENANT_NAME,
        "description": (
            "Synthetic pre-generated FHIR R4 resources on GitHub Pages. "
            "Only listed .json snapshots and paired extensionless/.json "
            "instance files are available."
        ),
        "kind": "instance",
        "software": {"name": "Static FHIR", "version": "1.0.0"},
        "implementation": {
            "description": (
                "Static read-only files; no dynamic search, content negotiation, "
                "history, conditional operations, or FHIR write endpoint."
            ),
            "url": FHIR_BASE,
        },
        "fhirVersion": FHIR_VERSION,
        "format": ["json"],
        "rest": [
            {
                "mode": "server",
                "documentation": (
                    "Instance identities use <ResourceType>/<id> and are published "
                    "as extensionless reads plus .json mirrors. Collection .json "
                    "files are fixed snapshots, not dynamic searches."
                ),
                "security": {
                    "cors": True,
                    "description": "Public synthetic test data; no authentication.",
                },
                "resource": [
                    {
                        "type": resource_type,
                        "interaction": [
                            {
                                "code": "read",
                                "documentation": (
                                    "Pre-generated extensionless identity and .json mirror."
                                ),
                            }
                        ],
                    }
                    for resource_type in resource_types
                ],
            }
        ],
    }


def write_command_schema() -> dict[str, Any]:
    status = {"enum": list(APPOINTMENT_STATUSES)}
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": f"{PAGES_BASE}schemas/fhir-write-1.0.schema.json",
        "title": "Static FHIR write command 1.0",
        "oneOf": [
            {
                "type": "object",
                "additionalProperties": False,
                "required": ["schema", "operation", "entity", "record"],
                "properties": {
                    "schema": {"const": "fhir-write/1.0"},
                    "operation": {"const": "create"},
                    "entity": {"const": "Appointment"},
                    "record": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["patient", "practitioner", "description"],
                        "properties": {
                            "patient": {
                                "type": "string",
                                "minLength": 2,
                                "maxLength": 80,
                                "pattern": NAME_RE.pattern,
                            },
                            "practitioner": {
                                "type": "string",
                                "minLength": 2,
                                "maxLength": 80,
                                "pattern": NAME_RE.pattern,
                            },
                            "description": {
                                "type": "string",
                                "minLength": 2,
                                "maxLength": 160,
                                "pattern": DESCRIPTION_RE.pattern,
                            },
                            "status": {**status, "default": "booked"},
                            "dayOffset": {
                                "type": "integer",
                                "minimum": -366,
                                "maximum": 366,
                                "default": 7,
                            },
                        },
                    },
                },
            },
            {
                "type": "object",
                "additionalProperties": False,
                "required": ["schema", "operation", "entity", "record"],
                "properties": {
                    "schema": {"const": "fhir-write/1.0"},
                    "operation": {"const": "update"},
                    "entity": {"const": "Appointment"},
                    "record": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["id", "status"],
                        "properties": {
                            "id": {
                                "type": "string",
                                "format": "uuid",
                                "pattern": GUID_RE.pattern,
                            },
                            "status": status,
                        },
                    },
                },
            },
        ],
    }


def receipt_schema() -> dict[str, Any]:
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": f"{PAGES_BASE}schemas/fhir-write-receipt-1.0.schema.json",
        "title": "Static FHIR write receipt 1.0",
        "type": "object",
        "additionalProperties": False,
        "required": sorted(RECEIPT_FIELDS),
        "properties": {
            "schema": {"const": "fhir-write-receipt/1.0"},
            "ok": {"const": True},
            "issueIdentity": {"type": "string", "pattern": ISSUE_IDENTITY_RE.pattern},
            "commandHash": {"type": "string", "pattern": HASH_RE.pattern},
            "revision": {"type": "integer", "minimum": 1},
            "operation": {"enum": ["create", "update"]},
            "entity": {"const": "Appointment"},
            "resource": {
                "type": "object",
                "additionalProperties": False,
                "required": sorted(RECEIPT_RESOURCE_FIELDS),
                "properties": {
                    "resourceType": {"const": "Appointment"},
                    "id": {
                        "type": "string",
                        "format": "uuid",
                        "pattern": GUID_RE.pattern,
                    },
                    "sourceKey": {"type": "string", "pattern": KEY_RE.pattern},
                    "status": {"enum": list(APPOINTMENT_STATUSES)},
                    "previousStatus": {
                        "anyOf": [
                            {"type": "null"},
                            {"enum": list(APPOINTMENT_STATUSES)},
                        ]
                    },
                    "description": {"type": "string"},
                },
            },
            "urls": {
                "type": "object",
                "additionalProperties": False,
                "required": sorted(RECEIPT_URL_FIELDS),
                "properties": {
                    name: {"type": "string", "format": "uri"}
                    for name in sorted(RECEIPT_URL_FIELDS)
                },
            },
        },
    }


def rejection_schema() -> dict[str, Any]:
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": f"{PAGES_BASE}schemas/fhir-write-rejection-1.0.schema.json",
        "title": "Static FHIR write rejection 1.0",
        "type": "object",
        "additionalProperties": False,
        "required": ["schema", "ok", "stage", "code", "message", "issueIdentity"],
        "properties": {
            "schema": {"const": "fhir-write-rejection/1.0"},
            "ok": {"const": False},
            "stage": {
                "enum": ["parse", "validate", "apply", "persist", "internal"]
            },
            "code": {
                "type": "string",
                "pattern": r"^[a-z0-9]+(?:-[a-z0-9]+)*$",
            },
            "message": {"type": "string", "minLength": 1, "maxLength": 500},
            "issueIdentity": {
                "anyOf": [
                    {"type": "null"},
                    {"type": "string", "pattern": ISSUE_IDENTITY_RE.pattern},
                ]
            },
        },
    }


def registry_schema() -> dict[str, Any]:
    sha256 = {"type": "string", "pattern": "^[0-9a-f]{64}$"}
    relative_path = {
        "type": "string",
        "minLength": 1,
        "pattern": r"^(?!/)(?!.*(?:^|/)\.\.(?:/|$)).+$",
    }
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "Static simulator registry 1.0",
        "type": "object",
        "additionalProperties": False,
        "required": [
            "$schema",
            "schema",
            "profile",
            "name",
            "revision",
            "epoch",
            "synthetic",
            "license",
            "bases",
            "mediaTypes",
            "files",
            "contracts",
            "joins",
            "extensions",
        ],
        "properties": {
            "$schema": {"type": "string", "format": "uri-reference"},
            "schema": {"const": "static-simulator-registry/1.0"},
            "profile": {
                "type": "string",
                "pattern": r"^static-[a-z0-9-]+/1\.0$",
            },
            "name": {"type": "string", "minLength": 1},
            "revision": {
                "oneOf": [
                    {"type": "integer", "minimum": 1},
                    {"type": "string", "minLength": 1},
                ]
            },
            "epoch": {"type": "string", "format": "date-time"},
            "synthetic": {"const": True},
            "license": {
                "type": "object",
                "additionalProperties": False,
                "required": ["spdx", "path"],
                "properties": {
                    "spdx": {"const": "MIT"},
                    "path": relative_path,
                },
            },
            "bases": {
                "type": "object",
                "additionalProperties": False,
                "required": ["repository", "pages", "raw", "api"],
                "properties": {
                    key: {"type": "string", "format": "uri"}
                    for key in ("repository", "pages", "raw", "api")
                },
            },
            "mediaTypes": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "semanticJson",
                    "pagesJson",
                    "rawJson",
                    "semanticSchema",
                ],
                "properties": {
                    key: {"type": "string", "minLength": 1}
                    for key in (
                        "semanticJson",
                        "pagesJson",
                        "rawJson",
                        "semanticSchema",
                    )
                },
            },
            "files": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": [
                        "path",
                        "sourcePath",
                        "bytes",
                        "count",
                        "sha256",
                        "semanticMediaType",
                        "pagesMediaType",
                        "rawMediaType",
                        "pagesUrl",
                        "rawUrl",
                    ],
                    "properties": {
                        "path": relative_path,
                        "sourcePath": relative_path,
                        "bytes": {"type": "integer", "minimum": 0},
                        "count": {
                            "oneOf": [
                                {"type": "integer", "minimum": 0},
                                {"type": "null"},
                            ]
                        },
                        "sha256": sha256,
                        "semanticMediaType": {"type": "string", "minLength": 1},
                        "pagesMediaType": {"type": "string", "minLength": 1},
                        "rawMediaType": {"type": "string", "minLength": 1},
                        "pagesUrl": {"type": "string", "format": "uri"},
                        "rawUrl": {"type": "string", "format": "uri"},
                    },
                },
            },
            "contracts": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": [
                        "name",
                        "version",
                        "kind",
                        "path",
                        "sha256",
                    ],
                    "properties": {
                        "name": {"type": "string", "minLength": 1},
                        "version": {"type": "string", "minLength": 1},
                        "kind": {"type": "string", "minLength": 1},
                        "path": relative_path,
                        "sha256": sha256,
                    },
                },
            },
            "joins": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": [
                        "name",
                        "sourceCollection",
                        "sourceField",
                        "targetRepository",
                        "targetCollection",
                        "targetField",
                        "targetUrl",
                        "cardinality",
                        "description",
                    ],
                    "properties": {
                        "name": {"type": "string", "minLength": 1},
                        "sourceCollection": {"type": "string", "minLength": 1},
                        "sourceField": {"type": "string", "minLength": 1},
                        "targetRepository": {"type": "string", "minLength": 1},
                        "targetCollection": {"type": "string", "minLength": 1},
                        "targetField": {"type": "string", "minLength": 1},
                        "targetUrl": {"type": "string", "format": "uri"},
                        "cardinality": {"type": "string", "minLength": 1},
                        "description": {"type": "string", "minLength": 1},
                    },
                },
            },
            "extensions": {
                "type": "object",
                "additionalProperties": True,
            },
        },
    }


def cross_dataset_joins() -> list[dict[str, Any]]:
    return [
        {
            "name": "riverbend-d365-accountid",
            "sourceCollection": "Organization",
            "sourceField": (
                f"identifier[system='{D365_ACCOUNT_SYSTEM}'].value"
            ),
            "targetRepository": "kody-w/static-dynamics-365",
            "targetCollection": "accounts",
            "targetField": "accountid",
            "targetUrl": f"{D365_API_BASE}accounts.json",
            "cardinality": "one-to-one",
            "description": (
                "Stable UUID join for the synthetic Riverbend organization."
            ),
        },
        {
            "name": "aster-lane-d365-systemuserid",
            "sourceCollection": "Practitioner",
            "sourceField": (
                f"identifier[system='{D365_USER_SYSTEM}'].value"
            ),
            "targetRepository": "kody-w/static-dynamics-365",
            "targetCollection": "systemusers",
            "targetField": "systemuserid",
            "targetUrl": f"{D365_API_BASE}systemusers.json",
            "cardinality": "one-to-one",
            "description": (
                "Stable UUID joins for the ten shared synthetic staff identities."
            ),
        },
    ]


def validate_registry_shape(registry: dict[str, Any]) -> None:
    if set(registry) != REGISTRY_ROOT_FIELDS:
        raise BuildError("registry root keys do not match the shared core")
    if set(registry["license"]) != {"spdx", "path"}:
        raise BuildError("registry license keys do not match the shared core")
    if set(registry["bases"]) != {"repository", "pages", "raw", "api"}:
        raise BuildError("registry base keys do not match the shared core")
    if set(registry["mediaTypes"]) != {
        "semanticJson",
        "pagesJson",
        "rawJson",
        "semanticSchema",
    }:
        raise BuildError("registry media type keys do not match the shared core")
    for entry in registry["files"]:
        if set(entry) != REGISTRY_FILE_FIELDS:
            raise BuildError("registry file keys do not match the shared core")
    for entry in registry["contracts"]:
        if set(entry) != REGISTRY_CONTRACT_FIELDS:
            raise BuildError("registry contract keys do not match the shared core")
    for entry in registry["joins"]:
        if set(entry) != REGISTRY_JOIN_FIELDS:
            raise BuildError("registry join keys do not match the shared core")


def source_revision(source: dict[str, Any]) -> str:
    normalized = dict(source)
    for field in (
        "organizations",
        "practitioners",
        "patients",
        "appointments",
        "claims",
    ):
        normalized[field] = sorted(
            source[field], key=lambda item: item["key"]
        )
    digest = hashlib.sha256(canonical_json(normalized).encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


def build_outputs(source: dict[str, Any]) -> dict[Path, bytes]:
    try:
        validate_source(source)
        resources = build_resources(source)
        epoch_datetime = parse_utc(source["epoch"])
        validate_resources(resources, epoch_datetime)
    except BuildError:
        raise
    except (KeyError, TypeError, ValueError, OverflowError) as error:
        raise BuildError(
            f"source cannot be expanded safely: {type(error).__name__}"
        ) from error
    namespace = uuid.UUID(source["namespace"])
    epoch = source["epoch"]

    outputs: dict[Path, bytes] = {}
    artifact_meta: dict[Path, tuple[int | None, str]] = {}

    def add_json(
        path: Path,
        value: Any,
        *,
        count: int | None,
        semantic_media_type: str,
    ) -> None:
        outputs[path] = canonical_json(value).encode("utf-8")
        artifact_meta[path] = (count, semantic_media_type)

    def add_mirror(
        path: Path,
        payload: bytes,
        *,
        count: int | None,
        semantic_media_type: str,
    ) -> None:
        outputs[path] = payload
        artifact_meta[path] = (count, semantic_media_type)

    for resource_type, records in resources.items():
        bundle = {
            "resourceType": "Bundle",
            "id": record_guid(namespace, "bundle", resource_type),
            "meta": security_meta(epoch),
            "type": "searchset",
            "timestamp": epoch,
            "total": len(records),
            "link": [
                {
                    "relation": "self",
                    "url": f"{FHIR_BASE}{resource_type}.json",
                }
            ],
            "entry": [
                {
                    "fullUrl": f"{FHIR_BASE}{resource_type}/{record['id']}",
                    "resource": record,
                    "search": {"mode": "match"},
                }
                for record in records
            ],
        }
        add_json(
            FHIR_ROOT / f"{resource_type}.json",
            bundle,
            count=len(records),
            semantic_media_type=SEMANTIC_JSON,
        )
        for record in records:
            json_path = FHIR_ROOT / resource_type / f"{record['id']}.json"
            add_json(
                json_path,
                record,
                count=1,
                semantic_media_type=SEMANTIC_JSON,
            )
            add_mirror(
                FHIR_ROOT / resource_type / record["id"],
                outputs[json_path],
                count=1,
                semantic_media_type=SEMANTIC_JSON,
            )

    capability = build_capability(source, sorted(resources))
    capability_path = FHIR_ROOT / "metadata.json"
    add_json(
        capability_path,
        capability,
        count=1,
        semantic_media_type=SEMANTIC_JSON,
    )
    add_mirror(
        FHIR_ROOT / "metadata",
        outputs[capability_path],
        count=1,
        semantic_media_type=SEMANTIC_JSON,
    )
    add_json(
        SCHEMA_ROOT / "fhir-write-1.0.schema.json",
        write_command_schema(),
        count=None,
        semantic_media_type=SEMANTIC_SCHEMA,
    )
    add_json(
        SCHEMA_ROOT / "fhir-write-receipt-1.0.schema.json",
        receipt_schema(),
        count=None,
        semantic_media_type=SEMANTIC_SCHEMA,
    )
    add_json(
        SCHEMA_ROOT / "fhir-write-rejection-1.0.schema.json",
        rejection_schema(),
        count=None,
        semantic_media_type=SEMANTIC_SCHEMA,
    )
    add_json(
        SCHEMA_ROOT / "static-simulator-registry-1.0.schema.json",
        registry_schema(),
        count=None,
        semantic_media_type=SEMANTIC_SCHEMA,
    )
    outputs[SITE_ROOT / ".nojekyll"] = b""

    inventory: list[dict[str, Any]] = []
    for path in sorted(artifact_meta, key=lambda item: item.as_posix()):
        payload = outputs[path]
        count, semantic_media_type = artifact_meta[path]
        public_path = path.relative_to(SITE_ROOT).as_posix()
        inventory.append(
            {
                "path": public_path,
                "sourcePath": f"site/{public_path}",
                "bytes": len(payload),
                "count": count,
                "sha256": hashlib.sha256(payload).hexdigest(),
                "semanticMediaType": semantic_media_type,
                "pagesMediaType": (
                    PAGES_JSON
                    if path.suffix == ".json"
                    else "application/octet-stream"
                ),
                "rawMediaType": RAW_JSON,
                "pagesUrl": f"{PAGES_BASE}{public_path}",
                "rawUrl": f"{RAW_BASE}site/{public_path}",
            }
        )

    inventory_by_path = {entry["path"]: entry for entry in inventory}
    contract_specs = [
        (
            "static-simulator-registry",
            "1.0",
            "json-schema",
            "schemas/static-simulator-registry-1.0.schema.json",
        ),
        (
            "fhir-write-command",
            "1.0",
            "json-schema",
            "schemas/fhir-write-1.0.schema.json",
        ),
        (
            "fhir-write-receipt",
            "1.0",
            "json-schema",
            "schemas/fhir-write-receipt-1.0.schema.json",
        ),
        (
            "fhir-write-rejection",
            "1.0",
            "json-schema",
            "schemas/fhir-write-rejection-1.0.schema.json",
        ),
        (
            "static-fhir-capability",
            "1.0.0",
            "fhir-capability-statement",
            "fhir/metadata.json",
        ),
    ]
    contracts = [
        {
            "name": name,
            "version": version,
            "kind": kind,
            "path": path,
            "sha256": inventory_by_path[path]["sha256"],
        }
        for name, version, kind, path in contract_specs
    ]

    registry = {
        "$schema": (
            f"{PAGES_BASE}schemas/static-simulator-registry-1.0.schema.json"
        ),
        "schema": "static-simulator-registry/1.0",
        "profile": "static-fhir/1.0",
        "name": REPO_SLUG,
        "revision": source_revision(source),
        "epoch": epoch,
        "synthetic": True,
        "license": {
            "spdx": "MIT",
            "path": "LICENSE",
        },
        "bases": {
            "repository": REPOSITORY_URL,
            "pages": PAGES_BASE,
            "raw": RAW_BASE,
            "api": FHIR_BASE,
        },
        "mediaTypes": {
            "semanticJson": SEMANTIC_JSON,
            "pagesJson": PAGES_JSON,
            "rawJson": RAW_JSON,
            "semanticSchema": SEMANTIC_SCHEMA,
        },
        "files": inventory,
        "contracts": contracts,
        "joins": cross_dataset_joins(),
        "extensions": {
            "fhirVersion": FHIR_VERSION,
            "tenant": source["tenant"],
            "canonicalIdentifierBase": TENANT_BASE_URL + "/",
            "sourceNamespace": RELEASED_NAMESPACE,
            "sourceKeySystem": SOURCE_KEY_SYSTEM,
            "generatedFrom": ["data/source.json", "build.py"],
            "sourceRevision": source["revision"],
            "counts": {
                resource_type: len(records)
                for resource_type, records in sorted(resources.items())
            },
            "collections": {
                resource_type: f"{FHIR_BASE}{resource_type}.json"
                for resource_type in sorted(resources)
            },
            "capabilityStatement": f"{FHIR_BASE}metadata",
            "documentation": f"{REPOSITORY_URL}/blob/main/API.md",
            "readSemantics": {
                "readOnly": True,
                "dynamicSearch": False,
                "contentNegotiation": False,
                "identityTemplate": "{api}{ResourceType}/{id}",
                "jsonMirrorTemplate": "{api}{ResourceType}/{id}.json",
                "collectionSnapshotTemplate": "{api}{ResourceType}.json",
            },
            "goldenIdentityCount": len(GOLDEN_IDENTITIES),
        },
    }
    validate_registry_shape(registry)
    registry_payload = canonical_json(registry).encode("utf-8")
    outputs[ROOT / "registry.json"] = registry_payload
    outputs[SITE_ROOT / "registry.json"] = registry_payload
    return outputs


def load_source(path: Path = SOURCE_PATH) -> dict[str, Any]:
    try:
        source = strict_json_loads(path.read_text(encoding="utf-8"), str(path))
    except BuildError:
        raise
    except OSError as error:
        raise BuildError(f"cannot load {path}: {error}") from error
    if not isinstance(source, dict):
        raise BuildError("source root must be an object")
    return source


def generated_managed_paths() -> set[Path]:
    paths = {ROOT / "registry.json", SITE_ROOT / "registry.json"}
    for managed_root in (FHIR_ROOT, SCHEMA_ROOT):
        if managed_root.exists():
            paths.update(path for path in managed_root.rglob("*") if path.is_file())
    return {path.resolve() for path in paths}


def check_outputs(outputs: dict[Path, bytes]) -> list[str]:
    drift: list[str] = []
    for path, expected in sorted(outputs.items(), key=lambda item: item[0].as_posix()):
        try:
            actual = path.read_bytes()
        except FileNotFoundError:
            drift.append(f"missing: {path.relative_to(ROOT)}")
            continue
        if actual != expected:
            drift.append(f"drift: {path.relative_to(ROOT)}")
    expected_managed = {
        path.resolve()
        for path in outputs
        if path in (ROOT / "registry.json", SITE_ROOT / "registry.json")
        or FHIR_ROOT in path.parents
        or SCHEMA_ROOT in path.parents
    }
    for path in sorted(generated_managed_paths()):
        if path not in expected_managed:
            drift.append(f"stale: {path.relative_to(ROOT)}")
    return drift


def write_outputs(outputs: dict[Path, bytes]) -> None:
    staging = ROOT / ".build-staging"
    if staging.exists():
        shutil.rmtree(staging)
    try:
        staged: list[tuple[Path, Path]] = []
        for destination, payload in sorted(
            outputs.items(), key=lambda item: item[0].as_posix()
        ):
            temporary = staging / destination.relative_to(ROOT)
            temporary.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_bytes(payload)
            staged.append((temporary, destination))
        for temporary, destination in staged:
            destination.parent.mkdir(parents=True, exist_ok=True)
            os.replace(temporary, destination)
        expected_managed = {
            path.resolve()
            for path in outputs
            if path in (ROOT / "registry.json", SITE_ROOT / "registry.json")
            or FHIR_ROOT in path.parents
            or SCHEMA_ROOT in path.parents
        }
        for path in sorted(generated_managed_paths()):
            if path not in expected_managed:
                path.unlink()
        for directory in sorted(
            (
                path
                for managed_root in (FHIR_ROOT, SCHEMA_ROOT)
                for path in managed_root.rglob("*")
                if path.is_dir()
            ),
            key=lambda path: len(path.parts),
            reverse=True,
        ):
            try:
                directory.rmdir()
            except OSError:
                pass
    finally:
        if staging.exists():
            shutil.rmtree(staging)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="compare generated bytes with committed outputs without writing",
    )
    args = parser.parse_args(argv)
    try:
        outputs = build_outputs(load_source())
    except BuildError as error:
        print(f"build error: {error}", file=sys.stderr)
        return 2
    if args.check:
        drift = check_outputs(outputs)
        if drift:
            print("\n".join(drift), file=sys.stderr)
            return 1
        print(f"verified {len(outputs)} deterministic generated files")
        return 0
    write_outputs(outputs)
    print(f"wrote {len(outputs)} deterministic generated files")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
