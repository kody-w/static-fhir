#!/usr/bin/env python3
"""Validate one approved Issues write command and update deterministic source."""

from __future__ import annotations

import argparse
import copy
import errno
import hashlib
import json
import os
import re
import stat
import sys
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import build as fixture_build  # noqa: E402

SOURCE_PATH = ROOT / "data" / "source.json"
WRITE_SCHEMA = "fhir-write/1.0"
RECEIPT_SCHEMA = "fhir-write-receipt/1.0"
REJECTION_SCHEMA = "fhir-write-rejection/1.0"
TITLE_PREFIX = "[FHIR]"
APPROVAL_LABEL = "write-approved"
APPOINTMENT_STATUSES = ("booked", "fulfilled", "cancelled")
NAME_RE = re.compile(r"^[A-Za-z][A-Za-z .'\-]{1,79}$")
DESCRIPTION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 .,'&()\-]{1,159}$")
ISSUE_IDENTITY_RE = fixture_build.ISSUE_IDENTITY_RE
MAX_ISSUE_BODY_BYTES = 65_536
COMMAND_FIELDS = {"schema", "operation", "entity", "record"}
CREATE_FIELDS = {"patient", "practitioner", "description"}
CREATE_OPTIONAL_FIELDS = {"status", "dayOffset"}
UPDATE_FIELDS = {"id", "status"}


