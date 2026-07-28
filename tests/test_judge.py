"""Unit tests for the AI Evidence Judge and Triage system (kg/eval/judge.py)."""
from __future__ import annotations

import json
from pathlib import Path

from kg.eval import EvidenceJudge, GoldenDataset, JudgeAudit, ReviewQueue


def test_1_missing_evidence_produces_ai_uncertain():
    """Missing evidence -> AI_UNCERTAIN with confidence 0.50 and MISSING_EVIDENCE reason."""
    judge = EvidenceJudge()

    # Entity without evidence
    ent = {
        "canonical_name": "STM32L496VG",
        "entity_type": "Microcontroller",
        "source_text": None,
        "primary_source_text": None,
        "evidence_status": "MISSING",
    }
    j_ent = judge.judge_entity(ent)
    assert j_ent["ai_verdict"] == "AI_UNCERTAIN"
    assert j_ent["ai_confidence"] == 0.50
    assert j_ent["evidence_support"] == "INSUFFICIENT"
    assert j_ent["uncertainty_reason"] == "MISSING_EVIDENCE"

    # Relationship without evidence
    rel = {
        "subject": "STM32L496VG",
        "relationship": "USES_INTERFACE",
        "object": "I2C",
        "source_text": "",
        "primary_source_text": "",
        "evidence_status": "MISSING",
    }
    j_rel = judge.judge_relationship(rel)
    assert j_rel["ai_verdict"] == "AI_UNCERTAIN"
    assert j_rel["ai_confidence"] == 0.50
    assert j_rel["uncertainty_reason"] == "MISSING_EVIDENCE"


def test_2_sentence_fragment_candidate_rejected():
    """Sentence fragment candidate is rejected as AI_INCORRECT with CONTRADICTED support."""
    judge = EvidenceJudge()

    fragments = [
        "It",
        "used",
        "time there",
        "If in the local controller there",
        "DT46 is supported or not",
        "help parameter is used to clear the local",
    ]

    for frag in fragments:
        ent = {
            "canonical_name": frag,
            "entity_type": "Component",
            "source_text": f"This text mentions {frag} in detail.",
            "evidence_status": "AVAILABLE",
        }
        j_ent = judge.judge_entity(ent)
        assert j_ent["ai_verdict"] == "AI_INCORRECT", f"Fragment '{frag}' was not rejected"
        assert j_ent["ai_confidence"] >= 0.90
        assert j_ent["evidence_support"] == "CONTRADICTED"


def test_3_cooccurrence_alone_does_not_establish_relationship():
    """Co-occurrence alone without predicate signals -> AI_UNCERTAIN + PREDICATE_NOT_ESTABLISHED."""
    judge = EvidenceJudge()

    rel = {
        "subject": "TIM15",
        "subject_type": "Timer",
        "relationship": "HAS_STATE",
        "object": "TIM16",
        "object_type": "Timer",
        "source_text": "The board features TIM15 and TIM16 timers.",
        "primary_source_text": "The board features TIM15 and TIM16 timers.",
        "evidence_status": "AVAILABLE",
    }
    j_rel = judge.judge_relationship(rel)
    assert j_rel["ai_verdict"] == "AI_UNCERTAIN"
    assert j_rel["evidence_support"] == "INSUFFICIENT"
    assert j_rel["uncertainty_reason"] == "PREDICATE_NOT_ESTABLISHED"
    assert j_rel["ai_confidence"] < 0.70


def test_4_strong_direct_evidence_produces_ai_correct():
    """Strong direct evidence produces DIRECT support and AI_CORRECT."""
    judge = EvidenceJudge()

    ent = {
        "canonical_name": "STM32L496VG",
        "entity_type": "Microcontroller",
        "primary_source_text": "The main processor is an STM32L496VG microcontroller running at 80MHz.",
        "evidence_status": "AVAILABLE",
    }
    j_ent = judge.judge_entity(ent)
    assert j_ent["ai_verdict"] == "AI_CORRECT"
    assert j_ent["evidence_support"] == "DIRECT"
    assert j_ent["supporting_evidence"] == ["primary_source_text"]
    assert j_ent["ai_confidence"] >= 0.90

    rel = {
        "subject": "EEPROM",
        "subject_type": "Memory",
        "relationship": "USES_INTERFACE",
        "object": "I2C",
        "object_type": "Interface",
        "primary_source_text": "The EEPROM memory chip communicates via I2C bus.",
        "evidence_status": "AVAILABLE",
    }
    j_rel = judge.judge_relationship(rel)
    assert j_rel["ai_verdict"] == "AI_CORRECT"
    assert j_rel["evidence_support"] == "DIRECT"
    assert j_rel["supporting_evidence"] == ["primary_source_text"]
    assert j_rel["ai_confidence"] >= 0.85


