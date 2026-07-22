from __future__ import annotations

import contextlib
import copy
import importlib.util
import io
import json
import os
import shutil
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "write_processor", ROOT / "scripts" / "process_write_issue.py"
)
assert SPEC and SPEC.loader
processor = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(processor)

WORK_ROOT = ROOT / ".test-work"
ISSUE_IDENTITY = (
    "github:repository:123456:R_repoNode:issue:I_issueNode"
)


def create_command(**overrides):
    command = {
        "schema": "fhir-write/1.0",
        "operation": "create",
        "entity": "Appointment",
        "record": {
            "patient": "Nora Kowalski",
            "practitioner": "Priya Raghavan",
            "description": "Follow-up visit",
        },
    }
    command.update(overrides)
    return command


class WriteProcessorTests(unittest.TestCase):
    def setUp(self) -> None:
        if WORK_ROOT.exists():
            shutil.rmtree(WORK_ROOT)
        WORK_ROOT.mkdir()
        self.source_path = WORK_ROOT / "source.json"
        shutil.copyfile(ROOT / "data" / "source.json", self.source_path)

    def tearDown(self) -> None:
        if WORK_ROOT.exists():
            shutil.rmtree(WORK_ROOT)

    def event(self, command=None):
        command = command or create_command()
        return {
            "action": "labeled",
            "label": {"name": "write-approved"},
            "issue": {
                "id": 987654,
                "node_id": "I_issueNode",
                "number": 42,
                "state": "open",
                "title": "[FHIR] create appointment",
                "body": "Request\n\n```json\n"
                + json.dumps(command)
                + "\n```\n",
            },
            "repository": {
                "id": 123456,
                "node_id": "R_repoNode",
                "full_name": "owner/repository",
            },
        }

    def test_exact_command_keys_and_types_are_required(self) -> None:
        invalid = []
        top_extra = create_command()
        top_extra["extra"] = True
        invalid.append(top_extra)
        record_extra = create_command()
        record_extra["record"]["extra"] = True
        invalid.append(record_extra)
        bool_offset = create_command()
        bool_offset["record"]["dayOffset"] = True
        invalid.append(bool_offset)
        missing = create_command()
        del missing["record"]["patient"]
        invalid.append(missing)
        invalid.append(create_command(schema=1))
        for command in invalid:
            with self.subTest(command=command):
                with self.assertRaises(processor.WriteError):
                    processor.validate_command(command)

    def test_fence_parser_is_exact_line_based_and_allows_only_one_fence(self) -> None:
        valid = "Prose\n```json\n" + json.dumps(create_command()) + "\n```\n"
        self.assertEqual(processor.extract_command(valid), create_command())
        invalid_bodies = (
            "prefix ```json\n{}\n```",
            "````json\n{}\n````",
            "```json \n{}\n```",
            "```json\n{}\n``` trailing",
            "```json\n{}\n```\n```json\n{}\n```",
            "```json\n{\"description\":\"```\"}\n```",
        )
        for body in invalid_bodies:
            with self.subTest(body=body):
                with self.assertRaises(processor.WriteError):
                    processor.extract_command(body)

    def test_duplicate_keys_and_surrogates_are_structured_rejections(self) -> None:
        duplicate = (
            '```json\n{"schema":"fhir-write/1.0","schema":"fhir-write/1.0",'
            '"operation":"create","entity":"Appointment","record":{}}\n```'
        )
        with self.assertRaises(processor.WriteError) as caught:
            processor.extract_command(duplicate)
        self.assertEqual(caught.exception.code, "duplicate-json-key")
        surrogate = (
            '```json\n{"schema":"fhir-write/1.0","operation":"create",'
            '"entity":"Appointment","record":{"patient":"Nora Kowalski",'
            '"practitioner":"Priya Raghavan","description":"\\ud800"}}\n```'
        )
        with self.assertRaises(processor.WriteError) as caught:
            processor.extract_command(surrogate)
        self.assertEqual(caught.exception.code, "invalid-unicode")
        with self.assertRaises(processor.WriteError) as caught:
            processor.extract_command("\ud800\n```json\n{}\n```")
        self.assertEqual(caught.exception.code, "invalid-unicode")

    def test_event_identity_uses_only_immutable_repository_and_issue_ids(self) -> None:
        command, identity = processor.event_command(self.event())
        self.assertEqual(command, create_command())
        self.assertEqual(identity, ISSUE_IDENTITY)
        renamed = self.event()
        renamed["repository"]["full_name"] = "renamed/elsewhere"
        renamed["issue"]["number"] = 999
        self.assertEqual(processor.event_command(renamed)[1], ISSUE_IDENTITY)

    def test_event_rejects_wrong_gate_or_malformed_node_identity(self) -> None:
        mutations = [
            lambda event: event.__setitem__("action", "edited"),
            lambda event: event["label"].__setitem__("name", "approved"),
            lambda event: event["issue"].__setitem__("state", "closed"),
            lambda event: event["issue"].__setitem__("title", "FHIR create"),
            lambda event: event["repository"].__setitem__("id", "123"),
            lambda event: event["repository"].__setitem__("node_id", "bad node"),
            lambda event: event["issue"].__setitem__("node_id", None),
        ]
        for mutate in mutations:
            event = self.event()
            mutate(event)
            with self.subTest(event=event):
                with self.assertRaises(processor.WriteError):
                    processor.event_command(event)

    def test_persistent_ledger_returns_exact_receipt_for_exact_replay(self) -> None:
        command = create_command()
        receipt, replay, changed = processor.process(
            command, ISSUE_IDENTITY, source_path=self.source_path
        )
        self.assertFalse(replay)
        self.assertTrue(changed)
        first_bytes = self.source_path.read_bytes()
        source = processor.load_source(self.source_path)
        self.assertEqual(source["writeReceipts"][ISSUE_IDENTITY]["receipt"], receipt)
        self.assertEqual(source["revision"], 2)
        self.assertFalse(receipt["urls"]["resource"].endswith(".json"))
        self.assertIn(".json?revision=", receipt["urls"]["cacheBustedResource"])
        second, replay, changed = processor.process(
            copy.deepcopy(command), ISSUE_IDENTITY, source_path=self.source_path
        )
        self.assertTrue(replay)
        self.assertFalse(changed)
        self.assertEqual(second, receipt)
        self.assertEqual(self.source_path.read_bytes(), first_bytes)
        self.assertFalse(list(WORK_ROOT.glob(".*.tmp")))

    def test_changed_replay_is_rejected_without_mutation(self) -> None:
        processor.process(
            create_command(), ISSUE_IDENTITY, source_path=self.source_path
        )
        before = self.source_path.read_bytes()
        changed = create_command()
        changed["record"]["description"] = "Different follow-up visit"
        with self.assertRaises(processor.WriteError) as caught:
            processor.process(changed, ISSUE_IDENTITY, source_path=self.source_path)
        self.assertEqual(caught.exception.code, "changed-replay")
        self.assertEqual(self.source_path.read_bytes(), before)

    def test_update_uses_key_derived_id_and_accepts_noop(self) -> None:
        source = processor.load_source(self.source_path)
        row = source["appointments"][0]
        resource_id = processor.appointment_id(source, row["key"])
        command = {
            "schema": "fhir-write/1.0",
            "operation": "update",
            "entity": "Appointment",
            "record": {"id": resource_id, "status": row["status"]},
        }
        receipt, replay, changed = processor.process(
            command,
            "github:repository:123456:R_repoNode:issue:I_other",
            source_path=self.source_path,
        )
        self.assertFalse(replay)
        self.assertFalse(changed)
        self.assertEqual(receipt["resource"]["id"], resource_id)
        self.assertEqual(receipt["revision"], source["revision"])

    def test_atomic_write_fsyncs_directory_and_failure_preserves_source(self) -> None:
        value = processor.load_source(self.source_path)
        with mock.patch.object(
            processor,
            "fsync_directory",
            wraps=processor.fsync_directory,
        ) as fsync_directory:
            processor.atomic_write_json(self.source_path, value)
        fsync_directory.assert_called_once_with(self.source_path.parent)
        before = self.source_path.read_bytes()
        with mock.patch.object(
            processor.os, "replace", side_effect=OSError("blocked")
        ):
            with self.assertRaises(processor.WriteError) as caught:
                processor.atomic_write_json(self.source_path, value)
        self.assertEqual(caught.exception.code, "persist-failed")
        self.assertEqual(self.source_path.read_bytes(), before)
        self.assertFalse(list(WORK_ROOT.glob(".*.tmp")))

    def test_test_mode_is_strict_and_never_writes_source(self) -> None:
        before = (ROOT / "data" / "source.json").read_bytes()
        duplicate = (
            '{"schema":"fhir-write/1.0","schema":"fhir-write/1.0",'
            '"operation":"create","entity":"Appointment","record":{}}'
        )
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            result = processor.main(["--test", duplicate])
        self.assertEqual(result, 1)
        rejection = json.loads(output.getvalue())
        self.assertEqual(rejection["code"], "duplicate-json-key")
        self.assertEqual((ROOT / "data" / "source.json").read_bytes(), before)

    def test_github_output_failure_is_structured_and_nonzero(self) -> None:
        output = io.StringIO()
        command = json.dumps(create_command(), separators=(",", ":"))
        with mock.patch.dict(
            os.environ, {"GITHUB_OUTPUT": str(WORK_ROOT)}, clear=False
        ), contextlib.redirect_stdout(output):
            result = processor.main(["--test", command])
        self.assertEqual(result, 1)
        rejection = json.loads(output.getvalue())
        self.assertEqual(rejection["code"], "output-failed")
        self.assertEqual(rejection["stage"], "internal")

    def test_stdout_failure_is_recorded_as_structured_nonzero_output(self) -> None:
        class BrokenStdout:
            def write(self, _value):
                raise OSError("closed")

            def flush(self):
                raise OSError("closed")

        output_path = WORK_ROOT / "github-output"
        command = json.dumps(create_command(), separators=(",", ":"))
        with mock.patch.dict(
            os.environ, {"GITHUB_OUTPUT": str(output_path)}, clear=False
        ), mock.patch.object(processor.sys, "stdout", BrokenStdout()):
            result = processor.main(["--test", command])
        self.assertEqual(result, 1)
        receipts = [
            json.loads(line.removeprefix("receipt="))
            for line in output_path.read_text(encoding="utf-8").splitlines()
            if line.startswith("receipt=")
        ]
        self.assertEqual(receipts[-1]["code"], "stdout-failed")
        self.assertFalse(receipts[-1]["ok"])

    def test_rejection_shape_is_structured(self) -> None:
        error = processor.WriteError(
            "invalid-field", "Bad field", stage="validate"
        )
        self.assertEqual(
            error.rejection(ISSUE_IDENTITY),
            {
                "schema": "fhir-write-rejection/1.0",
                "ok": False,
                "stage": "validate",
                "code": "invalid-field",
                "message": "Bad field",
                "issueIdentity": ISSUE_IDENTITY,
            },
        )


if __name__ == "__main__":
    unittest.main()
