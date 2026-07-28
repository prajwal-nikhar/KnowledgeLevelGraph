"""End-to-end on the synthetic dataset: the acceptance criteria of the spec.

Product names appear in assertions ONLY (they are properties of the fixture,
never of the pipeline — enforced by test_no_hardcoding.py).
"""
from __future__ import annotations

from conftest import rels_by_names

from kg.retrieve.graph_query import GraphQuery
from kg.retrieve.hybrid import HybridRetriever


# --------------------------------------------------------------------- docs
def test_all_documents_ingested_and_typed(pipeline):
    docs = {d.title: d for d in pipeline.store.iter_documents()}
    assert len(docs) == 7
    types = {d.doc_type for d in docs.values()}
    assert "Requirements Specification" in types
    assert "Test Specification" in types
    assert "Requirement Matrix" in types
    assert "Unknown/Other" in types           # notes.txt: classified, not rejected


def test_unknown_document_still_structured(pipeline):
    notes = next(d for d in pipeline.store.iter_documents()
                 if d.title.lower().startswith("notes") or "notes" in d.title.lower())
    assert notes.doc_type == "Unknown/Other"
    chunks = [c for c in pipeline.store.iter_chunks()
              if c.document_id == notes.id]
    assert chunks


# --------------------------------------------------------------- entities
def _entity(store, name):
    for e in store.iter_entities():
        if e.canonical_name == name or name in e.aliases:
            return e
    return None


def test_discovered_entities_exist(pipeline):
    store = pipeline.store
    # 'discovered from the documents', as demanded — never hard-coded
    assert _entity(store, "Controller Mode").entity_type == "Function"
    assert _entity(store, "Remote Mode").entity_type == "Function"
    assert _entity(store, "Energy Management System").entity_type == "System"
    assert _entity(store, "I2C").entity_type == "Protocol"
    assert _entity(store, "TMP117").entity_type == "Sensor"
    assert _entity(store, "M24C64 EEPROM").entity_type == "Memory"
    # unknown concept → generic Entity + proposal (governed extension)
    zorb = _entity(store, "Zorblax Array")
    assert zorb is not None and zorb.entity_type == "Entity"
    assert any(p.proposed_name == "Diffractometer"
               for p in pipeline.proposals.pending())


def test_entity_resolution_across_documents(tmp_path, pipeline):
    """STM32 naming-convention scenario from the spec:
    'STM32 MCU' (family root, doc A), 'STM32L496' (specific part, doc B),
    'STM32L496VGT6' (ordering variant, doc C)."""
    store = pipeline.store
    # ordering variant merges into the specific part (deterministic P/N rule)
    part = _entity(store, "STM32L496")
    assert part is not None
    assert "STM32L496VGT6" in part.aliases
    assert {"STM32L496", "STM32L496VGT6"} <= set(
        part.properties.get("part_numbers", []))
    assert len(part.source_documents) >= 2
    # family root is a SEPARATE node, linked as family-related (not merged)
    root = _entity(store, "STM32 MCU")
    assert root is not None and root.id != part.id
    fam = rels_by_names(store)
    assert any(
        {a, b} == {"STM32 MCU", "STM32L496"} and
        r.properties.get("relation_kind") == "part_family"
        for a, _, b, r in fam)
    # genuinely different sensors did NOT merge
    assert _entity(store, "SHT45") is not None
    assert _entity(store, "SHT45").id != _entity(store, "TMP117").id


# ---------------------------------------------------------- cross-doc chain
def test_cross_document_chain(pipeline):
    """The spec's headline scenario:
    Requirement →REQUIRES→ Function ←IMPLEMENTS— Component →TESTED_BY→ TestCase,
    assembled from three different documents."""
    store = pipeline.store
    assert rels_by_names(store, "REQ-HC-001", "REQUIRES",
                         "Temperature Measurement")
    assert rels_by_names(store, "TMP117", "IMPLEMENTS",
                         "Temperature Measurement")
    assert rels_by_names(store, "TMP117", "TESTED_BY", "TC45")
    assert rels_by_names(store, "REQ-HC-001", "TESTED_BY", "TC45")

    gq = GraphQuery(store, pipeline.registry)
    req = _entity(store, "REQ-HC-001")
    tc = _entity(store, "TC45")
    paths = gq.paths_between(req.id, tc.id)
    assert paths, "no graph path between requirement and test case"