class WriteError(ValueError):
    """Expected parse, validation, application, or persistence rejection."""

    def __init__(self, code: str, message: str, *, stage: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.stage = stage

    def rejection(self, issue_identity: str | None) -> dict[str, Any]:
        return {
            "schema": REJECTION_SCHEMA,
            "ok": False,
            "stage": self.stage,
            "code": self.code,
            "message": self.message,
            "issueIdentity": issue_identity,
        }


def reject(
    code: str, message: str, *, stage: str = "validate"
) -> WriteError:
    return WriteError(code, message, stage=stage)


def strict_json(payload: str, label: str) -> Any:
    try:
        value = fixture_build.strict_json_loads(payload, label)
        fixture_build.validate_json_value(value)
        return value
    except fixture_build.BuildError as error:
        if "duplicate JSON object key" in str(error):
            code = "duplicate-json-key"
        elif "surrogate" in str(error):
            code = "invalid-unicode"
        else:
            code = "invalid-json"
        raise reject(code, str(error), stage="parse") from error


def load_json(path: Path, label: str) -> Any:
    try:
        payload = path.read_text(encoding="utf-8")
    except OSError as error:
        raise reject("read-failed", f"Cannot read {label}: {error}", stage="internal") from error
    return strict_json(payload, label)


def exact_keys(
    value: Any,
    expected: set[str],
    path: str,
    *,
    optional: set[str] | None = None,
) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise reject("wrong-type", f"{path} must be an object")
    optional = optional or set()
    actual = set(value)
    missing = expected - actual
    extra = actual - expected - optional
    if missing or extra:
        raise reject(
            "wrong-keys",
            f"{path} has wrong keys; missing={sorted(missing)}, extra={sorted(extra)}",
        )
    return value


def canonical_command_hash(command: dict[str, Any]) -> str:
    payload = fixture_build.compact_canonical(command).encode("utf-8")
    return "sha256:" + hashlib.sha256(payload).hexdigest()


def extract_command(body: str) -> dict[str, Any]:
    if not isinstance(body, str):
        raise reject("wrong-type", "Issue body must be a string", stage="parse")
    try:
        body_size = len(body.encode("utf-8"))
    except UnicodeEncodeError as error:
        raise reject(
            "invalid-unicode",
            "Issue body contains an unpaired Unicode surrogate",
            stage="parse",
        ) from error
    if body_size > MAX_ISSUE_BODY_BYTES:
        raise reject(
            "body-too-large",
            f"Issue body exceeds {MAX_ISSUE_BODY_BYTES} UTF-8 bytes",
            stage="parse",
        )
    lines = body.splitlines()
    marker_lines = [
        index for index, line in enumerate(lines) if "```" in line
    ]
    if not marker_lines:
        raise reject(
            "missing-command",
            "No ```json fenced command found in the issue body",
            stage="parse",
        )
    if len(marker_lines) != 2:
        raise reject(
            "multiple-or-malformed-fences",
            "Issue body must contain exactly one two-marker fenced code block",
            stage="parse",
        )
    opening, closing = marker_lines
    if (
        lines[opening] != "```json"
        or lines[closing] != "```"
        or closing <= opening + 1
    ):
        raise reject(
            "malformed-fence",
            "Fence lines must be exactly ```json and ``` on separate lines",
            stage="parse",
        )
    command = strict_json("\n".join(lines[opening + 1 : closing]), "write command")
    if not isinstance(command, dict):
        raise reject("wrong-type", "Write command must be a JSON object")
    validate_command(command)
    return command


def validate_trimmed_string(
    value: Any,
    path: str,
    pattern: re.Pattern[str],
    message: str,
) -> str:
    if not isinstance(value, str) or value != value.strip() or not pattern.fullmatch(value):
        raise reject("invalid-field", f"{path} {message}")
    return value


def validate_status(value: Any, path: str) -> str:
    if not isinstance(value, str) or value not in APPOINTMENT_STATUSES:
        raise reject(
            "invalid-status",
            f"{path} must be one of {list(APPOINTMENT_STATUSES)}",
        )
    return value


def validate_command(command: Any) -> dict[str, Any]:
    command = exact_keys(command, COMMAND_FIELDS, "command")
    if command["schema"] != WRITE_SCHEMA:
        raise reject(
            "unsupported-schema",
            f"command.schema must be exactly '{WRITE_SCHEMA}'",
        )
    if command["entity"] != "Appointment":
        raise reject(
            "unsupported-operation",
            "Only create Appointment and update Appointment are supported",
        )
    operation = command["operation"]
    record = command["record"]
    if operation == "create":
        record = exact_keys(
            record,
            CREATE_FIELDS,
            "command.record",
            optional=CREATE_OPTIONAL_FIELDS,
        )
        validate_trimmed_string(
            record["patient"],
            "command.record.patient",
            NAME_RE,
            "must be a 2-80 character full name using the documented characters",
        )
        validate_trimmed_string(
            record["practitioner"],
            "command.record.practitioner",
            NAME_RE,
            "must be a 2-80 character full name using the documented characters",
        )
        validate_trimmed_string(
            record["description"],
            "command.record.description",
            DESCRIPTION_RE,
            "must be 2-160 characters using the documented characters",
        )
        if "status" in record:
            validate_status(record["status"], "command.record.status")
        if "dayOffset" in record:
            offset = record["dayOffset"]
            if type(offset) is not int or not -366 <= offset <= 366:
                raise reject(
                    "invalid-day-offset",
                    "command.record.dayOffset must be an integer from -366 through 366",
                )
    elif operation == "update":
        record = exact_keys(record, UPDATE_FIELDS, "command.record")
        appointment_id = record["id"]
        if not isinstance(appointment_id, str):
            raise reject("invalid-id", "command.record.id must be a UUIDv5 string")
        try:
            parsed = uuid.UUID(appointment_id)
        except (ValueError, AttributeError) as error:
            raise reject("invalid-id", "command.record.id must be a UUIDv5 string") from error
        if str(parsed) != appointment_id or parsed.version != 5:
            raise reject(
                "invalid-id",
                "command.record.id must be a canonical lowercase UUIDv5 string",
            )
        validate_status(record["status"], "command.record.status")
    else:
        raise reject(
            "unsupported-operation",
            "Only create Appointment and update Appointment are supported",
        )
    return command


def validate_issue_identity(identity: Any) -> str:
    if not isinstance(identity, str) or not ISSUE_IDENTITY_RE.fullmatch(identity):
        raise reject(
            "invalid-issue-identity",
            (
                "Issue identity must contain the immutable repository database "
                "id/node_id and issue node_id"
            ),
        )
    return identity


def event_command(event: Any) -> tuple[dict[str, Any], str]:
    if not isinstance(event, dict):
        raise reject("invalid-event", "GitHub event root must be an object", stage="parse")
    if event.get("action") != "labeled":
        raise reject(
            "wrong-event",
            "Write processing requires the issues.labeled event",
            stage="validate",
        )
    label = event.get("label")
    if not isinstance(label, dict) or label.get("name") != APPROVAL_LABEL:
        raise reject(
            "wrong-label",
            f"Write processing requires the exact '{APPROVAL_LABEL}' label event",
        )
    issue = event.get("issue")
    if not isinstance(issue, dict):
        raise reject("invalid-event", "GitHub event issue must be an object", stage="parse")
    if issue.get("state") != "open":
        raise reject("closed-issue", "Write issue must still be open")
    title = issue.get("title")
    if not isinstance(title, str) or not title.startswith(TITLE_PREFIX):
        raise reject(
            "wrong-title",
            f"Write issue title must start with the exact prefix '{TITLE_PREFIX}'",
        )
    repository = event.get("repository")
    if not isinstance(repository, dict):
        raise reject(
            "invalid-event", "GitHub event repository must be an object"
        )
    repository_id = repository.get("id")
    repository_node_id = repository.get("node_id")
    issue_node_id = issue.get("node_id")
    if type(repository_id) is not int or repository_id < 1:
        raise reject(
            "invalid-event", "GitHub repository id must be a positive integer"
        )
    for value, label_name in (
        (repository_node_id, "repository node_id"),
        (issue_node_id, "issue node_id"),
    ):
        if (
            not isinstance(value, str)
            or not value
            or not re.fullmatch(r"[A-Za-z0-9_=-]+", value)
        ):
            raise reject(
                "invalid-event", f"GitHub {label_name} is missing or malformed"
            )
    identity = validate_issue_identity(
        "github:repository:"
        f"{repository_id}:{repository_node_id}:issue:{issue_node_id}"
    )
    command = extract_command(issue.get("body"))
    return command, identity


def load_source(path: Path) -> dict[str, Any]:
    source = load_json(path, "source data")
    if not isinstance(source, dict):
        raise reject("invalid-source", "Source data root must be an object", stage="internal")
    try:
        fixture_build.validate_source(source)
    except fixture_build.BuildError as error:
        raise reject("invalid-source", str(error), stage="internal") from error
    return source


def person_key(rows: list[dict[str, Any]], full_name: str, label: str) -> str:
    wanted = full_name.casefold()
    for row in rows:
        if f"{row['given']} {row['family']}".casefold() == wanted:
            return row["key"]
    known = ", ".join(
        f"{row['given']} {row['family']}"
        for row in sorted(rows, key=lambda item: item["key"])[:8]
    )
    raise reject(
        f"unknown-{label}",
        f"Unknown {label} '{full_name}'. Known {label}s include: {known}, ...",
        stage="apply",
    )


def appointment_id(source: dict[str, Any], source_key: str) -> str:
    return fixture_build.record_guid(
        uuid.UUID(source["namespace"]), "appointment", source_key
    )


def create_appointment(
    source: dict[str, Any],
    record: dict[str, Any],
    issue_identity: str,
    command_hash: str,
) -> tuple[dict[str, Any], str | None, bool]:
    patient_key = person_key(source["patients"], record["patient"], "patient")
    practitioner_key = person_key(
        source["practitioners"], record["practitioner"], "practitioner"
    )
    digest = hashlib.sha256(
        f"{issue_identity}\0{command_hash}".encode("utf-8")
    ).hexdigest()[:24]
    source_key = f"write-{digest}"
    if any(row["key"] == source_key for row in source["appointments"]):
        raise reject(
            "source-key-collision",
            "Derived appointment source key already exists",
            stage="apply",
        )
    status = record.get("status", "booked")
    source["appointments"].append(
        {
            "key": source_key,
            "patient": patient_key,
            "practitioner": practitioner_key,
            "status": status,
            "description": record["description"],
            "dayOffset": record.get("dayOffset", 7),
        }
    )
    row = source["appointments"][-1]
    return row, None, True


def update_appointment(
    source: dict[str, Any],
    record: dict[str, Any],
    _issue_identity: str,
    _command_hash: str,
) -> tuple[dict[str, Any], str | None, bool]:
    wanted_id = record["id"]
    row = next(
        (
            candidate
            for candidate in source["appointments"]
            if appointment_id(source, candidate["key"]) == wanted_id
        ),
        None,
    )
    if row is None:
        raise reject(
            "not-found",
            f"No Appointment with id {wanted_id}",
            stage="apply",
        )
    previous = row["status"]
    changed = previous != record["status"]
    row["status"] = record["status"]
    return row, previous, changed


HANDLERS = {
    "create": create_appointment,
    "update": update_appointment,
}


def make_receipt(
    source: dict[str, Any],
    command: dict[str, Any],
    issue_identity: str,
    command_hash: str,
    row: dict[str, Any],
    previous_status: str | None,
) -> dict[str, Any]:
    resource_id = appointment_id(source, row["key"])
    resource_url = f"{fixture_build.FHIR_BASE}Appointment/{resource_id}"
    revision_token = f"{source['revision']}-{command_hash.removeprefix('sha256:')[:12]}"
    return {
        "schema": RECEIPT_SCHEMA,
        "ok": True,
        "issueIdentity": issue_identity,
        "commandHash": command_hash,
        "revision": source["revision"],
        "operation": command["operation"],
        "entity": "Appointment",
        "resource": {
            "resourceType": "Appointment",
            "id": resource_id,
            "sourceKey": row["key"],
            "status": row["status"],
            "previousStatus": previous_status,
            "description": row["description"],
        },
        "urls": {
            "collection": (
                f"{fixture_build.FHIR_BASE}Appointment.json"
            ),
            "resource": resource_url,
            "cacheBustedResource": (
                f"{resource_url}.json?revision={revision_token}"
            ),
        },
    }


def fsync_directory(path: Path) -> None:
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError as error:
        if os.name == "nt" and error.errno in (
            errno.EACCES,
            errno.EINVAL,
            errno.ENOTSUP,
        ):
            return
        raise
    try:
        try:
            os.fsync(descriptor)
        except OSError as error:
            if os.name != "nt" or error.errno not in (
                errno.EBADF,
                errno.EINVAL,
                errno.ENOTSUP,
            ):
                raise
    finally:
        os.close(descriptor)


def atomic_write_json(path: Path, value: dict[str, Any]) -> None:
    try:
        payload = fixture_build.canonical_json(value).encode("utf-8")
        mode = stat.S_IMODE(path.stat().st_mode)
    except (OSError, UnicodeError, ValueError) as error:
        raise reject(
            "persist-failed",
            f"Could not prepare strict JSON source bytes: {error}",
            stage="persist",
        ) from error
    temporary: Path | None = None
    descriptor: int | None = None
    try:
        for attempt in range(100):
            candidate = path.with_name(
                f".{path.name}.{os.getpid()}.{attempt}.tmp"
            )
            try:
                descriptor = os.open(
                    candidate,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                    mode,
                )
                temporary = candidate
                break
            except FileExistsError:
                continue
        if descriptor is None or temporary is None:
            raise OSError("could not reserve a sibling temporary file")
        with os.fdopen(descriptor, "wb") as handle:
            descriptor = None
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        temporary = None
        fsync_directory(path.parent)
    except OSError as error:
        if descriptor is not None:
            os.close(descriptor)
        if temporary is not None:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass
        raise reject(
            "persist-failed",
            f"Could not atomically persist validated source: {error}",
            stage="persist",
        ) from error


def process(
    command: dict[str, Any],
    issue_identity: str,
    *,
    source_path: Path = SOURCE_PATH,
    persist: bool = True,
) -> tuple[dict[str, Any], bool, bool]:
    command = validate_command(command)
    issue_identity = validate_issue_identity(issue_identity)
    command_hash = canonical_command_hash(command)
    source = load_source(source_path)
    ledger = source["writeReceipts"]
    old = ledger.get(issue_identity)
    if old is not None:
        if old["commandHash"] != command_hash:
            raise reject(
                "changed-replay",
                (
                    "This issue identity already has a receipt for a different "
                    "canonical command; edits after approval are rejected"
                ),
                stage="apply",
            )
        return copy.deepcopy(old["receipt"]), True, False

    handler = HANDLERS[command["operation"]]
    row, previous_status, resource_changed = handler(
        source,
        command["record"],
        issue_identity,
        command_hash,
    )
    if resource_changed:
        source["revision"] += 1
    receipt = make_receipt(
        source,
        command,
        issue_identity,
        command_hash,
        row,
        previous_status,
    )
    source["writeReceipts"][issue_identity] = {
        "commandHash": command_hash,
        "receipt": receipt,
    }
    try:
        fixture_build.validate_source(source)
        fixture_build.validate_resources(
            fixture_build.build_resources(source),
            fixture_build.parse_utc(source["epoch"]),
        )
    except fixture_build.BuildError as error:
        raise reject("invalid-result", str(error), stage="apply") from error
    if persist:
        atomic_write_json(source_path, source)
    return receipt, False, resource_changed


def write_outputs(
    receipt: dict[str, Any],
    *,
    ok: bool,
    replay: bool = False,
    resource_changed: bool = False,
) -> None:
    output = os.environ.get("GITHUB_OUTPUT")
    if not output:
        return
    compact = json.dumps(
        receipt,
        allow_nan=False,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    )
    try:
        with open(output, "a", encoding="utf-8") as handle:
            handle.write(f"ok={'true' if ok else 'false'}\n")
            handle.write(f"replay={'true' if replay else 'false'}\n")
            handle.write(
                f"resource_changed={'true' if resource_changed else 'false'}\n"
            )
            handle.write(f"receipt={compact}\n")
    except OSError as error:
        raise reject(
            "output-failed",
            f"Could not write GitHub step output: {error}",
            stage="internal",
        ) from error


def print_json(value: dict[str, Any]) -> None:
    try:
        payload = json.dumps(
            value,
            allow_nan=False,
            ensure_ascii=True,
            indent=2,
            sort_keys=True,
        )
        sys.stdout.write(payload + "\n")
        sys.stdout.flush()
    except (OSError, UnicodeError, ValueError) as error:
        raise reject(
            "stdout-failed",
            f"Could not write structured processor output: {error}",
            stage="internal",
        ) from error


def report_failure(error: WriteError, issue_identity: str | None) -> int:
    rejection = error.rejection(issue_identity)
    try:
        print_json(rejection)
    except WriteError:
        pass
    try:
        write_outputs(rejection, ok=False)
    except WriteError:
        pass
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--event-path", type=Path)
    group.add_argument(
        "--test",
        metavar="COMMAND_JSON",
        help="strictly validate and dry-run one command without writing source",
    )
    parser.add_argument(
        "--issue-identity",
        default="github:repository:1:R_test:issue:I_test",
        help=(
            "immutable identity for --test "
            "(default: github:repository:1:R_test:issue:I_test)"
        ),
    )
    args = parser.parse_args(argv)
    issue_identity: str | None = None
    try:
        if args.test is not None:
            command_value = strict_json(args.test, "--test command")
            command = validate_command(command_value)
            issue_identity = validate_issue_identity(args.issue_identity)
            receipt, replay, resource_changed = process(
                command,
                issue_identity,
                persist=False,
            )
        else:
            event = load_json(args.event_path, "GitHub event")
            command, issue_identity = event_command(event)
            receipt, replay, resource_changed = process(command, issue_identity)
        write_outputs(
            receipt,
            ok=True,
            replay=replay,
            resource_changed=resource_changed,
        )
        print_json(receipt)
        return 0
    except WriteError as error:
        return report_failure(error, issue_identity)
    except Exception as error:
        structured = WriteError(
            "unexpected-error",
            f"Unexpected processor failure: {type(error).__name__}",
            stage="internal",
        )
        return report_failure(structured, issue_identity)


if __name__ == "__main__":
    raise SystemExit(main())
