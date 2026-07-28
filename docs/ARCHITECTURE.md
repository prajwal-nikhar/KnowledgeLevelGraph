# Architecture — Document-Agnostic Engineering Knowledge Graph

> **Status:** v0.1 · **Dataset policy:** the initial proof-of-concept engineering
> document set is *Dataset 1* — validation input only. No product, project,
> platform, or document-specific name is part of the schema or extraction logic.

---

## 1. Design goals

| # | Goal | How it is met |
|---|------|---------------|
| 1 | Document-agnostic ingestion | Format detection → pluggable adapters → generic structure extraction |
| 2 | Domain-extensible ontology | Two-layer ontology (Core + Domain packs) with a *proposal → validation → approval* extension flow |
| 3 | Multi-product | Graph, not a tree; shared concepts (protocols, standards, components) stored once and reused |
| 4 | Cross-document knowledge | Entities resolve to one node across documents; relationships accrete across documents with provenance |
| 5 | Provenance everywhere | Every node and edge carries `Provenance` (doc, version, section, page, chunk, source text, method, timestamp, confidence) |
| 6 | Conflict & version management | Assertions are never overwritten; supersession chains + valid-from metadata + conflict flags |
| 7 | Safe entity resolution | Deterministic matching merges; similarity alone **never** merges — it creates pending suggestions |
| 8 | Offline-first | All extraction is heuristic/NLP-based; `LLMProvider` is a plug-in interface, not a dependency |
| 9 | Portable graph backend | `GraphStore` interface; embedded NetworkX+JSON now, Neo4j adapter ready |

---

## 2. Pipeline

```
Files
  │
  ▼
Format Detection            (magic bytes + container inspection, not just extensions)
  │
  ▼
Document Parsing            (adapters: docx, xlsx, csv, pdf*, txt/md, html  →  ParsedDocument{blocks})
  │
  ▼
Document Classification     (extensible rule-pack classifier; below threshold → "Unknown/Other", never rejected)
  │
  ▼
Structure Extraction        (section tree, tables, headings, lists → DocumentSection nodes)
  │
  ▼
Chunking                    (section-aware, table-aware → Chunk nodes — parallel feed to vector DB)
  │
  ├──────────────┐
  ▼              ▼
Entity Extraction     Relationship Extraction     Requirement/Specialized Extraction
  (generic cues,            (cue-phrase map,             (ID patterns, modal verbs,
   definitions,              co-occurrence,               priority,
   acronyms, P/Ns,           reference patterns,          doc-type-aware)
   table columns)            unknown-phrase proposals)
  └──────────────┬──────────────┘
                 ▼
Entity Resolution       (exact → normalized → alias → part-number → embedding+corroboration;
                         similarity-only ⇒ *suggested* merge, never auto-merged)
                 │
                 ▼
Ontology Mapping        (Layer-1 core types; Layer-2 domain packs; unmapped ⇒ generic `Entity`
                         + ConceptProposal recorded for validation — never silent type explosion)
                 │
                 ▼
Validation              (provenance completeness, canonical rel normalization, type existence,
                         confidence bounds; failures quarantined with reasons, never dropped)
                 │
                 ▼
Knowledge Graph         (GraphStore — embedded NetworkX today, Neo4j adapter ready)
                 │
                 ▼
Graph Retrieval  +  Vector Retrieval (chunks→embeddings→vector index)
                 │
                 ▼
          Hybrid Context  →  LLM (plug-in)  →  answers with citations

\* pdf adapter activates when pypdf/pdfplumber is installed; otherwise the file is still
   registered, classified as far as possible, and flagged `parse_status=degraded`.
```

**Incremental, not batch-rebuild:** ingesting a new document only (a) parses/structures it,
(b) resolves its entities against the *existing* graph, (c) adds new nodes/edges,
(d) marks superseded edges where newer revisions conflict. Nothing else is recomputed.
The vector index is incremental (chunks added per document).

---

## 3. Two-layer ontology

### Layer 1 — Core (universal)

**Node types** (exactly the universal set; the **generic fallback is `Entity`**):
`Document, DocumentSection, Chunk, Entity, Requirement, Product, System, Subsystem,
Component, Interface, Protocol, Function, Feature, TestCase, Standard, PersonRole,
Organization, Project, Version`

