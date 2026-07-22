# Static FHIR — public contract

- Contract version: **2.1**
- FHIR subset: **R4 (4.0.1)**
- Repository: `https://github.com/kody-w/static-fhir`
- Pages base: `https://kody-w.github.io/static-fhir/`
- Raw base: `https://raw.githubusercontent.com/kody-w/static-fhir/main/`
- FHIR API base: `https://kody-w.github.io/static-fhir/fhir/`

The API base is the base for FHIR identities. Pages and raw bases identify
distribution bytes. Fictional canonical identifier systems remain under
`https://fhir.riverbendmedical.example/`; that host is not a live server.

## Static read contract

| Path | Contract |
|------|----------|
| `fhir/<ResourceType>.json` | Fixed `searchset` Bundle snapshot |
| `fhir/<ResourceType>/<id>` | Standard individual resource identity/read |
| `fhir/<ResourceType>/<id>.json` | Byte-identical distribution mirror |
| `fhir/metadata` | CapabilityStatement identity/read |
| `fhir/metadata.json` | Byte-identical CapabilityStatement mirror |
| `registry.json` | Shared-core registry |
| `schemas/*.json` | Registry and write/result JSON Schemas |

Bundle `fullUrl` values are
`https://kody-w.github.io/static-fhir/fhir/<ResourceType>/<id>`. Relative FHIR
references are `<ResourceType>/<id>`. Every such identity is published as an
extensionless file, with a deterministic `.json` mirror retained for clients
that require an extension.

Supported behavior is HTTP `GET`/`HEAD` for exact published paths. Collection
files do not execute dynamic searches. Query filtering, `_include`, `_sort`,
pagination, history, conditional operations, transactions, and FHIR writes are
unsupported. GitHub Pages serves JSON paths as
`application/json; charset=utf-8`; it does not perform
`application/fhir+json` negotiation. Raw GitHub bytes are
`text/plain; charset=utf-8`. Pages serves extensionless mirrors as
`application/octet-stream`; clients needing a JSON response type should use the
byte-identical `.json` mirror.

## Identity, time, safety, and adjudication

The source namespace is pinned to
`5fd6cee3-00d2-46cb-854e-da198abd3fc4`. Immutable source keys derive UUIDv5 ids
and business identifiers. Golden values protect representative resources from
namespace or algorithm drift. Source order does not affect bytes.

Every generated FHIR resource and Bundle includes:

```json
{
  "meta": {
    "security": [
      {
        "system": "http://terminology.hl7.org/CodeSystem/v3-ActReason",
        "code": "HTEST",
        "display": "test health data"
      }
    ]
  }
}
```

For resources with `created`, generation enforces
`created <= meta.lastUpdated <= epoch`. Claim dates follow service dates;
preauthorizations precede planned service. The denial is a ClaimResponse linked
to an active preauthorization Claim, with adjudication reason
`http://terminology.hl7.org/CodeSystem/adjudication-reason|ar001` and a
disposition. Licensed Practical Nurses use NUCC taxonomy
`164W00000X`, not an invalid v2-0360 code.

## Shared registry core

Root and site registries are byte-identical. Root keys are exactly:

`$schema`, `schema`, `profile`, `name`, `revision`, `epoch`, `synthetic`,
`license`, `bases`, `mediaTypes`, `files`, `contracts`, `joins`, `extensions`.

The registry declares `schema: static-simulator-registry/1.0` and
`profile: static-fhir/1.0`. Shared shapes are closed by
`schemas/static-simulator-registry-1.0.schema.json`; profile-specific metadata
lives only under `extensions`.

Each file entry supplies site-relative `path`, repository-relative
`sourcePath`, bytes, count, SHA-256, semantic/Pages/raw media types, and
Pages/raw URLs. Registry copies are excluded to avoid circular hashes. Every
published schema and CapabilityStatement contract is listed in both `files`
and `contracts`.

Stable joins use FHIR Identifier values:

- Organization identifier system
  `https://kody-w.github.io/static-dynamics-365/api/data/v9.2/accounts.json#accountid`
  joins to `accounts.accountid`.
- Practitioner identifier system
  `https://kody-w.github.io/static-dynamics-365/api/data/v9.2/systemusers.json#systemuserid`
  joins to `systemusers.systemuserid`.

The registry includes exact target collection URLs. No name-based join is
declared.

## Approved public-Issues bridge

The bridge is repository automation, **not a FHIR REST write endpoint**.

> **Privacy, authorization, and licensing warning:** A GitHub account is
> required. Issues, edits, commands, errors, and receipts are public. Never
> submit PHI, real personal data, credentials, secrets, tokens, or confidential
> information. Use synthetic values only. Accepted content is published under
> MIT. Processing begins only when a collaborator with `write`, `maintain`, or
> `admin` permission applies `write-approved` to an open `[FHIR]` issue.

The body must contain exactly one fence whose opening line is three backticks
followed immediately by `json` and whose closing line is exactly three
backticks. Inline, indented, four-backtick, duplicate, or extra fences are
rejected. Duplicate JSON keys, unknown keys, wrong types, and unpaired Unicode
surrogates are rejected.

### Create Appointment

```json
{
  "schema": "fhir-write/1.0",
  "operation": "create",
  "entity": "Appointment",
  "record": {
    "patient": "Nora Kowalski",
    "practitioner": "Priya Raghavan",
    "description": "Follow-up visit",
    "status": "booked",
    "dayOffset": 7
  }
}
```

### Update Appointment status

```json
{
  "schema": "fhir-write/1.0",
  "operation": "update",
  "entity": "Appointment",
  "record": {
    "id": "7688e793-3c4c-5f0c-91e6-4be1858e86b8",
    "status": "fulfilled"
  }
}
```

Only `Appointment.status` can be updated. Requesting the current status is an
accepted no-op.

The replay key uses immutable GitHub repository database id/node id plus issue
node id—never repository owner/name or issue number. Exact replay returns the
stored receipt unchanged; a changed command under that identity is rejected.
Writes use atomic strict JSON replacement and directory fsync.

Success is posted only after the dispatched Pages workflow verifies the exact
expected SHA, fetches current `origin/main` immediately before publication,
refuses stale deployment, and finishes successfully. Failure receipts identify
the stage and whether push/deployment was confirmed. `cacheBustedResource`
uses the `.json` mirror and mitigates Pages/CDN cache latency.

Schemas:

- `schemas/fhir-write-1.0.schema.json`
- `schemas/fhir-write-receipt-1.0.schema.json`
- `schemas/fhir-write-rejection-1.0.schema.json`

Local non-mutating validation:

```sh
python3 scripts/process_write_issue.py \
  --test '{"schema":"fhir-write/1.0","operation":"update","entity":"Appointment","record":{"id":"7688e793-3c4c-5f0c-91e6-4be1858e86b8","status":"booked"}}'
```

## Determinism

- Fixed epoch `2026-07-01T12:00:00.000Z`.
- No clock, randomness, network, or third-party runtime dependency.
- Canonical UTF-8 JSON with sorted keys and trailing newline.
- Released namespace, stable source keys, and golden identities.
- Atomic strict source writes and persistent replay ledger.
- Recursive generated-artifact cleanup and `build.py --check` parity.
