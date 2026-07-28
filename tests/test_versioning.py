"""Conflict & version management: supersession, conflicts, latest/history/diff."""
from __future__ import annotations

from kg.config import PipelineConfig
from kg.graph.networkx_store import NetworkXStore
from kg.models import GraphEntity, Provenance
from kg.ontology import OntologyRegistry
from kg.versioning import RelationshipManager, parse_version


def _setup(tmp_path):
    reg = OntologyRegistry()
    store = NetworkXStore(tmp_path / "g.json")
    cfg = PipelineConfig()
    for name in ("prod", "old-part", "new-part"):
        store.upsert_entity(GraphEntity(id=name, canonical_name=name,
                                        entity_type="Component"))
    return RelationshipManager(store, reg, cfg), store


def _prov(version, doc="docA"):
    return Provenance(source_document_id=doc, document_version=version,
                      source_text="evidence")


def test_parse_version():
    assert parse_version("2.1") > parse_version("1.9")
    assert parse_version("10") > parse_version("9")
    assert parse_version(None) == (-1,)


def test_newer_version_supersedes_older(tmp_path):
    rm, store = _setup(tmp_path)
    rm.assert_relationship("prod", "old-part", "USES", _prov("1.0"))
    rm.assert_relationship("prod", "new-part", "USES", _prov("2.0"))

    latest = rm.latest("prod", "USES")
    assert len(latest) == 1 and latest[0].target_id == "new-part"

    history = rm.history("prod", "USES")
    assert len(history) == 2
    by_target = {r.target_id: r for r in history}
    assert by_target["old-part"].status == "superseded"
    assert by_target["old-part"].superseded_by == by_target["new-part"].id
    assert by_target["old-part"].valid_to == "2.0"
    assert by_target["new-part"].status == "active"
    # nothing was overwritten: both edges still in the store
    assert len(list(store.iter_relationships())) == 2


def test_same_version_conflict_is_visible(tmp_path):
    rm, store = _setup(tmp_path)
    rm.assert_relationship("prod", "old-part", "USES", _prov("1.0"))
    rm.assert_relationship("prod", "new-part", "USES", _prov("1.0"))
    history = {r.target_id: r for r in rm.history("prod", "USES")}
    assert history["old-part"].conflict or history["new-part"].conflict
    assert history["new-part"].status == "conflict"


def test_multi_valued_relations_accrete_no_supersession(tmp_path):
    rm, store = _setup(tmp_path)
    rm.assert_relationship("prod", "old-part", "HAS_PART", _prov("1.0"))
    rm.assert_relationship("prod", "new-part", "HAS_PART", _prov("2.0"))
    statuses = {r.target_id: r.status for r in rm.history("prod", "HAS_PART")}
    assert statuses == {"old-part": "active", "new-part": "active"}


def test_passive_label_flips_direction(tmp_path):
    rm, store = _setup(tmp_path)
    rel = rm.assert_relationship("prod", "old-part", "USED_BY", _prov("1.0"))
    assert rel.source_id == "old-part" and rel.target_id == "prod"
    assert rel.rel_type == "USES"


def test_duplicate_assertion_merges_provenance(tmp_path):
    rm, store = _setup(tmp_path)
    rm.assert_relationship("prod", "old-part", "USES", _prov("1.0", "docA"))
    rm.assert_relationship("prod", "old-part", "USES", _prov("1.0", "docB"))
    rels = rm.history("prod", "USES")
    assert len(rels) == 1
    assert {p.source_document_id for p in rels[0].provenance} == {"docA", "docB"}


def test_what_changed_between_documents(tmp_path):
    rm, store = _setup(tmp_path)
    rm.assert_relationship("prod", "old-part", "USES", _prov("1.0", "docV1"))
    rm.assert_relationship("prod", "new-part", "USES", _prov("2.0", "docV2"))
    diff = rm.what_changed("docV1", "docV2")
    assert ("prod", "USES", "new-part") in diff["added"]
    assert ("prod", "USES", "old-part") in diff["removed"]
