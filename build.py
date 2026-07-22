#!/usr/bin/env python3
"""Build deterministic static FHIR R4-subset fixtures using only Python stdlib.

Expands the compact authored truth in ``data/source.json`` into full FHIR
searchset Bundles under ``site/fhir/``. Every identifier is UUIDv5 derived
from a fixed namespace, every timestamp is an offset from a fixed epoch —
no wall clock, no randomness. ``python3 build.py --check`` rebuilds in
memory and fails on any byte difference against the committed outputs.

Independently authored FHIR R4 subset; all data synthetic. FHIR is an open
HL7 standard; this project is not affiliated with or endorsed by HL7.
"""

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
FHIR_ROOT = ROOT / "site" / "fhir"
REPO_SLUG = "static-fhir"

TENANT_NAME = "Riverbend Medical Group"
TENANT_BASE_URL = "https://fhir.riverbendmedical.example"

APPOINTMENT_STATUSES = ("booked", "fulfilled", "cancelled")
CLAIM_STATUSES = ("active", "cancelled", "draft", "entered-in-error")
CLAIM_USES = ("claim", "preauthorization", "predetermination")
GENDERS = ("male", "female", "other", "unknown")
ORG_TYPES = ("prov", "pay")
QUALIFICATIONS = {
    "MD": "Doctor of Medicine",
    "DO": "Doctor of Osteopathy",
    "NP": "Nurse Practitioner",
    "PA": "Physician Assistant",
    "RN": "Registered Nurse",
    "LPN": "Licensed Practical Nurse",
    "EMT": "Emergency Medical Technician",
}
SERVICE_CODE_RE = re.compile(r"^RMG-[A-Z]{2,6}(?:-[A-Z]{2,6})?$")
UTC_PATTERN = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{3})?(?:Z|[+-]\d{2}:\d{2})$"
)
MAX_SAFE_INTEGER = 9_007_199_254_740_991

TERMINOLOGY = "http://terminology.hl7.org/CodeSystem"
SERVICE_SYSTEM = f"{TENANT_BASE_URL}/CodeSystem/service-codes"
OUTCOME_EXTENSION = f"{TENANT_BASE_URL}/StructureDefinition/adjudication-outcome"


class BuildError(ValueError):
    """Raised when deterministic source or generated data is invalid."""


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


def parse_utc(value: str) -> datetime:
    if not isinstance(value, str) or not UTC_PATTERN.fullmatch(value):
        raise BuildError(f"datetime must include an explicit UTC offset: {value!r}")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise BuildError(f"datetime is not a real calendar value: {value!r}") from error
    if parsed.tzinfo is None:
        raise BuildError(f"datetime has no offset: {value!r}")
    return parsed.astimezone(timezone.utc)


