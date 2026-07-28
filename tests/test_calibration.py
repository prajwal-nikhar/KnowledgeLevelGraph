"""Unit tests for the Human Calibration Sampler and Evaluator (kg/eval/calibration.py)."""
from __future__ import annotations

import json
from pathlib import Path

from kg.eval import CalibrationEvaluator, CalibrationSampler


def test_1_strata_representation_and_sampling():
    """Requested strata (5 AI_CORRECT, 5 AI_INCORRECT, 10 AI_UNCERTAIN) are represented."""
    sample_data = {
        "entity_candidates": [
            {
                "canonical_name": f"E_CORRECT_{i}",
                "entity_type": "Component",
                "source_text": f"E_CORRECT_{i} exists",
                "ai_verdict": "AI_CORRECT",
                "ai_confidence": 0.95,
                "ai_reason": "Match",
                "evidence_support": "DIRECT",
            }
            for i in range(5)
        ] + [
            {
                "canonical_name": f"E_INCORRECT_{i}",
                "entity_type": "CANSignal",
                "source_text": f"E_INCORRECT_{i}",
                "ai_verdict": "AI_INCORRECT",
                "ai_confidence": 0.90,
                "ai_reason": "Fragment",
                "evidence_support": "CONTRADICTED",
            }
            for i in range(5)
        ],
        "relationship_candidates": [
            {
                "subject": f"Subj_{i}",
                "subject_type": "Component",
                "relationship": "USES_INTERFACE",
                "object": f"Obj_{i}",
                "object_type": "Interface",
                "source_text": f"Subj_{i} uses Obj_{i}",
                "ai_verdict": "AI_UNCERTAIN",
                "ai_confidence": 0.65,
                "ai_reason": "No predicate",
                "evidence_support": "INSUFFICIENT",
                "uncertainty_reason": "PREDICATE_NOT_ESTABLISHED" if i < 5 else "INSUFFICIENT_CONTEXT",
            }
            for i in range(10)
        ],
    }

    res = CalibrationSampler.sample(sample_data, target_count=20, seed=42)
    records = res["calibration_sample"]

    assert len(records) == 20
    diag = res["diagnostics"]
    assert diag["verdict_counts"]["AI_CORRECT"] == 5
    assert diag["verdict_counts"]["AI_INCORRECT"] == 5
    assert diag["verdict_counts"]["AI_UNCERTAIN"] == 10
    assert "PREDICATE_NOT_ESTABLISHED" in diag["uncertainty_reasons_sampled"]


def test_2_no_duplicates_in_calibration_sample():
    """No duplicate candidates occur in the calibration sample."""
    sample_data = {
        "entity_candidates": [
            {
                "canonical_name": "UniqueComp",
                "entity_type": "Component",
                "source_text": "Text",
                "ai_verdict": "AI_CORRECT",
                "ai_confidence": 0.95,
            }
        ],
        "relationship_candidates": [
            {
                "subject": "A",
                "relationship": "USES",
                "object": "B",
                "source_text": "Text",
                "ai_verdict": "AI_CORRECT",
                "ai_confidence": 0.95,
            }
        ],
    }

    res = CalibrationSampler.sample(sample_data, target_count=20, seed=42)
    records = res["calibration_sample"]
    # Only 2 distinct candidates exist, should not duplicate to reach 20
    assert len(records) == 2
    keys = [r.get("entity") or f"{r.get('subject')}::{r.get('relationship')}::{r.get('object')}" for r in records]
    assert len(keys) == len(set(keys))


def test_3_human_verdict_remains_empty():
    """human_verdict remains empty string upon sampling."""
    sample_data = {
        "entity_candidates": [
            {
                "canonical_name": "Comp1",
                "entity_type": "Component",
                "source_text": "Comp1 text",
                "ai_verdict": "AI_CORRECT",
                "ai_confidence": 0.95,
            }
        ]
    }

    res = CalibrationSampler.sample(sample_data, target_count=10, seed=42)
    records = res["calibration_sample"]
    for r in records:
        assert r["human_verdict"] == ""
        assert r["human_notes"] == ""
        assert "human_question" in r
        assert len(r["human_question"]) > 0


def test_4_ai_fields_preserved_exactly():
    """AI verdict, confidence, reason, evidence_support, and uncertainty_reason are preserved."""
    cand = {
        "canonical_name": "STM32L496VG",
        "entity_type": "Microcontroller",
        "primary_source_text": "STM32L496VG MCU",
        "previous_chunk_text": "Prev",
        "next_chunk_text": "Next",
        "section_path": "Sec",
        "source_document": "Doc1",
        "location": "page:1",
        "parse_quality": "ok",
        "ai_verdict": "AI_CORRECT",
        "ai_confidence": 0.92,
        "ai_reason": "Exact primary match",
        "evidence_support": "DIRECT",
        "supporting_evidence": ["primary_source_text"],
        "uncertainty_reason": None,
    }

    sample_data = {"entity_candidates": [cand]}
    res = CalibrationSampler.sample(sample_data, target_count=1, seed=42)
    rec = res["calibration_sample"][0]

    assert rec["ai_verdict"] == "AI_CORRECT"
    assert rec["ai_confidence"] == 0.92
    assert rec["ai_reason"] == "Exact primary match"
    assert rec["evidence_support"] == "DIRECT"
    assert rec["supporting_evidence"] == ["primary_source_text"]
    assert rec["uncertainty_reason"] is None


