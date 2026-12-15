# Engineering Knowledge Graph - document-agnostic, ontology-extensible

Ingests arbitrary engineering documents (any product, project, platform,
business unit) into a provenance-first knowledge graph, plus a hybrid
graph+vector retrieval layer. **No product-specific names live in the schema
or the extraction logic** — the enclosed test suite proves this mechanically
(`tests/test_no_hardcoding.py`).

- Design: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) · [docs/ONTOLOGY.md](docs/ONTOLOGY.md)
- Code: `kg/` · Tests: `tests/` (47 tests) · Fixture generator: `examples/`

## Quick start

```bash
# 1) drop documents (any mix of docx/xlsx/csv/pdf/md/txt/html/pptx)
cp /path/to/your/documents/* data/incoming/

# 2) ingest (idempotent — re-running skips unchanged files)
python -m kg.cli ingest data/incoming

# 3) explore
python -m kg.cli stats
python -m kg.cli documents
python -m kg.cli query "temperature sensor" --depth 2
python -m kg.cli path "REQ-123" "TC-45"
python -m kg.cli latest "Some Product" USES          # latest known facts
python -m kg.cli history "Some Product" USES         # incl. superseded
python -m kg.cli diff <docIdRev1> <docIdRev2>        # what changed & where
python -m kg.cli context "how is X verified?"        # hybrid graph+vector context
python -m kg.cli proposals                            # discovered concepts (gated)
python -m kg.cli suggestions                          # possible merges (never auto)
python -m kg.cli audit                                # invariant check (CI-friendly)
```

To validate the pipeline end-to-end without real documents:

```bash
python -m examples.make_sample_dataset data/demo_dataset   # synthetic fixture
python -m kg.cli --graph data/graph.json ingest data/demo_dataset
python -m pytest tests/ -q                                  # 47 passed
```

## What happens to a document (unknown types included)

1. **Format detection** by magic bytes/container (never extension-only).
2. **Parsing** via the matching adapter; unsupported formats are *registered,
   not rejected* (`parse_status=degraded`).
3. **Classification** into 14 known document types by an extensible rule
   classifier; below confidence ⇒ **Unknown/Other**, still fully processed.
4. **Structure**: section tree, tables, lists → `Document`/`DocumentSection`/`Chunk` nodes.
5. **Extraction** (generic signals: definitions, acronym pairs, cue nouns,
   part-number shapes, standards references, requirement IDs + modal verbs,
   table/matrix columns, relation cue-phrases) — all data-driven, domain packs
   extend the cue/type maps.
6. **Validation gate**: no fact without provenance; non-canonical labels and
   out-of-bounds confidence are quarantined (and reported — never dropped silently).
7. **Entity resolution** against the *existing* graph: exact → normalized →
   alias → part-number (incl. ordering-code variants; family roots stay
   *related*, not merged) → embedding+corroboration. **Similarity alone never
   merges** — it files a pending `MergeSuggestion`.
8. **Ontology mapping**: known types only; unknown concepts become generic
   `Entity` nodes + a pending `ConceptProposal` (approve via CLI to extend
   the ontology — type explosion is structurally impossible).
9. **Relationship assertion** normalizes duplicate labels
   (`UTILIZES`/`MAKES_USE_OF`/`USED_BY` → `USES`, passive forms flip direction)
   and applies **document-family-scoped supersession** for single-valued
   predicates — old revisions are kept, never overwritten.
10. Graph (embedded NetworkX+JSON, Neo4j adapter ready) + vector index
    (TF-IDF baseline, pluggable embeddings) + hybrid LLM-ready context.

## Extension points (data, not code)

| Need | Where |
|------|-------|
| New domain concepts | `kg/ontology/domains.py` (new `DomainPack`) or CLI `proposals --approve` |
| New relationship type | domain pack `rel_types`, or proposal approval; aliases handled centrally |
| New document type | `DocumentClassifier.register_rule(DocTypeRule(...))` |
| New file format | `kg.ingest.adapters.register_adapter(...)` |
| LLM assistance | implement `kg.extract.base.LLMProvider`, pass to `IngestionPipeline(llm=...)` |
| Dense embeddings | implement `kg/retrieve/vector.py::EmbeddingProvider` |
| Neo4j backend | `kg.graph.neo4j_store.Neo4jStore(uri,user,password)` (needs `pip install neo4j`) |
| Single-valued predicates | `PipelineConfig.single_valued_rels` |

## Provenance & versioning guarantees

Every node/edge carries `Provenance{source_document, version, section, page,
chunk_id, source_text, timestamp, method, extractor_version, confidence}`.
`latest`/`history`/`diff` answer “what is the latest known X?”, “what changed
between revisions?” and “which document introduced this change?”.