def iso(value: datetime) -> str:
    return (
        value.astimezone(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def record_guid(namespace: uuid.UUID, entity: str, logical_key: str) -> str:
    return str(uuid.uuid5(namespace, f"{REPO_SLUG}/{entity}/{logical_key}"))


def money(cents: int) -> dict[str, Any]:
    return {"value": round(cents / 100, 2), "currency": "USD"}


def validate_json_value(value: Any, path: str = "$") -> None:
    if value is None or isinstance(value, (str, bool)):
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
            validate_json_value(item, f"{path}.{key}")
        return
    raise BuildError(f"{path} contains non-JSON value of type {type(value).__name__}")


def require_object(value: Any, path: str, fields: set[str]) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != fields:
        raise BuildError(f"{path} fields do not match the source contract")
    return value


def require_string(value: Any, path: str, *, maximum: int = 200) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise BuildError(f"{path} must be a non-empty trimmed string")
    if len(value) > maximum:
        raise BuildError(f"{path} is longer than {maximum} characters")
    return value


def require_index(value: Any, path: str, size: int) -> int:
    if type(value) is not int or not 0 <= value < size:
        raise BuildError(f"{path} must be an integer index from 0 through {size - 1}")
    return value


def validate_source(source: dict[str, Any]) -> None:
    validate_json_value(source)
    require_object(
        source,
        "source",
        {
            "epoch",
            "namespace",
            "tenant",
            "organizations",
            "practitioners",
            "patients",
            "appointments",
            "claims",
        },
    )
    require_string(source["epoch"], "source.epoch", maximum=40)
    epoch = parse_utc(source["epoch"])
    if iso(epoch) != source["epoch"]:
        raise BuildError("epoch must be canonical UTC with millisecond precision")
    namespace = require_string(source["namespace"], "source.namespace", maximum=36)
    try:
        parsed_namespace = uuid.UUID(namespace)
    except (ValueError, AttributeError) as error:
        raise BuildError("namespace must be a UUID") from error
    if str(parsed_namespace) != namespace:
        raise BuildError("namespace must be a canonical lowercase UUID")
    tenant = require_object(source["tenant"], "source.tenant", {"name", "baseUrl"})
    if require_string(tenant["name"], "source.tenant.name") != TENANT_NAME:
        raise BuildError("tenant name does not match the public fixture contract")
    if require_string(tenant["baseUrl"], "source.tenant.baseUrl") != TENANT_BASE_URL:
        raise BuildError("tenant base URL does not match the public fixture contract")

    organizations = source["organizations"]
    if not isinstance(organizations, list) or len(organizations) < 3:
        raise BuildError("source must define the provider and at least two payers")
    org_names: set[str] = set()
    for index, row in enumerate(organizations):
        if not isinstance(row, list) or len(row) != 2:
            raise BuildError(f"organization source row {index} is malformed")
        name = require_string(row[0], f"source.organizations[{index}][0]")
        org_type = require_string(row[1], f"source.organizations[{index}][1]", maximum=4)
        if org_type not in ORG_TYPES:
            raise BuildError(f"organization type must be one of {ORG_TYPES}")
        if name.casefold() in org_names:
            raise BuildError(f"duplicate organization name: {name}")
        org_names.add(name.casefold())
    if organizations[0][0] != TENANT_NAME or organizations[0][1] != "prov":
        raise BuildError("organizations[0] must be the Riverbend Medical Group provider")
    if not any(row[1] == "pay" for row in organizations[1:]):
        raise BuildError("source must define at least one payer organization")

    practitioners = source["practitioners"]
    if not isinstance(practitioners, list) or len(practitioners) < 4:
        raise BuildError("source must define at least four practitioners")
    person_names: set[str] = set()
    for index, row in enumerate(practitioners):
        if not isinstance(row, list) or len(row) != 4:
            raise BuildError(f"practitioner source row {index} is malformed")
        given = require_string(row[0], f"source.practitioners[{index}][0]", maximum=80)
        family = require_string(row[1], f"source.practitioners[{index}][1]", maximum=80)
        require_string(row[2], f"source.practitioners[{index}][2]")
        qualification = require_string(
            row[3], f"source.practitioners[{index}][3]", maximum=4
        )
        if qualification not in QUALIFICATIONS:
            raise BuildError(
                f"practitioner qualification must be one of {sorted(QUALIFICATIONS)}"
            )
        full = f"{given} {family}".casefold()
        if full in person_names:
            raise BuildError(f"duplicate practitioner name: {given} {family}")
        person_names.add(full)

    patients = source["patients"]
    if not isinstance(patients, list) or not patients:
        raise BuildError("source must define at least one patient")
    for index, row in enumerate(patients):
        if not isinstance(row, list) or len(row) != 7:
            raise BuildError(f"patient source row {index} is malformed")
        given = require_string(row[0], f"source.patients[{index}][0]", maximum=80)
        family = require_string(row[1], f"source.patients[{index}][1]", maximum=80)
        gender = require_string(row[2], f"source.patients[{index}][2]", maximum=10)
        if gender not in GENDERS:
            raise BuildError(f"patient gender must be one of {GENDERS}")
        if type(row[3]) is not int or not 1900 <= row[3] <= 2020:
            raise BuildError(f"patient birth year is invalid at row {index}")
        require_string(row[4], f"source.patients[{index}][4]")
        region = require_string(row[5], f"source.patients[{index}][5]", maximum=2)
        postal = require_string(row[6], f"source.patients[{index}][6]", maximum=10)
        if not re.fullmatch(r"[A-Z]{2}", region):
            raise BuildError(f"patient region is invalid at row {index}")
        if not re.fullmatch(r"\d{5}", postal):
            raise BuildError(f"patient postal code is invalid at row {index}")
        full = f"{given} {family}".casefold()
        if full in person_names:
            raise BuildError(f"duplicate person name: {given} {family}")
        person_names.add(full)

    appointments = source["appointments"]
    if not isinstance(appointments, list) or not appointments:
        raise BuildError("source must define at least one appointment")
    for index, row in enumerate(appointments):
        if not isinstance(row, list) or len(row) != 5:
            raise BuildError(f"appointment source row {index} is malformed")
        require_index(row[0], f"source.appointments[{index}][0]", len(patients))
        require_index(row[1], f"source.appointments[{index}][1]", len(practitioners))
        status = require_string(row[2], f"source.appointments[{index}][2]", maximum=20)
        if status not in APPOINTMENT_STATUSES:
            raise BuildError(
                f"appointment status must be one of {APPOINTMENT_STATUSES}"
            )
        require_string(row[3], f"source.appointments[{index}][3]")
        if type(row[4]) is not int or not -366 <= row[4] <= 366:
            raise BuildError(f"appointment day offset is invalid at row {index}")

    claims = source["claims"]
    if not isinstance(claims, list) or not claims:
        raise BuildError("source must define at least one claim")
    for index, row in enumerate(claims):
        if not isinstance(row, list) or len(row) != 7:
            raise BuildError(f"claim source row {index} is malformed")
        require_index(row[0], f"source.claims[{index}][0]", len(patients))
        status = require_string(row[1], f"source.claims[{index}][1]", maximum=20)
        if status not in CLAIM_STATUSES:
            raise BuildError(f"claim status must be one of {CLAIM_STATUSES}")
        use = require_string(row[2], f"source.claims[{index}][2]", maximum=20)
        if use not in CLAIM_USES:
            raise BuildError(f"claim use must be one of {CLAIM_USES}")
        code = require_string(row[3], f"source.claims[{index}][3]", maximum=20)
        if not SERVICE_CODE_RE.fullmatch(code):
            raise BuildError(f"claim service code is invalid at row {index}: {code!r}")
        require_string(row[4], f"source.claims[{index}][4]")
        if type(row[5]) is not int or not 0 < row[5] <= 100_000_000:
            raise BuildError(f"claim amount must be positive integer cents at row {index}")
        if type(row[6]) is not int or not -1 <= row[6] < len(appointments):
            raise BuildError(f"claim appointment index is invalid at row {index}")


def person_reference(resource_type: str, resource: dict[str, Any]) -> dict[str, str]:
    name = resource["name"][0]
    display = f"{name['given'][0]} {name['family']}"
    return {"display": display, "reference": f"{resource_type}/{resource['id']}"}


def build_resources(source: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    namespace = uuid.UUID(source["namespace"])
    epoch = parse_utc(source["epoch"])

    organizations: list[dict[str, Any]] = []
    for index, (name, org_type) in enumerate(source["organizations"]):
        type_display = "Healthcare Provider" if org_type == "prov" else "Payer"
        stem = re.sub(r"[^a-z0-9]", "", name.lower())[:24]
        organizations.append(
            {
                "resourceType": "Organization",
                "id": record_guid(namespace, "organization", str(index)),
                "meta": {"lastUpdated": iso(epoch - timedelta(days=90 - index))},
                "identifier": [
                    {
                        "system": f"{TENANT_BASE_URL}/identifier/organization",
                        "value": f"RMG-ORG-{1001 + index:04d}",
                    }
                ],
                "active": True,
                "name": name,
                "type": [
                    {
                        "coding": [
                            {
                                "system": f"{TERMINOLOGY}/organization-type",
                                "code": org_type,
                                "display": type_display,
                            }
                        ]
                    }
                ],
                "telecom": [
                    {
                        "system": "phone",
                        "value": f"+1-458-555-{100 + index:04d}",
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
                        "line": [f"{400 + index * 120} Riverbend Parkway"],
                        "city": "Alder Creek",
                        "state": "OR",
                        "postalCode": "97400",
                        "country": "United States",
                    }
                ],
            }
        )
    provider = organizations[0]
    payers = [row for row in organizations if row["type"][0]["coding"][0]["code"] == "pay"]

    practitioners: list[dict[str, Any]] = []
    for index, (given, family, title, qualification) in enumerate(
        source["practitioners"]
    ):
        record: dict[str, Any] = {
            "resourceType": "Practitioner",
            "id": record_guid(namespace, "practitioner", str(index)),
            "meta": {
                "lastUpdated": iso(epoch - timedelta(days=60 - index, hours=index % 7))
            },
            "identifier": [
                {
                    "system": f"{TENANT_BASE_URL}/identifier/clinician-id",
                    "value": f"RMG-CL-{1001 + index:04d}",
                }
            ],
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
                    "value": f"+1-971-555-{100 + index:04d}",
                    "use": "work",
                },
            ],
            "qualification": [
                {
                    "code": {
                        "coding": [
                            {
                                "system": f"{TERMINOLOGY}/v2-0360",
                                "code": qualification,
                                "display": QUALIFICATIONS[qualification],
                            }
                        ],
                        "text": title,
                    }
                }
            ],
        }
        practitioners.append(record)

    patients: list[dict[str, Any]] = []
    for index, (given, family, gender, birth_year, city, region, postal) in enumerate(
        source["patients"]
    ):
        birth_month = 1 + (index * 5) % 12
        birth_day = 1 + (index * 7) % 28
        patients.append(
            {
                "resourceType": "Patient",
                "id": record_guid(namespace, "patient", str(index)),
                "meta": {
                    "lastUpdated": iso(
                        epoch - timedelta(days=30 - index % 28, hours=index % 11)
                    )
                },
                "identifier": [
                    {
                        "system": f"{TENANT_BASE_URL}/identifier/mrn",
                        "value": f"RMG-MRN-{2401 + index:04d}",
                    }
                ],
                "active": True,
                "name": [{"use": "official", "family": family, "given": [given]}],
                "telecom": [
                    {
                        "system": "phone",
                        "value": f"+1-503-555-{100 + index:04d}",
                        "use": "home",
                    },
                    {
                        "system": "email",
                        "value": f"{given.lower()}.{family.lower()}@patientmail.example",
                        "use": "home",
                    },
                ],
                "gender": gender,
                "birthDate": f"{birth_year:04d}-{birth_month:02d}-{birth_day:02d}",
                "address": [
                    {
                        "use": "home",
                        "line": [f"{110 + index * 23} Chestnut Lane"],
                        "city": city,
                        "state": region,
                        "postalCode": postal,
                        "country": "United States",
                    }
                ],
                "managingOrganization": {
                    "display": provider["name"],
                    "reference": f"Organization/{provider['id']}",
                },
            }
        )

    coverages: list[dict[str, Any]] = []
    for index, patient in enumerate(patients):
        payer = payers[index % len(payers)]
        patient_ref = person_reference("Patient", patient)
        coverages.append(
            {
                "resourceType": "Coverage",
                "id": record_guid(namespace, "coverage", str(index)),
                "meta": {
                    "lastUpdated": iso(epoch - timedelta(days=45 - index % 30))
                },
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
                "subscriberId": f"RMG-MEM-{57013 + index * 13:05d}",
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
                    "start": iso(epoch - timedelta(days=365 - index)),
                    "end": iso(epoch + timedelta(days=180 + index)),
                },
                "payor": [
                    {
                        "display": payer["name"],
                        "reference": f"Organization/{payer['id']}",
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
        )

    appointments: list[dict[str, Any]] = []
    for index, (patient_index, practitioner_index, status, description, day_offset) in (
        enumerate(source["appointments"])
    ):
        patient = patients[patient_index]
        practitioner = practitioners[practitioner_index]
        start = epoch + timedelta(
            days=day_offset, hours=(9 + index % 7) - 12, minutes=30 * (index % 2)
        )
        end = start + timedelta(minutes=30 + 15 * (index % 3))
        record: dict[str, Any] = {
            "resourceType": "Appointment",
            "id": record_guid(namespace, "appointment", str(index)),
            "meta": {
                "lastUpdated": iso(epoch - timedelta(hours=48 - index))
            },
            "status": status,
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
            "description": description,
            "start": iso(start),
            "end": iso(end),
            "created": iso(epoch - timedelta(days=abs(day_offset) + 7)),
            "participant": [
                {
                    "actor": person_reference("Patient", patient),
                    "required": "required",
                    "status": "declined" if status == "cancelled" else "accepted",
                },
                {
                    "actor": person_reference("Practitioner", practitioner),
                    "required": "required",
                    "status": "accepted",
                },
            ],
        }
        if status == "cancelled":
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

    claims: list[dict[str, Any]] = []
    for index, (
        patient_index,
        status,
        use,
        service_code,
        service_display,
        amount_cents,
        appointment_index,
    ) in enumerate(source["claims"]):
        patient = patients[patient_index]
        coverage = coverages[patient_index]
        payer_reference = coverage["payor"][0]
        created = epoch - timedelta(days=20 - index, hours=index % 5)
        if appointment_index >= 0:
            serviced_date = appointments[appointment_index]["start"][:10]
        else:
            serviced_date = iso(epoch - timedelta(days=25 - index))[:10]
        record = {
            "resourceType": "Claim",
            "id": record_guid(namespace, "claim", str(index)),
            "meta": {"lastUpdated": iso(epoch - timedelta(hours=72 - index * 2))},
            "identifier": [
                {
                    "system": f"{TENANT_BASE_URL}/identifier/claim",
                    "value": f"RMG-CLM-{260101 + index:06d}",
                }
            ],
            "status": status,
            "type": {
                "coding": [
                    {
                        "system": f"{TERMINOLOGY}/claim-type",
                        "code": "professional",
                        "display": "Professional",
                    }
                ]
            },
            "use": use,
            "patient": person_reference("Patient", patient),
            "created": iso(created),
            "insurer": dict(payer_reference),
            "provider": {
                "display": provider["name"],
                "reference": f"Organization/{provider['id']}",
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
                    "coverage": {"reference": f"Coverage/{coverage['id']}"},
                }
            ],
            "item": [
                {
                    "sequence": 1,
                    "productOrService": {
                        "coding": [
                            {
                                "system": SERVICE_SYSTEM,
                                "code": service_code,
                                "display": service_display,
                            }
                        ]
                    },
                    "servicedDate": serviced_date,
                    "unitPrice": money(amount_cents),
                    "net": money(amount_cents),
                }
            ],
            "total": money(amount_cents),
        }
        supporting_info: list[dict[str, Any]] = []
        if appointment_index >= 0:
            supporting_info.append(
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
                        "reference": (
                            f"Appointment/{appointments[appointment_index]['id']}"
                        )
                    },
                }
            )
        if use == "preauthorization" and status == "cancelled":
            record["extension"] = [
                {"url": OUTCOME_EXTENSION, "valueCode": "denied"}
            ]
            supporting_info.append(
                {
                    "sequence": len(supporting_info) + 1,
                    "category": {
                        "coding": [
                            {
                                "system": f"{TERMINOLOGY}/claiminformationcategory",
                                "code": "info",
                                "display": "Information",
                            }
                        ]
                    },
                    "valueString": (
                        "Denied: prior authorization was not on file before the "
                        "scheduled service date. The linked appointment was "
                        "deferred while authorization is resubmitted."
                    ),
                }
            )
        if supporting_info:
            record["supportingInfo"] = supporting_info
        claims.append(record)

    return {
        "Patient": patients,
        "Practitioner": practitioners,
        "Organization": organizations,
        "Appointment": appointments,
        "Claim": claims,
        "Coverage": coverages,
    }