def test_5_uncertainty_reasons_are_represented():
    """Uncertainty reasons (e.g. PREDICATE_NOT_ESTABLISHED, OBJECT_AMBIGUOUS) are represented in sample."""
    sample_data = {
        "relationship_candidates": [
            {
                "subject": f"S{i}",
                "relationship": "USES",
                "object": f"O{i}",
                "source_text": "Text",
                "ai_verdict": "AI_UNCERTAIN",
                "uncertainty_reason": "PREDICATE_NOT_ESTABLISHED" if i % 2 == 0 else "OBJECT_AMBIGUOUS",
            }
            for i in range(10)
        ]
    }

    res = CalibrationSampler.sample(sample_data, target_count=10, seed=42)
    reasons = res["diagnostics"]["uncertainty_reasons_sampled"]
    assert "PREDICATE_NOT_ESTABLISHED" in reasons
    assert "OBJECT_AMBIGUOUS" in reasons


def test_6_deterministic_seed_reproducible_sample():
    """Deterministic seed produces identical sample on repeated calls."""
    sample_data = {
        "entity_candidates": [
            {"canonical_name": f"E{i}", "entity_type": "Component", "ai_verdict": "AI_CORRECT"} for i in range(20)
        ]
    }

    s1 = CalibrationSampler.sample(sample_data, target_count=5, seed=12345)
    s2 = CalibrationSampler.sample(sample_data, target_count=5, seed=12345)

    names1 = [r["entity"] for r in s1["calibration_sample"]]
    names2 = [r["entity"] for r in s2["calibration_sample"]]
    assert names1 == names2


def test_7_calibration_evaluator_agreement_and_error_taxonomy():
    """CalibrationEvaluator correctly calculates AI/human agreement and error category counts."""
    calibration_sample = {
        "calibration_sample": [
            {
                "candidate_type": "ENTITY",
                "entity": "E1",
                "ai_verdict": "AI_CORRECT",
                "human_verdict": "CORRECT",  # Agree
            },
            {
                "candidate_type": "ENTITY",
                "entity": "E2",
                "ai_verdict": "AI_CORRECT",
                "human_verdict": "INCORRECT",  # FP
                "error_category": "WRONG_ENTITY_TYPE",
            },
            {
                "candidate_type": "RELATIONSHIP",
                "subject": "R1",
                "relationship": "USES",
                "object": "O1",
                "ai_verdict": "AI_UNCERTAIN",
                "uncertainty_reason": "PREDICATE_NOT_ESTABLISHED",
                "human_verdict": "INCORRECT",
                "error_category": "COOCCURRENCE_ONLY",
            },
            {
                "candidate_type": "RELATIONSHIP",
                "subject": "R2",
                "relationship": "USES",
                "object": "O2",
                "ai_verdict": "AI_INCORRECT",
                "human_verdict": "INCORRECT",  # Agree
                "error_category": "PARSER_ARTIFACT",
            },
        ]
    }

    report = CalibrationEvaluator.evaluate(calibration_sample)

    assert report["total_human_reviewed"] == 4
    tot = report["overall"]
    assert tot["agreements"] == 2
    assert tot["agreement_rate"] == 0.50
    assert tot["ai_false_positives"] == 1
    assert tot["error_categories"]["WRONG_ENTITY_TYPE"] == 1
    assert tot["error_categories"]["COOCCURRENCE_ONLY"] == 1
    assert tot["error_categories"]["PARSER_ARTIFACT"] == 1
    assert report["dominant_extraction_failure_mode"] in ("WRONG_ENTITY_TYPE", "COOCCURRENCE_ONLY", "PARSER_ARTIFACT")


def test_8_separate_entity_and_relationship_agreement():
    """Entity and relationship agreement are reported separately in calibration report."""
    calibration_sample = {
        "calibration_sample": [
            {
                "candidate_type": "ENTITY",
                "entity": "E1",
                "ai_verdict": "AI_CORRECT",
                "human_verdict": "CORRECT",
            },
            {
                "candidate_type": "RELATIONSHIP",
                "subject": "S1",
                "relationship": "USES",
                "object": "O1",
                "ai_verdict": "AI_CORRECT",
                "human_verdict": "INCORRECT",
            },
        ]
    }

    report = CalibrationEvaluator.evaluate(calibration_sample)

    ent = report["entities"]
    rel = report["relationships"]

    assert ent["total_reviewed"] == 1
    assert ent["agreement_rate"] == 1.0
    assert ent["ai_false_positives"] == 0

    assert rel["total_reviewed"] == 1
    assert rel["agreement_rate"] == 0.0
    assert rel["ai_false_positives"] == 1