**Relationship types** (canonical — all extracted relations normalize into these):
`PART_OF, HAS_PART, RELATED_TO, DESCRIBED_IN, DEFINED_BY, IMPLEMENTS, SATISFIES,
REQUIRES, DEPENDS_ON, CONNECTED_TO, USES, COMMUNICATES_WITH, APPLIES_TO, TESTED_BY,
COMPLIES_WITH, SUPERSEDES, REFERENCES` (+ registered inverses, e.g. `IMPLEMENTED_BY` ⇔ `IMPLEMENTS`)

### Layer 2 — Domain packs (pluggable, generic-by-domain)

| Pack | Extra node types (parent) | Extra relationships |
|------|---------------------------|---------------------|
| `embedded_systems` | `Microcontroller, Sensor, Memory, Display, CommunicationBus, GPIO, FirmwareModule` (→ `Component`/`Interface`) | `DRIVES, CONFIGURED_BY` |
| `software` | `API, Service, Database, Class, Module, Endpoint` (→ `Component`/`Interface`) | `CALLS, PERSISTS_TO` |
| `automotive` | `ECU, VehicleFunction, CANSignal, DiagnosticCode` (→ `Component`/`Function`/`Entity`) | `BROADCASTS, TRIGGERS` |

Packs are **data, not code**: `DomainPack(name, node_types={...}, rel_types={...}, cue_terms={...})`.
Add a pack → new concepts recognized; nothing else in the pipeline changes.

### Extension flow (anti-type-explosion)

1. Extractor tries to map a candidate entity to an existing type (core → packs).
2. Resolver tries to match it to an existing graph entity.
3. Unclassifiable ⇒ typed as generic **`Entity`**, `status=provisional`.
4. The unknown concept label is recorded as a **`ConceptProposal`** (name, suggested parent, meaning guess, evidence, occurrence count, source entity/target types for relationships).
5. A human/validator approves ⇒ it joins (or becomes) a domain pack; rejects ⇒ stays `Entity`.
   Silent creation of ad-hoc types is structurally impossible: the extractor cannot write new types.

The same flow governs **relationship discovery**: unknown verb phrases between recognized
entities are logged as relationship proposals (with meaning = raw phrase, evidence, source/target
types, confidence). Look-alikes are normalized at write time — e.g.
`UTILIZES / MAKES_USE_OF / EMPLOYS → USES`, `USED_BY → USES (direction flipped)`.

---

## 4. Provenance model

```jsonc
Provenance = {
  "source_document_id": "doc:…",        // always required
  "document_version":  "2.1",            // revision detected from doc (generic patterns)
  "section_path":      "3.2 Power Supply",
  "page":              14,
  "chunk_id":          "…",              // links to Chunk node (and vector index)
  "source_text":       "…verbatim evidence span, truncated…",
  "extraction_timestamp": "…",
  "extraction_method": "rule:cue-phrase | rule:req-id | table:row | definition | llm:<model>",
  "extractor_version": "0.1.0",
  "confidence": 0.0..1.0
}
```

Every graph node and edge carries a **list** of provenance records — knowledge accretes
evidence as more documents assert it. The validator refuses any fact without provenance.

---

## 5. Entity resolution (multi-stage, deterministic-first)

For each candidate entity, in order — first hit wins:

| Stage | Match | Confidence | Action |
|-------|-------|-----------|--------|
| 1 | Exact canonical/id or known-alias match | 1.00 | merge (attach new surface form as alias) |
| 2 | Normalized name (case/punct/plural) | 0.95 | merge |
| 3 | Alias dictionary (acronym ↔ expansion, graph-known aliases) | 0.95 | merge + learn alias |
| 4 | Part-number signature (extracted P/N tokens; vendor-family prefix rule) | 0.85 | merge via deterministic pattern (recorded in provenance), e.g. a full ordering P/N vs. its family name |
| 5a | Embedding similarity ≥ **high** ∧ corroborated (shared P/N token, acronym overlap, or type-compatible + shared context tokens) | = sim | merge |
| 5b | Embedding similarity ≥ **low** but uncorroborated | — | **no merge** → `MergeSuggestion` (pending review) |
| 6 | LLM verification hook (if a provider is plugged in) | provider | confirm/reject 5a/5b |
| — | no match | — | create new node; unresolved type ⇒ `Entity` + concept proposal |

**Never merged on semantic similarity alone** — stage 5 requires corroboration or review.
Aliases and confidence are stored on the node; resolution provenance records the winning stage.

---

## 6. Conflict & version management

