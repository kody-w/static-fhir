# Static FHIR

**Deterministic, zero-dependency, standalone FHIR R4-subset read API for the
fictional Riverbend Medical Group — served as plain JSON from GitHub Pages.**

Static FHIR is an independently authored simulator for demos, tests, training,
and healthcare-interop prototyping. Six collections — Patient, Practitioner,
Organization, Appointment, Claim, Coverage — are each published as a valid
FHIR R4 `searchset` Bundle. Every resource id is a UUIDv5 derived from a fixed
namespace, every timestamp is an offset from a fixed epoch, and the whole
dataset rebuilds byte-identically from a compact authored source file.

**Live API:** https://kody-w.github.io/static-fhir/

The fictional world is shared with
[static-dynamics-365](https://kody-w.github.io/static-dynamics-365/): the
provider organization **Riverbend Medical Group** and the ten Aster Lane staff
identities appear in both APIs, so an agent can join records across systems by
name.

## Quickstart

Requirements: Python 3.11+. There is nothing to install.

```sh
python3 build.py --check                       # verify committed fixtures
python3 -m unittest discover -s tests -p 'test_*.py'
python3 -m http.server --directory site 8000   # serve locally
```

To regenerate committed fixtures after editing `data/source.json`:

```sh
python3 build.py
```

The build uses Python's standard library only: a fixed UTC epoch, UUIDv5
identifiers, canonical sorted JSON with a trailing newline, and no wall clock
or randomness. `python3 build.py --check` rebuilds in memory and fails on any
byte difference.

## Fixture example

```sh
curl https://kody-w.github.io/static-fhir/fhir/Patient.json
```

Every collection is a searchset Bundle:

```json
{
  "resourceType": "Bundle",
  "type": "searchset",
  "total": 20,
  "entry": [ { "fullUrl": "…/Patient/<uuid>", "resource": { "resourceType": "Patient", … } } ]
}
```

From JavaScript:

```js
const bundle = await fetch("https://kody-w.github.io/static-fhir/fhir/Claim.json")
  .then(r => r.json());
const denied = bundle.entry.find(e =>
  (e.resource.extension ?? []).some(x => x.valueCode === "denied"));
```

`registry.json` (repo root and site root) lists every generated file with its
byte size, SHA-256, and record count.

## Write API

Writes are GitHub Issues — no server, no token handed out. Open an issue
titled `[FHIR] …` whose body contains a fenced ` ```json ` command with schema
`fhir-write/1.0`. v1 scope:

- **create Appointment** — by patient + practitioner full name, description,
  optional status (`booked` default) and `dayOffset`.
- **update Appointment.status** — by the appointment `id` the read API serves
  (`booked` | `fulfilled` | `cancelled`).

Everything else is rejected with a clear error. The workflow validates the
command, mutates `data/source.json`, reruns the deterministic build, gates on
the test suite, commits, and redeploys Pages — the write is globally readable
in about a minute. Full shapes in [API.md](API.md).

## Layout

| Path | Role |
|------|------|
| `data/source.json` | Compact authored truth (the only hand-edited data file) |
| `build.py` | Deterministic stdlib-only expansion; `--check` verifies bytes |
| `site/fhir/*.json` | Generated searchset Bundles (the read API) |
| `site/index.html` | Self-contained landing page |
| `registry.json` | Generated file inventory: bytes, SHA-256, counts |
| `scripts/process_write_issue.py` | Issues-as-CRUD write bridge |
| `tests/test_build.py` | stdlib unittest gate |

## Disclaimer

Independently authored simulator; all records are synthetic. Customer and
person domains use `.example`; phone numbers use reserved 555 numbers. This is
a **FHIR R4 subset** — FHIR is an open HL7 standard, and this project is
independently authored, with all data synthetic; it is not affiliated with,
endorsed by, or claiming parity with HL7 or any vendor. FHIR® is a registered
trademark of HL7.

## License

MIT — see [LICENSE](LICENSE).
