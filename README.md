# Static FHIR

**Deterministic, zero-dependency, synthetic FHIR R4-subset snapshots for the
fictional Riverbend Medical Group, served from GitHub Pages.**

Static FHIR publishes fixed collection Bundles and individual resources for
Patient, Practitioner, Organization, Appointment, Claim, ClaimResponse, and
Coverage.

- Pages: <https://kody-w.github.io/static-fhir/>
- FHIR base: <https://kody-w.github.io/static-fhir/fhir/>
- Contract: [API.md](API.md)
- CapabilityStatement:
  <https://kody-w.github.io/static-fhir/fhir/metadata>
- Registry: <https://kody-w.github.io/static-fhir/registry.json>

This is **not a dynamic FHIR REST server**. Collection `.json` files are
pre-generated snapshots; query parameters do not search. GitHub Pages does not negotiate `application/fhir+json`.

## Quickstart

Requirements: Python 3.11+. There is nothing to install.

```sh
python3 build.py --check
python3 -m unittest discover -s tests -p 'test_*.py' -v
python3 -m http.server --directory site 8000
```

Regenerate after editing `data/source.json`:

```sh
python3 build.py
```

The standard-library build uses a fixed epoch, the released namespace,
immutable source keys, UUIDv5, canonical JSON, and no clock or randomness.
Golden ids and business identifiers catch namespace or algorithm drift.
Reordering source arrays is byte-neutral. `build.py --check` also rejects stale
generated artifacts recursively.

## Read examples

Collection snapshot:

```sh
curl https://kody-w.github.io/static-fhir/fhir/Patient.json
```

Standard resource identity and deterministic `.json` distribution mirror:

```sh
curl https://kody-w.github.io/static-fhir/fhir/Patient/07d5b47e-a108-572c-afde-7c1ea84f6552
curl https://kody-w.github.io/static-fhir/fhir/Patient/07d5b47e-a108-572c-afde-7c1ea84f6552.json
```

Both individual paths return identical bytes. Bundle `fullUrl` values and FHIR
references use extensionless identities such as
`Patient/07d5b47e-a108-572c-afde-7c1ea84f6552`.

```js
const responses = await fetch("./fhir/ClaimResponse.json")
  .then((response) => response.json());
const denial = responses.entry.find(({ resource }) =>
  resource.disposition.startsWith("Denied:"));
const claim = await fetch(`./fhir/${denial.resource.request.reference}`)
  .then((response) => response.json());
```

The denial is a ClaimResponse with coded adjudication reason and disposition.
The linked preauthorization Claim remains `active`.

## Registry and stable joins

Root and site `registry.json` are byte-identical and implement
`static-simulator-registry/1.0` with profile `static-fhir/1.0`. The closed shared
schema is published at
`schemas/static-simulator-registry-1.0.schema.json`. The registry separates:

- repository, Pages, raw, and FHIR API bases;
- semantic FHIR/schema media types from actual Pages `application/json` and raw
  `text/plain` media types for `.json` files, plus Pages
  `application/octet-stream` for extensionless mirrors;
- every generated FHIR/schema artifact with site-relative path,
  repository-relative source path, count, byte length, SHA-256, and URLs; and
- formal contracts and stable cross-dataset joins.

Shared Dynamics identities use explicit `accountid` and `systemuserid` UUID
identifiers and target collection URLs—never mutable organization/person names.

Every generated FHIR resource and Bundle carries the `HTEST` security label.

## Approved public-Issues write bridge

The limited bridge can create an Appointment or update only its status. It is
repository automation, not a FHIR write endpoint.

> **Public Issues warning:** GitHub authentication is required. Issue titles,
> bodies, edits, errors, and receipts are public. Submit only synthetic data;
> never include PHI, personal data, credentials, tokens, or confidential
> information. Accepted content is distributed under MIT. A collaborator with
> `write`, `maintain`, or `admin` permission must apply the exact
> `write-approved` label before parsing.

Commands use an immutable repository database id/node id plus issue node id for
replay identity. Exact replays return the stored receipt; changed replays are
rejected. Success is posted only after the dispatched Pages run verifies that
its SHA is still current `origin/main` and deploys. Pages/CDN caches can lag, so
receipts include `cacheBustedResource`.

Published schemas:

- [write command](https://kody-w.github.io/static-fhir/schemas/fhir-write-1.0.schema.json)
- [success receipt](https://kody-w.github.io/static-fhir/schemas/fhir-write-receipt-1.0.schema.json)
- [rejection](https://kody-w.github.io/static-fhir/schemas/fhir-write-rejection-1.0.schema.json)

## Layout

| Path | Role |
|------|------|
| `data/source.json` | Strict source, released namespace, revision, receipt ledger |
| `build.py` | Deterministic expansion and parity validation |
| `site/fhir/<ResourceType>.json` | Fixed collection snapshot |
| `site/fhir/<ResourceType>/<id>` | Standard extensionless read identity |
| `site/fhir/<ResourceType>/<id>.json` | Byte-identical JSON mirror |
| `site/fhir/metadata[.json]` | CapabilityStatement identity and mirror |
| `site/schemas/*.json` | Closed registry and write/result schemas |
| `registry.json`, `site/registry.json` | Unified shared-core registry |
| `scripts/process_write_issue.py` | Strict replay-safe Issues bridge |
| `tests/` | Stdlib regressions and workflow contract checks |

## Disclaimer and license

All records are synthetic. Domains use `.example`; phones use reserved 555
ranges. This independently authored R4 subset is not affiliated with, endorsed
by, or claiming parity with HL7 or any vendor. FHIR® is a registered trademark
of HL7.

MIT — see [LICENSE](LICENSE).
