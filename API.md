# Static FHIR — API reference

Base URL: `https://kody-w.github.io/static-fhir/`

All read endpoints are static JSON files served by GitHub Pages. Each
collection is a FHIR R4 `searchset` Bundle:
`{"resourceType": "Bundle", "type": "searchset", "total": N, "entry": [{"fullUrl": …, "resource": {…}}]}`.

## Read endpoints

| Endpoint | Resource | Notes |
|----------|----------|-------|
| `fhir/Patient.json` | Patient | Synthetic patients; `.example` emails, 555 phones, MRN identifiers |
| `fhir/Practitioner.json` | Practitioner | Aster Lane staff identities + synthetic clinicians, v2-0360 qualifications |
| `fhir/Organization.json` | Organization | Riverbend Medical Group (`prov`) + two synthetic payers (`pay`) |
| `fhir/Appointment.json` | Appointment | Statuses `booked` / `fulfilled` / `cancelled`; patient + practitioner participants |
| `fhir/Claim.json` | Claim | Professional claims with Coverage links; one denied preauthorization |
| `fhir/Coverage.json` | Coverage | One per patient; payor alternates between the two payers |
| `registry.json` | — | File inventory: path, bytes, SHA-256, record count per collection |

References are relative (`Patient/<id>`, `Organization/<id>`, `Coverage/<id>`,
`Appointment/<id>`) and always resolve within the dataset. Ids are
`UUIDv5(namespace, "static-fhir/<entity>/<index>")` with the namespace pinned
in `data/source.json`.

The denied prior-authorization Claim carries
`extension[].url = ".../StructureDefinition/adjudication-outcome"` with
`valueCode: "denied"`, plus `supportingInfo` linking the deferred Appointment.

## Write API (GitHub Issues bridge)

Open an issue in `kody-w/static-fhir` titled `[FHIR] <anything>` whose body
contains a fenced ` ```json ` block. Schema: `fhir-write/1.0`. The workflow
validates, rebuilds, tests, commits, and redeploys; a receipt comment with the
new/changed record's id and read URL is posted and the issue is closed.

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

- `patient` / `practitioner`: full name of a person already on file.
- `status` (optional): `booked` (default) | `fulfilled` | `cancelled`.
- `dayOffset` (optional): integer days relative to the fixed epoch, default 7.

### Update Appointment status

```json
{
  "schema": "fhir-write/1.0",
  "operation": "update",
  "entity": "Appointment",
  "record": {
    "id": "<appointment uuid from the read API>",
    "status": "fulfilled"
  }
}
```

Anything outside this v1 scope (other entities, deletes, other fields) is
rejected with an explanatory comment and the issue is labeled `rejected`.

## Determinism contract

- Fixed epoch `2026-07-01T12:00:00.000Z`; all dates are index-keyed offsets.
- No wall clock, no randomness; `python3 build.py --check` fails on any byte drift.
- Canonical JSON: sorted keys, two-space indent, trailing newline, UTF-8.