def test_5_contextual_support_from_previous_chunk():
    """Primary evidence insufficient alone, but previous chunk text establishes CONTEXTUAL support."""
    judge = EvidenceJudge()

    rel = {
        "subject": "NGCLOWRF-276",
        "subject_type": "Requirement",
        "relationship": "DEFINES",
        "object": "Boost function",
        "object_type": "Function",
        "primary_source_text": "NGCLOWRF-276",
        "previous_chunk_text": "Requirement Specification: NGCLOWRF-276 defines Boost function.",
        "section_path": "Requirements / 3.1 Functions",
        "evidence_status": "AVAILABLE",
    }
    j_rel = judge.judge_relationship(rel)
    assert j_rel["ai_verdict"] == "AI_CORRECT"
    assert j_rel["evidence_support"] == "CONTEXTUAL"
    assert "previous_chunk_text" in j_rel["supporting_evidence"] or "section_heading" in j_rel["supporting_evidence"]


def test_6_spreadsheet_headers_provide_contextual_support():
    """Spreadsheet headers and row structure provide CONTEXTUAL support."""
    judge = EvidenceJudge()

    rel = {
        "subject": "NGCLOWRF-4005",
        "subject_type": "Requirement",
        "relationship": "REQUIRES",
        "object": "Solar module",
        "object_type": "Component",
        "primary_source_text": "NGCLOWRF-4005 | Solar module",
        "table_headers": ["Requirement ID", "Required Component"],
        "section_path": "Sheet1 / Requirements Table",
        "evidence_status": "AVAILABLE",
    }
    j_rel = judge.judge_relationship(rel)
    assert j_rel["ai_verdict"] == "AI_CORRECT"
    assert j_rel["evidence_support"] == "CONTEXTUAL"
    assert "table_headers" in j_rel["supporting_evidence"]


def test_7_degraded_pdf_evidence_reduces_confidence():
    """Degraded PDF parse quality caps confidence and sets DEGRADED_PARSE reason when ambiguous."""
    judge = EvidenceJudge()

    ent = {
        "canonical_name": "UnknownSensor",
        "entity_type": "Sensor",
        "primary_source_text": "Unclear OCR text: Sens... 123",
        "parse_quality": "degraded",
        "evidence_status": "AVAILABLE",
    }
    j_ent = judge.judge_entity(ent)
    assert j_ent["ai_verdict"] == "AI_UNCERTAIN"
    assert j_ent["uncertainty_reason"] == "DEGRADED_PARSE"
    assert j_ent["ai_confidence"] <= 0.60


def test_8_contradictory_evidence_produces_ai_incorrect():
    """Evidence explicitly contradicting relationship produces CONTRADICTED and AI_INCORRECT."""
    judge = EvidenceJudge()

    rel = {
        "subject": "TIM15",
        "relationship": "HAS_STATE",
        "object": "TIM16",
        "primary_source_text": "There is no HAS_STATE relationship between TIM15 and TIM16.",
        "evidence_status": "AVAILABLE",
    }
    j_rel = judge.judge_relationship(rel)
    assert j_rel["ai_verdict"] == "AI_INCORRECT"
    assert j_rel["evidence_support"] == "CONTRADICTED"
    assert j_rel["uncertainty_reason"] == "CONFLICTING_EVIDENCE"


def test_9_ai_verdict_never_modifies_golden_labels(tmp_path):
    """AI verdict process never alters GoldenDataset files or human verdicts."""
    golden_dir = tmp_path / "golden"
    golden_dir.mkdir()
    ent_file = golden_dir / "entities.json"
    ent_data = [{"canonical_name": "EEPROM", "entity_type": "Memory"}]
    with open(ent_file, "w", encoding="utf-8") as f:
        json.dump(ent_data, f)

    golden = GoldenDataset.load(golden_dir)
    original_entities = json.dumps(golden.entities)

    judge = EvidenceJudge()
    sample = {
        "entity_candidates": [
            {"canonical_name": "EEPROM", "entity_type": "Sensor", "source_text": "EEPROM text", "human_verdict": "", "human_notes": ""}
        ]
    }
    judged = judge.judge_sample(sample)

    assert json.dumps(golden.entities) == original_entities
    assert ent_file.read_text(encoding="utf-8") == json.dumps(ent_data)
    assert judged["entity_candidates"][0]["human_verdict"] == ""


def test_10_judge_audit_comparison():
    """JudgeAudit correctly calculates agreement rate and precision metrics."""
    judged_sample = {
        "entity_candidates": [
            {
                "canonical_name": "E1",
                "ai_verdict": "AI_CORRECT",
                "human_verdict": "CORRECT",
            },
            {
                "canonical_name": "E2",
                "ai_verdict": "AI_CORRECT",
                "human_verdict": "INCORRECT",
            },
            {
                "canonical_name": "E3",
                "ai_verdict": "AI_INCORRECT",
                "human_verdict": "INCORRECT",
            },
            {
                "canonical_name": "E4",
                "ai_verdict": "AI_INCORRECT",
                "human_verdict": "CORRECT",
            },
        ]
    }

    audit = JudgeAudit.compare(judged_sample)

    assert audit["total_reviewed"] == 4
    assert audit["agreements"] == 2
    assert audit["agreement_rate"] == 0.50
    assert audit["ai_false_positives"] == 1
    assert audit["ai_false_positive_rate"] == 0.50
    assert audit["ai_false_negatives"] == 1
    assert audit["ai_false_negative_rate"] == 0.50
    assert audit["human_validated_precision"] == 0.50
