# Ontology Specification (two-layer, extensible)

## Layer 1 — Core ontology (universal)

### Core node types

| Type | Meaning | Typical parents |
|------|---------|-----------------|
| `Document` | Any ingested file | — |
| `DocumentSection` | Headed section/subsection of a document | `Document` |
| `Chunk` | Text/table unit feeding extraction + vector index | `DocumentSection` |
| `Entity` | **Generic fallback** — anything not confidently typable yet | — |
| `Requirement` | Atomic, verifiable statement (usually with an ID + modal verb) | — |
| `Product` | A sellable/deliverable product | `Organization` |
| `System` | An integrated whole | `Product` |
| `Subsystem` | Major sub-division of a system | `System` |
| `Component` | Physical or logical part | `Subsystem`/`System` |
| `Interface` | Boundary for interaction (electrical, mechanical, API…) | — |
| `Protocol` | Rules of communication | — |
| `Function` | Behavior/capability | — |
| `Feature` | User/ stakeholder-visible capability | — |
| `TestCase` | Verification artifact | — |
| `Standard` | External normative document (ISO, IEC, IEEE…) | — |
| `PersonRole` | Role (not a person-instance) | — |
| `Organization` | Company/business unit | — |
| `Project` | Time-boxed endeavor | `Organization` |
| `Version` | A specific revision of a document/entity | — |

Not every document contains every type. Every entity record carries:
`id, canonical_name, entity_type, description, aliases, properties,
source_documents, confidence, provenance[], ontology_layer, status`.

### Core relationship types (canonical set)

| Type | Inverse | Domain → Range (soft) | Normalized aliases (examples) |
|------|---------|-----------------------|-------------------------------|
| `PART_OF` | `HAS_PART` | Component/… → System/… | "is part of", "belongs to" |
| `HAS_PART` | `PART_OF` | System → Component | "contains", "consists of", "includes" |
| `RELATED_TO` | (symmetric) | any → any | generic fallback relation |
| `DESCRIBED_IN` | `DESCRIBES` | Entity → Document/Section | "documented in" |
| `DEFINED_BY` | `DEFINES` | Entity → Document/Standard/Requirement | "specified by" |
| `IMPLEMENTS` | `IMPLEMENTED_BY` | Component/System → Function/Requirement/Interface | "realizes" |
| `SATISFIES` | `SATISFIED_BY` | Entity → Requirement | "fulfills", "meets" |
| `REQUIRES` | `REQUIRED_BY` | Requirement/Entity → Entity/Function | "needs", "shall have" |
| `DEPENDS_ON` | `DEPENDENT_OF` | any → any | "relies on" |
| `CONNECTED_TO` | (symmetric) | Component → Component | "wired to", "linked to" |
| `USES` | `USED_BY` | any → any | **utilizes, makes use of, employs, leverages** |
| `COMMUNICATES_WITH` | (symmetric) | Component/System ↔ | "talks to", "interfaces with" (comm.) |
| `APPLIES_TO` | — | Requirement/Standard → Entity | "is applicable to" |
| `TESTED_BY` | `TESTS` | Entity/Requirement → TestCase | "verified by", "validated by" |
| `COMPLIES_WITH` | — | Entity/Document → Standard | "conforms to" |
| `SUPERSEDES` | `SUPERSEDED_BY` | Document/Version → Document/Version | "replaces", "obsoletes" |
| `REFERENCES` | `REFERENCED_BY` | any → any | "see", "refers to" |

New *surface phrases* must normalize into the canonical set. Semantically duplicate types
(`USES`/`UTILIZES`/`MAKES_USE_OF`/`USED_BY`) are collapsed at write time; `USED_BY` and
other passives normalize with a direction flip.

## Layer 2 — Domain packs

Data-only extensions: `{name, version, node_types: {Type: {parent, description, cues[]}},
rel_types: {REL: {inverse?, description, domain?, range?}}}`. Included example packs:
**embedded_systems** (Microcontroller, Sensor, Memory, Display, CommunicationBus, GPIO,
FirmwareModule; DRIVES, CONFIGURED_BY), **software** (API, Service, Database, Class, Module,
Endpoint; CALLS, PERSISTS_TO), **automotive** (ECU, VehicleFunction, CANSignal,
DiagnosticCode; BROADCASTS, TRIGGERS). Domain types *extend* core types via `parent` —
no core change, no pipeline change.

## Extension governance

- Extraction can only emit **existing** types or the generic `Entity`.
- New concepts → `ConceptProposal` (name, parent suggestion, meaning guess, evidence list,
  occurrence count, status: pending/approved/rejected) stored in `ontology_proposals.jsonl`.
- Approval (human or scripted) → concept joins a domain pack in config; rejection → stays `Entity`.
- New relationships → same proposal flow, carrying meaning, evidence, source/target types, confidence.