def test_shared_concept_across_products(pipeline):
    """One I2C node; two products use it (graph, not a tree)."""
    store = pipeline.store
    i2c = _entity(store, "I2C")
    assert i2c is not None
    users = set()
    for r in store.edges_to(i2c.id):
        if r.rel_type == "USES":
            e = store.get_entity(r.source_id)
            users.add(e.canonical_name if e else r.source_id)
    assert {"HVAC Controller HC-1", "AQM-2"} <= users


def test_multi_product_and_organization(pipeline):
    store = pipeline.store
    org = _entity(store, "Acme Robotics")
    assert org is not None and org.entity_type == "Organization"
    products = {e.canonical_name for e in store.iter_entities()
                if e.entity_type == "Product"}
    assert {"HVAC Controller HC-1", "AQM-2"} <= products


# -------------------------------------------------------- version handling
def test_version_supersession_end_to_end(pipeline):
    store = pipeline.store
    gq = GraphQuery(store, pipeline.registry)
    hc1 = _entity(store, "HVAC Controller HC-1")
    latest = gq.latest(hc1.id, "USES")
    latest_targets = {store.get_entity(r.target_id).canonical_name
                      for r in latest}
    assert "CY200" in latest_targets
    assert "CX100" not in latest_targets

    history = gq.history(hc1.id, "USES")
    by_target = {store.get_entity(r.target_id).canonical_name: r
                 for r in history}
    assert by_target["CX100"].status == "superseded"
    assert by_target["CY200"].status == "active"
    # doc-level supersession: rev 2 SUPERSEDES rev 1
    supers = rels_by_names(store, rel="SUPERSEDES")
    assert any("Rev 2.0" in a and "Rev 1.0" in b for a, _, b, _ in supers)


def test_what_changed_between_versions(pipeline):
    store = pipeline.store
    gq = GraphQuery(store, pipeline.registry)
    docs = {d.title: d for d in store.iter_documents()}
    v1 = docs["HC-1 Requirements Specification Rev 1.0"]
    v2 = docs["HC-1 Requirements Specification Rev 2.0"]
    diff = gq.what_changed(v1.id, v2.id)
    hc1 = _entity(store, "HVAC Controller HC-1")
    cx = _entity(store, "CX100")
    cy = _entity(store, "CY200")
    assert (hc1.id, "USES", cy.id) in diff["added"]
    assert (hc1.id, "USES", cx.id) in diff["removed"]


# ------------------------------------------------------------- provenance
def test_every_fact_has_provenance(pipeline):
    store = pipeline.store
    for r in store.iter_relationships():
        assert r.provenance, f"{r.rel_type} edge without provenance"
        p = r.provenance[0]
        assert p.source_document_id
        assert p.extraction_method != "unknown"
    audit = pipeline.validator.validate_graph(store)
    errors = [i for i in audit.issues if i.severity == "error"]
    assert not errors, f"validation errors: {errors[:5]}"


def test_no_silent_relationship_duplicates(pipeline):
    """Every stored relationship type belongs to the canonical ontology (or a
    loaded domain pack): normalized duplicates are impossible by construction."""
    store = pipeline.store
    for r in store.iter_relationships():
        assert r.rel_type in pipeline.registry.rel_types


# --------------------------------------------------------------- retrieval
def test_hybrid_context(pipeline):
    hr = HybridRetriever(pipeline.store, pipeline.registry, pipeline.vector,
                         pipeline.config)
    ctx = hr.build_context("temperature accuracy verification")
    assert ctx["chunks"], "vector hits expected"
    assert ctx["relationships"], "graph triples expected"
    text = hr.format_for_llm(ctx)
    assert "Context for query" in text


def test_idempotent_reingestion(pipeline, dataset_dir):
    before = pipeline.store.stats()
    result = pipeline.ingest_file(dataset_dir / "01_HC1_Requirements_Rev1.docx")
    assert result["status"] == "skipped (unchanged)"
    after = pipeline.store.stats()
    assert before["nodes_by_kind"] == after["nodes_by_kind"]


def test_graph_persistence_roundtrip(pipeline, tmp_path):
    from kg.graph.networkx_store import NetworkXStore
    pipeline.store.save()
    fresh = NetworkXStore(pipeline.config.graph_path)
    fresh.load()
    assert fresh.stats()["nodes_by_kind"] == pipeline.store.stats()["nodes_by_kind"]
