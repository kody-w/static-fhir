#!/usr/bin/env python3
"""Write API bridge — GitHub Issues in, deterministic FHIR fixtures out.

The read API is static JSON on GitHub Pages. Writes arrive as GitHub
Issues carrying a fenced ```json command. This processor validates the
command, mutates ``data/source.json`` (the authored truth), and the
workflow then reruns ``build.py`` (deterministic expansion), runs the
test suite, commits, and Pages redeploys — so a write becomes globally
readable in about a minute. Near-real-time CRUD with no server.

Command shape (issue body, inside a ```json fence):

    {
      "schema": "fhir-write/1.0",
      "operation": "create",              // create | update
      "entity": "Appointment",
      "record": {
        "patient": "Nora Kowalski",       // full patient name on file
        "practitioner": "Priya Raghavan", // full practitioner name on file
        "description": "Follow-up visit",
        "status": "booked",               // booked | fulfilled | cancelled
        "dayOffset": 7                    // days relative to the fixed epoch
      }
    }

Update addresses an Appointment by its ``id`` (the UUIDv5 the read API
serves) and changes only ``status``:

    {
      "schema": "fhir-write/1.0",
      "operation": "update",
      "entity": "Appointment",
      "record": {
        "id": "<appointment uuid>",
        "status": "fulfilled"
      }
    }

Simulator policy (v1): create Appointment and update Appointment.status
only. Everything else is rejected with a clear error.

Usage:
  python3 scripts/process_write_issue.py --event-path "$GITHUB_EVENT_PATH"
  python3 scripts/process_write_issue.py --test '{"schema": ...}'
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE_PATH = ROOT / "data" / "source.json"

WRITE_SCHEMA = "fhir-write/1.0"
TITLE_PREFIX = "[FHIR]"
APPOINTMENT_STATUSES = ("booked", "fulfilled", "cancelled")
NAME_RE = re.compile(r"^[A-Za-z][A-Za-z .'\-]{1,79}$")
DESCRIPTION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 .,'&()\-]{1,159}$")


class WriteError(ValueError):
    pass


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def extract_command(body: str) -> dict:
    match = re.search(r"```json\s*\n(.*?)```", body or "", re.DOTALL)
    if not match:
        raise WriteError("No ```json fenced command found in the issue body")
    try:
        command = json.loads(match.group(1))
    except json.JSONDecodeError as exc:
        raise WriteError(f"Command is not valid JSON: {exc}") from exc
    if not isinstance(command, dict) or command.get("schema") != WRITE_SCHEMA:
        raise WriteError(f"Command schema must be '{WRITE_SCHEMA}'")
    return command


def record_guid(source: dict, entity: str, index: int) -> str:
    namespace = uuid.UUID(source["namespace"])
    return str(uuid.uuid5(namespace, f"static-fhir/{entity}/{index}"))


def person_index(rows: list, full_name: str, label: str) -> int:
    wanted = full_name.casefold()
    for index, row in enumerate(rows):
        if f"{row[0]} {row[1]}".casefold() == wanted:
            return index
    known = ", ".join(f"{row[0]} {row[1]}" for row in rows[:8])
    raise WriteError(f"Unknown {label} '{full_name}'. Known {label}s include: {known}, ...")


def valid_status(value, default: str | None = None) -> str:
    if value is None and default is not None:
        return default
    if value not in APPOINTMENT_STATUSES:
        raise WriteError(f"status must be one of {list(APPOINTMENT_STATUSES)}")
    return value


def create_appointment(source: dict, record: dict) -> dict:
    patient_name = record.get("patient")
    if not isinstance(patient_name, str) or not NAME_RE.match(patient_name.strip()):
        raise WriteError("'patient' must be the full name of a patient on file")
    practitioner_name = record.get("practitioner")
    if not isinstance(practitioner_name, str) or not NAME_RE.match(
        practitioner_name.strip()
    ):
        raise WriteError("'practitioner' must be the full name of a practitioner on file")
    description = record.get("description")
    if not isinstance(description, str) or not DESCRIPTION_RE.match(description.strip()):
        raise WriteError(
            "'description' must be 2-160 chars of letters, digits, spaces, "
            "or . , ' & ( ) -"
        )
    status = valid_status(record.get("status"), default="booked")
    day_offset = record.get("dayOffset", 7)
    if type(day_offset) is not int or not -366 <= day_offset <= 366:
        raise WriteError("'dayOffset' must be an integer between -366 and 366")

    patient_idx = person_index(source["patients"], patient_name.strip(), "patient")
    practitioner_idx = person_index(
        source["practitioners"], practitioner_name.strip(), "practitioner"
    )
    index = len(source["appointments"])
    source["appointments"].append(
        [patient_idx, practitioner_idx, status, description.strip(), day_offset]
    )
    return {
        "entity": "Appointment",
        "operation": "create",
        "id": record_guid(source, "appointment", index),
        "status": status,
        "description": description.strip(),
        "patient": f"{source['patients'][patient_idx][0]} {source['patients'][patient_idx][1]}",
        "practitioner": (
            f"{source['practitioners'][practitioner_idx][0]} "
            f"{source['practitioners'][practitioner_idx][1]}"
        ),
    }


def update_appointment(source: dict, record: dict) -> dict:
    appointment_id = str(record.get("id", "")).strip().lower()
    if not appointment_id:
        raise WriteError("update addresses an Appointment by 'id'")
    index = next(
        (
            candidate
            for candidate in range(len(source["appointments"]))
            if record_guid(source, "appointment", candidate) == appointment_id
        ),
        None,
    )
    if index is None:
        raise WriteError(f"No Appointment with id {appointment_id}")
    status = valid_status(record.get("status"))
    row = source["appointments"][index]
    previous = row[2]
    if previous == status:
        raise WriteError(f"Appointment is already '{status}'")
    row[2] = status
    return {
        "entity": "Appointment",
        "operation": "update",
        "id": appointment_id,
        "changed": ["status"],
        "previous_status": previous,
        "status": status,
        "description": row[3],
    }


HANDLERS = {
    ("create", "Appointment"): create_appointment,
    ("update", "Appointment"): update_appointment,
}


def process(command: dict) -> dict:
    operation = command.get("operation")
    entity = command.get("entity")
    record = command.get("record")
    if not isinstance(record, dict):
        raise WriteError("'record' must be an object")
    handler = HANDLERS.get((operation, entity))
    if handler is None:
        supported = ", ".join(f"{op} {ent}" for op, ent in sorted(HANDLERS))
        raise WriteError(
            f"Unsupported operation '{operation} {entity}'. Supported: {supported}"
        )
    source = load_json(SOURCE_PATH)
    receipt = handler(source, record)
    save_json(SOURCE_PATH, source)
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    if "/" in repository:
        owner, name = repository.split("/", 1)
        receipt["read_url"] = f"https://{owner}.github.io/{name}/fhir/Appointment.json"
    else:
        receipt["read_url"] = "fhir/Appointment.json"
    return receipt


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--event-path")
    parser.add_argument("--test")
    args = parser.parse_args()

    try:
        if args.test:
            command = json.loads(args.test)
        else:
            event = load_json(Path(args.event_path or os.environ["GITHUB_EVENT_PATH"]))
            issue = event.get("issue", {})
            title = issue.get("title", "")
            if not title.startswith(TITLE_PREFIX):
                print(json.dumps({"skipped": f"title lacks {TITLE_PREFIX} prefix"}))
                return 0
            command = extract_command(issue.get("body", ""))
        receipt = process(command)
    except (WriteError, KeyError, json.JSONDecodeError) as exc:
        error = {"ok": False, "error": str(exc)}
        print(json.dumps(error, indent=2))
        output = os.environ.get("GITHUB_OUTPUT")
        if output:
            with open(output, "a", encoding="utf-8") as fh:
                fh.write("ok=false\n")
                fh.write(f"receipt={json.dumps(error)}\n")
        return 1

    receipt["ok"] = True
    print(json.dumps(receipt, indent=2))
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as fh:
            fh.write("ok=true\n")
            fh.write(f"receipt={json.dumps(receipt)}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
