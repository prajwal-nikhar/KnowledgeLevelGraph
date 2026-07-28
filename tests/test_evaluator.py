"""Unit tests for the Golden Dataset Evaluator (kg/eval/evaluator.py)."""
from __future__ import annotations

from kg.config import PipelineConfig
from kg.eval import GoldenDataset, GoldenEvaluator, GoldenSampler
from kg.eval.evaluator import entity_matches_golden
from kg.graph.networkx_store import NetworkXStore
from kg.models import CandidateEntity, GraphEntity, Provenance
from kg.ontology import OntologyRegistry
from kg.ontology.domains import BUILTIN_PACKS
from kg.resolve import EntityResolver
from kg.versioning import RelationshipManager


def _setup(tmp_path):
    cfg = PipelineConfig()
    reg = OntologyRegistry()
    for f in BUILTIN_PACKS.values():
        reg.register_pack(f())
    store = NetworkXStore(tmp_path / "g.json")
    relmgr = RelationshipManager(store, reg, cfg)
    resolver = EntityResolver(store, reg, cfg)
    return store, relmgr, resolver


def _cand(name, tname="Component", doc_id="doc1", chunk_id="c1", text="evidence"):
    prov = Provenance(
        source_document_id=doc_id,
        chunk_id=chunk_id,
        source_text=text,
        extraction_method="test"
    )
    return CandidateEntity(name=name, proposed_type=tname, confidence=0.8, provenance=prov)


def test_exact_and_alias_entity_matching():
    ge = GraphEntity(
        id="e1", canonical_name="I2C Bus", aliases=["I2C", "I²C"], entity_type="Interface"
    )

    golden_exact = {"canonical_name": "I2C Bus", "entity_type": "Interface"}
    golden_alias = {"canonical_name": "I2C", "entity_type": "Interface"}
    golden_diff = {"canonical_name": "SPI", "entity_type": "Interface"}

    assert entity_matches_golden(ge, golden_exact)
    assert entity_matches_golden(ge, golden_alias)
    assert not entity_matches_golden(ge, golden_diff)


def test_different_engineering_ids_do_not_match():
    ge1 = GraphEntity(id="e1", canonical_name="HRS001", entity_type="Component")
    golden2 = {"canonical_name": "HRS002", "entity_type": "Component"}

    assert not entity_matches_golden(ge1, golden2), "HRS001 and HRS002 must NOT match"


def test_evaluator_metrics_and_error_analysis(tmp_path):
    store, relmgr, resolver = _setup(tmp_path)

    # 1. Populate graph with facts
    e1 = resolver.resolve(_cand("EEPROM", "Memory")).entity
    e2 = resolver.resolve(_cand("I2C", "Interface")).entity

    prov = Provenance(source_document_id="doc1", chunk_id="c1", source_text="EEPROM uses I2C.")
    relmgr.assert_relationship(e1.id, e2.id, "USES_INTERFACE", prov=prov)

    # 2. Golden dataset (open-world by default - no reviewed_entities/reviewed_relationships)
    golden = GoldenDataset(
        entities=[
            {"canonical_name": "EEPROM", "entity_type": "Memory"},
            {"canonical_name": "I2C", "entity_type": "Interface"},
            {"canonical_name": "MissingSensor", "entity_type": "Sensor"}
        ],
        relationships=[
            {"subject": "EEPROM", "relationship": "USES_INTERFACE", "object": "I2C", "source_document": "doc1", "source_chunk": "c1"},
            {"subject": "EEPROM", "relationship": "CONNECTED_TO", "object": "MissingSensor"}
        ],
        negative_relationships=[
            {"subject": "EEPROM", "relationship": "USES_PROTOCOL", "object": "I2C"}
        ],
        resolution_cases=[
            {"entity_a": "EEPROM", "entity_b": "EEPROM", "expected_decision": "SHOULD_RESOLVE_SAME"},
            {"entity_a": "EEPROM", "entity_b": "I2C", "expected_decision": "SHOULD_REMAIN_DIFFERENT"}
        ]
    )

    evaluator = GoldenEvaluator(golden)
    res = evaluator.evaluate(store)

    assert "entity_evaluation" in res
    assert "relationship_evaluation" in res
    assert "error_analysis" in res

    ent_eval = res["entity_evaluation"]
    # Open-world: precision and f1 are null when no reviewed sample exists
    assert ent_eval["precision"] is None
    assert ent_eval["f1"] is None
    assert round(ent_eval["recall"], 2) == 0.67
    assert ent_eval["scope"] == "open_world"

    rel_eval = res["relationship_evaluation"]
    assert rel_eval["precision"] is None
    assert rel_eval["f1"] is None
    assert rel_eval["recall"] == 0.5

    assert res["negative_cases"]["violations"] == 0
    assert res["entity_resolution"]["accuracy"] == 1.0
    assert res["error_analysis"]["unreviewed_entity_count"] >= 0


