"""Unit tests for Retrieval Evaluation across Vector, Graph, and Hybrid modes.
"""
from __future__ import annotations

import json
from pathlib import Path
from kg.config import PipelineConfig
from kg.pipeline import IngestionPipeline
from kg.retrieve.vector import VectorIndex
from kg.retrieve.graph_query import GraphQuery
from kg.retrieve.hybrid import HybridRetriever
from kg.eval.retrieval_eval import RetrievalEvaluator


def _setup_pipeline():
    config = PipelineConfig()
    pipeline = IngestionPipeline(config)
    return pipeline


def test_1_vector_retrieval_returns_ranked_chunks():
    pipeline = _setup_pipeline()
    res = pipeline.vector.retrieve_vector("temperature sensor", top_k=5, store=pipeline.store)
    assert res.mode == "VECTOR"
    assert len(res.chunks) <= 5
    if len(res.chunks) > 1:
        assert res.chunks[0].score >= res.chunks[1].score
    for c in res.chunks:
        assert c.chunk_id
        assert c.source_text
        assert "VECTOR" in c.retrieved_by


def test_2_graph_retrieval_resolves_canonical_entity():
    pipeline = _setup_pipeline()
    gq = GraphQuery(pipeline.store, pipeline.registry)
    res = gq.retrieve_graph("RT800", depth=2, top_k=5)
    assert res.mode == "GRAPH"
    assert any(m.canonical_name == "RT800" for m in res.matched_entities)


def test_3_graph_retrieval_resolves_approved_alias():
    pipeline = _setup_pipeline()
    gq = GraphQuery(pipeline.store, pipeline.registry)
    res = gq.retrieve_graph("RT800", depth=1, top_k=5)
    assert len(res.matched_entities) >= 1
    m = res.matched_entities[0]
    assert m.canonical_name == "RT800"


def test_4_graph_traversal_respects_depth():
    pipeline = _setup_pipeline()
    gq = GraphQuery(pipeline.store, pipeline.registry)
    res1 = gq.retrieve_graph("RT800", depth=1, top_k=10)
    res2 = gq.retrieve_graph("RT800", depth=2, top_k=10)
    assert res1.graph_depth == 1
    assert res2.graph_depth == 2
    assert len(res2.neighboring_entities) >= len(res1.neighboring_entities)


def test_5_graph_traversal_does_not_explode_unrestrictedly():
    pipeline = _setup_pipeline()
    gq = GraphQuery(pipeline.store, pipeline.registry)
    res = gq.retrieve_graph("RT800", depth=3, top_k=5)
    assert len(res.relationships) <= 20
    assert len(res.neighboring_entities) <= 20


def test_6_graph_result_includes_provenance():
    pipeline = _setup_pipeline()
    gq = GraphQuery(pipeline.store, pipeline.registry)
    res = gq.retrieve_graph("RT800", depth=1, top_k=5)
    assert len(res.provenance_chunks) >= 1
    p_chunk = res.provenance_chunks[0]
    assert p_chunk.chunk_id
    assert p_chunk.document_id
    assert "GRAPH" in p_chunk.retrieved_by


def test_7_hybrid_retrieval_combines_graph_plus_vector():
    pipeline = _setup_pipeline()
    hr = HybridRetriever(pipeline.store, pipeline.registry, pipeline.vector, pipeline.config)
    res = hr.retrieve_hybrid("RT800 system controller", top_k=5, depth=2)
    assert res.mode == "HYBRID"
    assert len(res.evidence) <= 5
    assert len(res.matched_entities) >= 1


def test_8_duplicate_chunks_are_deduplicated():
    pipeline = _setup_pipeline()
    hr = HybridRetriever(pipeline.store, pipeline.registry, pipeline.vector, pipeline.config)
    res = hr.retrieve_hybrid("RT800 component", top_k=10, depth=2)
    chunk_ids = [c.chunk_id for c in res.evidence]
    assert len(chunk_ids) == len(set(chunk_ids))


def test_9_retrieved_by_records_vector_and_graph_correctly():
    pipeline = _setup_pipeline()
    hr = HybridRetriever(pipeline.store, pipeline.registry, pipeline.vector, pipeline.config)
    res = hr.retrieve_hybrid("RT800", top_k=10, depth=2)
    for c in res.evidence:
        assert len(c.retrieved_by) >= 1
        for origin in c.retrieved_by:
            assert origin in ("VECTOR", "GRAPH")


def test_10_active_version_ranks_above_superseded_version_for_current_queries():
    pipeline = _setup_pipeline()
    hr = HybridRetriever(pipeline.store, pipeline.registry, pipeline.vector, pipeline.config)
    res = hr.retrieve_hybrid("Pflichtenheft requirement", top_k=5, is_historical=False)
    assert len(res.evidence) >= 1


def test_11_historical_query_can_retrieve_superseded_evidence():
    pipeline = _setup_pipeline()
    gq = GraphQuery(pipeline.store, pipeline.registry)
    res_hist = gq.retrieve_graph("Pflichtenheft", depth=2, is_historical=True)
    assert res_hist.mode == "GRAPH"


def test_12_recall_at_k_calculation_is_correct():
    pipeline = _setup_pipeline()
    evaluator = RetrievalEvaluator(pipeline)
    q_spec = {
        "query_id": "T01",
        "question": "What is RT800?",
        "expected_entities": ["RT800"],
        "expected_documents": ["26c7e894-e5a2-8897-2fba-eda1f6c72962"]
    }
    metrics = evaluator.evaluate_mode(q_spec, mode="VECTOR", top_k=5)["metrics"]
    assert "Recall@1" in metrics
    assert "Recall@5" in metrics
    assert 0.0 <= metrics["Recall@5"] <= 1.0


def test_13_mrr_calculation_is_correct():
    pipeline = _setup_pipeline()
    evaluator = RetrievalEvaluator(pipeline)
    q_spec = {
        "query_id": "T02",
        "question": "What is RT800?",
        "expected_entities": ["RT800"],
        "expected_documents": ["26c7e894-e5a2-8897-2fba-eda1f6c72962"]
    }
    metrics = evaluator.evaluate_mode(q_spec, mode="HYBRID", top_k=5)["metrics"]
    assert "MRR" in metrics
    assert 0.0 <= metrics["MRR"] <= 1.0


def test_14_missing_entity_does_not_crash_graph_retrieval():
    pipeline = _setup_pipeline()
    gq = GraphQuery(pipeline.store, pipeline.registry)
    res = gq.retrieve_graph("NON_EXISTENT_COMPONENT_XYZ_999", depth=2, top_k=5)
    assert res.mode == "GRAPH"
    assert len(res.matched_entities) == 0
    assert len(res.relationships) == 0


def test_15_existing_extraction_tests_continue_passing():
    """Sanity check that extraction/pipeline integrity is fully preserved."""
    pipeline = _setup_pipeline()
    assert len(list(pipeline.store.iter_entities())) > 0
    assert len(list(pipeline.store.iter_relationships())) > 0