def validate_resources(resources: dict[str, list[dict[str, Any]]]) -> None:
    ids: dict[str, set[str]] = {
        resource_type: {record["id"] for record in records}
        for resource_type, records in resources.items()
    }
    all_ids = [record["id"] for records in resources.values() for record in records]
    if len(all_ids) != len(set(all_ids)):
        raise BuildError("resource ids are not globally unique")

    def check_reference(reference: str, path: str) -> None:
        resource_type, _, resource_id = reference.partition("/")
        if resource_type not in ids or resource_id not in ids[resource_type]:
            raise BuildError(f"{path} does not resolve within the dataset: {reference}")

    for index, appointment in enumerate(resources["Appointment"]):
        for position, participant in enumerate(appointment["participant"]):
            check_reference(
                participant["actor"]["reference"],
                f"Appointment[{index}].participant[{position}]",
            )
    for index, claim in enumerate(resources["Claim"]):
        check_reference(claim["patient"]["reference"], f"Claim[{index}].patient")
        check_reference(claim["provider"]["reference"], f"Claim[{index}].provider")
        check_reference(claim["insurer"]["reference"], f"Claim[{index}].insurer")
        for position, insurance in enumerate(claim["insurance"]):
            check_reference(
                insurance["coverage"]["reference"],
                f"Claim[{index}].insurance[{position}]",
            )
        for position, info in enumerate(claim.get("supportingInfo", ())):
            if "valueReference" in info:
                check_reference(
                    info["valueReference"]["reference"],
                    f"Claim[{index}].supportingInfo[{position}]",
                )
    for index, coverage in enumerate(resources["Coverage"]):
        check_reference(coverage["beneficiary"]["reference"], f"Coverage[{index}].beneficiary")
        check_reference(coverage["subscriber"]["reference"], f"Coverage[{index}].subscriber")
        for position, payor in enumerate(coverage["payor"]):
            check_reference(payor["reference"], f"Coverage[{index}].payor[{position}]")
    for index, patient in enumerate(resources["Patient"]):
        check_reference(
            patient["managingOrganization"]["reference"],
            f"Patient[{index}].managingOrganization",
        )