def test_empty_dataset_handling(tmp_path):
    store, _, _ = _setup(tmp_path)
    golden = GoldenDataset()
    evaluator = GoldenEvaluator(golden)
    res = evaluator.evaluate(store)

    # Empty golden + empty graph = vacuous truth for recall
    assert res["entity_evaluation"]["precision"] is None  # open-world, no reviewed sample
    assert res["entity_evaluation"]["recall"] == 1.0
    assert res["relationship_evaluation"]["precision"] is None


def test_golden_sampler_export(tmp_path):
    store, relmgr, resolver = _setup(tmp_path)
    e1 = resolver.resolve(_cand("EEPROM", "Memory")).entity
    e2 = resolver.resolve(_cand("I2C", "Interface")).entity
    prov = Provenance(source_document_id="doc1", chunk_id="c1", source_text="EEPROM uses I2C.")
    relmgr.assert_relationship(e1.id, e2.id, "USES_INTERFACE", prov=prov)

    sampled = GoldenSampler.sample(store, count=10)
    assert "unverified_candidate_entities" in sampled
    assert "unverified_candidate_relationships" in sampled
    assert len(sampled["unverified_candidate_entities"]) >= 1
    assert len(sampled["unverified_candidate_relationships"]) >= 1
    # Enriched format: source_text and verdict fields present
    ent0 = sampled["unverified_candidate_entities"][0]
    assert "source_text" in ent0
    assert "verdict" in ent0
    assert "evidence_status" in ent0


def test_source_text_exported_when_provenance_has_it(tmp_path):
    """source_text is exported when provenance contains it."""
    store, relmgr, resolver = _setup(tmp_path)
    e1 = resolver.resolve(_cand("EEPROM", "Memory", text="EEPROM is a non-volatile memory.")).entity
    e2 = resolver.resolve(_cand("I2C", "Interface", text="I2C bus protocol.")).entity
    prov = Provenance(source_document_id="doc1", chunk_id="c1", source_text="EEPROM connects via I2C.")
    relmgr.assert_relationship(e1.id, e2.id, "USES_INTERFACE", prov=prov)

    ent_result = GoldenSampler.sample_entities(store, count=10)
    rel_result = GoldenSampler.sample_relationships(store, count=10)

    # At least one entity candidate must have source_text
    texts = [c["source_text"] for c in ent_result["candidates"] if c["source_text"]]
    assert len(texts) >= 1, "source_text should be exported from provenance"

    # Relationship candidate must have source_text
    rel_texts = [c["source_text"] for c in rel_result["candidates"] if c["source_text"]]
    assert len(rel_texts) >= 1, "relationship source_text should be exported"


def test_missing_source_text_produces_evidence_status_missing(tmp_path):
    """Missing source_text produces evidence_status=MISSING."""
    store, _, resolver = _setup(tmp_path)
    # Create entity with empty source_text
    resolver.resolve(_cand("TestEntity", "Component", text=""))

    ent_result = GoldenSampler.sample_entities(store, count=10)
    assert len(ent_result["candidates"]) >= 1
    # Find candidates without source_text
    candidates_no_text = [c for c in ent_result["candidates"]
                          if c["source_text"] is None]
    assert len(candidates_no_text) >= 1, "entity with empty source_text should exist"
    for c in candidates_no_text:
        assert c["evidence_status"] == "MISSING"
        assert c["source_text"] is None