- Relationships with the same `(subject, predicate)` but different objects **co-exist**.
- Supersession is **document-family scoped and predicate-typed**: for predicates
  listed in `single_valued_rels` (default `USES`, configurable), when a *newer
  revision of the same document family* re-asserts the predicate with a different
  object, the older edge → `status=superseded`, `superseded_by`, `valid_to`.
  **Version 1 is never overwritten.** Assertions from a *different* document
  always co-exist (a product may legitimately USE many components).
- Same-version conflicting objects within a family ⇒ both edges flagged
  `conflict=true` (review queue).
- Document family = recorded doc number, else title with version markers stripped.
- Query API: `latest(subject, predicate)`, `history(subject, predicate)`,
  `diff(v1, v2)` ("what changed between revisions, and which document introduced it").

Documents themselves chain via `SUPERSEDES` edges (rev N → rev N+1 of the same doc family).

---

## 7. Multi-product model

`Organization → HAS_PART → Product → HAS_PART → System/Subsystem → Component …`
is a *starting shape*, not a constraint: any node may link to any node.
Shared concepts (e.g. a protocol, a standard, an off-the-shelf component) exist **once**;
each product adds its own `USES`/… edge to the shared node, so cross-product
knowledge (BOM overlap, fleet-wide protocol usage) falls out of simple traversals.

---

## 8. Retrieval

- **Graph:** neighborhood/subgraph, path finding, `latest`/`history`/`diff`, filtered traversals.
- **Vector:** chunks → embeddings (TF-IDF baseline, `EmbeddingProvider` plug-in for real embeddings) → cosine top-k.
- **Hybrid:** vector hits give candidate chunks; chunks map to entities via chunk→entity
  provenance; those entities expand 1–2 hops in the graph; merged context (chunks + triples
  + citations) is formatted for an LLM prompt or direct display.

---

## 9. Module map

```
kg/
├── config.py            # thresholds, paths, extractor version
├── models.py            # Provenance, DocumentNode, Section, Chunk, CandidateEntity,
│                        # GraphEntity, Relationship, ConceptProposal, MergeSuggestion
├── ontology/
│   ├── core.py          # Layer-1 node/rel definitions + normalization aliases
│   ├── registry.py      # OntologyRegistry: packs, proposals, approval, rel normalization
│   └── domains/         # embedded_systems / software / automotive (example packs)
├── graph/
│   ├── store.py         # GraphStore abstract interface
│   ├── networkx_store.py# embedded impl + JSON persistence
│   └── neo4j_store.py   # Neo4j adapter (same interface; activates with driver installed)
├── ingest/
│   ├── formats.py       # format detection (magic bytes, OOXML container inspection)
│   ├── adapters/        # docx, xlsx, csv, pdf (lazy), text/markdown, html
│   ├── classify.py      # extensible document-type classifier → 16 known types + Unknown/Other
│   ├── structure.py     # section tree, tables
│   └── chunking.py      # section-aware chunks
├── extract/
│   ├── base.py          # Extractor ABC, LLMProvider interface (+ NoOp)
│   ├── entities.py      # generic candidate extraction (cues, definitions, acronyms, P/Ns)
│   ├── relationships.py # cue-phrase relations, cross-refs, unknown-phrase proposals
│   └── requirements.py  # ID + modal-verb requirement extraction
├── resolve/
│   ├── normalize.py     # normalization, part-number signatures, acronyms
│   └── resolution.py    # staged resolver + merge suggestions
├── versioning.py        # supersession, conflicts, latest/history/diff
├── validate.py          # pre-commit validation gate + quarantine
├── retrieve/
│   ├── vector.py        # vector index + EmbeddingProvider plug-in
│   ├── graph_query.py   # traversal/latest/history/diff API
│   └── hybrid.py        # hybrid context builder (LLM-ready)
├── pipeline.py          # orchestrator (idempotent, incremental)
└── cli.py               # ingest / stats / query / proposals / latest / diff / context
tests/                   # unit + e2e on a synthetic multi-doc fixture (names allowed only here)
examples/                # synthetic fixture generator
data/incoming/           # ← drop real documents (the Dataset-1 set, or any set) here and run: ingest
```

## 10. Guarantees / non-goals

- No document-type rejection: worst case = `Unknown/Other` + generic extraction.
- No schema change ever needed for a new product/project — worst case = a new domain pack (data).
- Extraction heuristics are **cues**, not per-product rules: they match linguistic/structural
  patterns (headings, modal verbs, cue nouns, P/N shapes), never product vocabularies.
- LLM usage is optional and behind an interface; offline behavior is complete and deterministic.