def build_outputs(source: dict[str, Any]) -> dict[Path, bytes]:
    validate_source(source)
    namespace = uuid.UUID(source["namespace"])
    epoch = source["epoch"]
    resources = build_resources(source)
    validate_resources(resources)

    outputs: dict[Path, bytes] = {}
    for resource_type, records in resources.items():
        bundle = {
            "resourceType": "Bundle",
            "id": record_guid(namespace, "bundle", resource_type),
            "meta": {"lastUpdated": epoch},
            "type": "searchset",
            "total": len(records),
            "link": [
                {
                    "relation": "self",
                    "url": f"{TENANT_BASE_URL}/{resource_type}",
                }
            ],
            "entry": [
                {
                    "fullUrl": f"{TENANT_BASE_URL}/{resource_type}/{record['id']}",
                    "resource": record,
                    "search": {"mode": "match"},
                }
                for record in records
            ],
        }
        outputs[FHIR_ROOT / f"{resource_type}.json"] = canonical_json(bundle).encode(
            "utf-8"
        )

    registry_entries = []
    for path, payload in sorted(outputs.items(), key=lambda item: item[0].as_posix()):
        registry_entries.append(
            {
                "path": path.relative_to(ROOT).as_posix(),
                "bytes": len(payload),
                "sha256": hashlib.sha256(payload).hexdigest(),
                "count": len(resources[path.stem]),
            }
        )
    registry = {
        "schemaVersion": 1,
        "generatedFrom": ["data/source.json"],
        "epoch": epoch,
        "tenant": source["tenant"],
        "counts": {
            resource_type: len(records)
            for resource_type, records in sorted(resources.items())
        },
        "files": registry_entries,
    }
    outputs[ROOT / "registry.json"] = canonical_json(registry).encode("utf-8")
    site_registry = {
        **registry,
        "files": [
            {**entry, "path": entry["path"].removeprefix("site/")}
            for entry in registry_entries
        ],
    }
    outputs[ROOT / "site" / "registry.json"] = canonical_json(site_registry).encode(
        "utf-8"
    )
    return outputs


def load_source() -> dict[str, Any]:
    try:
        with SOURCE_PATH.open("r", encoding="utf-8") as handle:
            source = json.load(
                handle,
                parse_constant=lambda value: (_ for _ in ()).throw(
                    BuildError(f"source contains non-finite JSON number {value}")
                ),
            )
    except BuildError:
        raise
    except (OSError, json.JSONDecodeError) as error:
        raise BuildError(
            f"cannot load {SOURCE_PATH.relative_to(ROOT)}: {error}"
        ) from error
    if not isinstance(source, dict):
        raise BuildError("source root must be an object")
    return source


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
    expected_fhir = {
        path.resolve() for path in outputs if path.parent == FHIR_ROOT
    }
    if FHIR_ROOT.exists():
        for path in sorted(FHIR_ROOT.glob("*.json")):
            if path.resolve() not in expected_fhir:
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