def test_verdict_defaults_to_empty(tmp_path):
    """verdict defaults to empty string for all candidates."""
    store, relmgr, resolver = _setup(tmp_path)
    e1 = resolver.resolve(_cand("EEPROM", "Memory")).entity
    e2 = resolver.resolve(_cand("I2C", "Interface")).entity
    prov = Provenance(source_document_id="doc1", chunk_id="c1", source_text="EEPROM uses I2C.")
    relmgr.assert_relationship(e1.id, e2.id, "USES_INTERFACE", prov=prov)

    result = GoldenSampler.evaluation_sample(store, entity_count=10, relationship_count=10)
    for c in result["entity_candidates"]:
        assert c["verdict"] == "", f"verdict must default to empty, got {c['verdict']!r}"
    for c in result["relationship_candidates"]:
        assert c["verdict"] == "", f"verdict must default to empty, got {c['verdict']!r}"


def test_sampler_never_assigns_verdicts(tmp_path):
    """Sampler never assigns CORRECT/INCORRECT itself."""
    store, relmgr, resolver = _setup(tmp_path)
    e1 = resolver.resolve(_cand("EEPROM", "Memory")).entity
    e2 = resolver.resolve(_cand("I2C", "Interface")).entity
    prov = Provenance(source_document_id="doc1", chunk_id="c1", source_text="evidence")
    relmgr.assert_relationship(e1.id, e2.id, "USES_INTERFACE", prov=prov)

    result = GoldenSampler.evaluation_sample(store, entity_count=10, relationship_count=10)
    all_verdicts = (
        [c["verdict"] for c in result["entity_candidates"]]
        + [c["verdict"] for c in result["relationship_candidates"]]
    )
    for v in all_verdicts:
        assert v not in ("CORRECT", "INCORRECT", "UNCERTAIN"), \
            f"Sampler must never auto-assign verdict, found {v!r}"


def test_no_duplicates_when_count_exceeds_eligible(tmp_path):
    """Requesting more than eligible count must not duplicate items."""
    store, _, resolver = _setup(tmp_path)
    resolver.resolve(_cand("EEPROM", "Memory", text="evidence A"))
    resolver.resolve(_cand("I2C", "Interface", text="evidence B"))

    # Request 1000 entities, but only 2 exist
    ent_result = GoldenSampler.sample_entities(store, count=1000)
    exported = ent_result["candidates"]

    # Must not have duplicates
    names = [c["canonical_name"] for c in exported]
    assert len(names) == len(set(names)), "Duplicated candidates detected"
    assert len(exported) <= 2, "Must not create more candidates than eligible"


def test_diagnostic_counts_are_correct(tmp_path):
    """Diagnostic counts accurately reflect requested, eligible, and exported."""
    store, relmgr, resolver = _setup(tmp_path)
    e1 = resolver.resolve(_cand("EEPROM", "Memory", text="ev1")).entity
    e2 = resolver.resolve(_cand("I2C", "Interface", text="ev2")).entity
    prov = Provenance(source_document_id="doc1", chunk_id="c1", source_text="rel evidence")
    relmgr.assert_relationship(e1.id, e2.id, "USES_INTERFACE", prov=prov)

    # Entity diagnostics: request 1000, only 2 eligible
    ent_result = GoldenSampler.sample_entities(store, count=1000)
    diag = ent_result["diagnostics"]
    assert diag["requested"] == 1000
    assert diag["eligible"] == len(ent_result["candidates"])
    assert diag["exported"] == len(ent_result["candidates"])
    assert diag["exported"] <= 2
    assert diag["reason_if_less_than_requested"] is not None
    assert "eligibility" in diag["reason_if_less_than_requested"].lower() \
        or "stratification" in diag["reason_if_less_than_requested"].lower()

    # Relationship diagnostics: request 1000, only 1 eligible
    rel_result = GoldenSampler.sample_relationships(store, count=1000)
    rdiag = rel_result["diagnostics"]
    assert rdiag["requested"] == 1000
    assert rdiag["eligible"] == len(rel_result["candidates"])
    assert rdiag["exported"] == len(rel_result["candidates"])
    assert rdiag["exported"] <= 1
    assert rdiag["reason_if_less_than_requested"] is not None

    # Exact match case: request exactly what's available
    ent_exact = GoldenSampler.sample_entities(store, count=diag["eligible"])
    assert ent_exact["diagnostics"]["reason_if_less_than_requested"] is None



def test_resolution_unicode_normalization(tmp_path):
    store, _, resolver = _setup(tmp_path)
    d1 = resolver.resolve(_cand("I2C", "Interface"))
    d2 = resolver.resolve(_cand("I²C", "Interface"))

    assert d1.entity.id == d2.entity.id, "I2C and I²C must resolve to the same canonical entity"

    # Distinct identifiers must NOT merge
    d_hrs1 = resolver.resolve(_cand("HRS001", "Component"))
    d_hrs2 = resolver.resolve(_cand("HRS002", "Component"))
    assert d_hrs1.entity.id != d_hrs2.entity.id, "HRS001 and HRS002 must remain separate"

    d_stm1 = resolver.resolve(_cand("STM32L496", "Microcontroller"))
    d_stm2 = resolver.resolve(_cand("STM32L562", "Microcontroller"))
    assert d_stm1.entity.id != d_stm2.entity.id, "STM32L496 and STM32L562 must remain separate"


def test_evaluator_consistency_reconciliation(tmp_path):
    store, _, resolver = _setup(tmp_path)
    resolver.resolve(_cand("RT800", "System"))
    resolver.resolve(_cand("LM2903", "Component"))

    golden = GoldenDataset(
        entities=[
            {"canonical_name": "RT800", "entity_type": "System"},
            {"canonical_name": "LM2903", "entity_type": "Component"}
        ]
    )

    evaluator = GoldenEvaluator(golden)
    res = evaluator.evaluate(store)

    matched = res["entity_evaluation"]["total_matched"]
    type_acc = res["entity_evaluation"]["type_accuracy"]
    wrong_types = res["error_analysis"]["wrong_entity_types"]

    calculated_correct = int(round(type_acc * matched))
    assert calculated_correct + len(wrong_types) == matched, "Type accuracy metric and wrong_entity_types must reconcile exactly"


def test_closed_world_precision(tmp_path):
    """In closed_world mode, unmatched entities are false positives and precision is calculable."""
    store, relmgr, resolver = _setup(tmp_path)

    e1 = resolver.resolve(_cand("EEPROM", "Memory")).entity
    e2 = resolver.resolve(_cand("I2C", "Interface")).entity

    prov = Provenance(source_document_id="doc1", chunk_id="c1", source_text="EEPROM uses I2C.")
    relmgr.assert_relationship(e1.id, e2.id, "USES_INTERFACE", prov=prov)

    golden = GoldenDataset(
        entities=[
            {"canonical_name": "EEPROM", "entity_type": "Memory"},
            {"canonical_name": "I2C", "entity_type": "Interface"},
        ],
        relationships=[
            {"subject": "EEPROM", "relationship": "USES_INTERFACE", "object": "I2C"},
        ],
        config={"scope": "closed_world"},
    )

    evaluator = GoldenEvaluator(golden)
    res = evaluator.evaluate(store)

    ent_eval = res["entity_evaluation"]
    assert ent_eval["precision"] == 1.0
    assert ent_eval["recall"] == 1.0
    assert ent_eval["f1"] == 1.0
    assert ent_eval["scope"] == "closed_world"

    rel_eval = res["relationship_evaluation"]
    assert rel_eval["precision"] == 1.0
    assert rel_eval["recall"] == 1.0
    assert rel_eval["f1"] == 1.0


def test_reviewed_entities_precision(tmp_path):
    """Open-world with reviewed_entities: precision is computed only over reviewed items."""
    store, _, resolver = _setup(tmp_path)

    resolver.resolve(_cand("EEPROM", "Memory"))
    resolver.resolve(_cand("I2C", "Interface"))
    resolver.resolve(_cand("ExtraDevice", "Component"))

    golden = GoldenDataset(
        entities=[
            {"canonical_name": "EEPROM", "entity_type": "Memory"},
            {"canonical_name": "I2C", "entity_type": "Interface"},
        ],
        reviewed_entities=[
            {"canonical_name": "ExtraDevice", "verdict": "CORRECT"},
        ],
    )

    evaluator = GoldenEvaluator(golden)
    res = evaluator.evaluate(store)

    ent_eval = res["entity_evaluation"]
    # 2 golden matches + 1 reviewed entity = 3 reviewed total, 2 true positives
    assert ent_eval["precision"] is not None
    assert round(ent_eval["precision"], 4) == round(2 / 3, 4)
    assert ent_eval["recall"] == 1.0
    assert ent_eval["f1"] is not None
    assert ent_eval["total_reviewed"] == 3
    assert ent_eval["scope"] == "open_world"

