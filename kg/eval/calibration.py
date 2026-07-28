"""Human Calibration Sample Generator & Reporter.

Generates a representative ~20 candidate calibration sample from AI-judged
evaluation samples to validate AI judge accuracy and diagnose systematic
extraction failure modes.
"""
from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any, Optional


ERROR_CATEGORIES = [
    "PARSER_ARTIFACT",
    "WRONG_ENTITY_TYPE",
    "FALSE_ENTITY",
    "WRONG_PREDICATE",
    "FALSE_RELATIONSHIP",
    "WRONG_SUBJECT",
    "WRONG_OBJECT",
    "COOCCURRENCE_ONLY",
    "INSUFFICIENT_EVIDENCE",
    "OTHER",
]


class CalibrationSampler:
    """Samples ~20 representative candidates (5 AI_CORRECT, 5 AI_INCORRECT, 10 AI_UNCERTAIN).

    Stratified across entities/relationships, document formats, evidence support types,
    and uncertainty reasons. Uses a deterministic random seed.
    """

    @staticmethod
    def generate_human_question(candidate: dict) -> str:
        c_type = candidate.get("candidate_type") or ("ENTITY" if "canonical_name" in candidate or "entity" in candidate else "RELATIONSHIP")
        if c_type == "ENTITY":
            name = candidate.get("canonical_name") or candidate.get("entity", "")
            etype = candidate.get("entity_type") or candidate.get("assigned_entity_type", "")
            return f"Does the evidence support that '{name}' is a {etype}?"
        else:
            subj = candidate.get("subject", "")
            rel = candidate.get("relationship", "")
            obj = candidate.get("object", "")
            return f"Does the evidence support: {subj} --{rel}--> {obj}?"

    @classmethod
    def sample(
        cls,
        judged_sample: dict,
        target_count: int = 20,
        seed: int = 42,
    ) -> dict[str, Any]:
        rng = random.Random(seed)

        ent_candidates = judged_sample.get("entity_candidates", [])
        rel_candidates = judged_sample.get("relationship_candidates", [])

        tagged_entities = [dict(c, **{"_kind": "ENTITY", "_index": i}) for i, c in enumerate(ent_candidates)]
        tagged_rels = [dict(c, **{"_kind": "RELATIONSHIP", "_index": i}) for i, c in enumerate(rel_candidates)]
        all_candidates = tagged_entities + tagged_rels

        ai_correct = [c for c in all_candidates if c.get("ai_verdict") == "AI_CORRECT"]
        ai_incorrect = [c for c in all_candidates if c.get("ai_verdict") == "AI_INCORRECT"]
        ai_uncertain = [c for c in all_candidates if c.get("ai_verdict") == "AI_UNCERTAIN"]

        selected: list[dict] = []
        selected_keys: set[str] = set()

        def _key(c: dict) -> str:
            if c["_kind"] == "ENTITY":
                return f"E::{c.get('canonical_name')}"
            return f"R::{c.get('subject')}::{c.get('relationship')}::{c.get('object')}"

        def _select_stratified(pool: list[dict], count: int, priority_key: str = "") -> list[dict]:
            if not pool or count <= 0:
                return []
            shuffled = list(pool)
            rng.shuffle(shuffled)

            by_strata: dict[str, list[dict]] = {}
            for item in shuffled:
                val = item.get(priority_key) or item.get("_kind") or "default"
                by_strata.setdefault(str(val), []).append(item)

            chosen: list[dict] = []
            strata_keys = sorted(by_strata.keys())
            while len(chosen) < count and any(by_strata.values()):
                for sk in strata_keys:
                    if len(chosen) >= count:
                        break
                    if by_strata[sk]:
                        c = by_strata[sk].pop(0)
                        k = _key(c)
                        if k not in selected_keys:
                            selected_keys.add(k)
                            chosen.append(c)
            return chosen

        # 1. Target 5 AI_CORRECT
        chosen_correct = _select_stratified(ai_correct, 5, priority_key="evidence_support")
        selected.extend(chosen_correct)

        # 2. Target 5 AI_INCORRECT
        chosen_incorrect = _select_stratified(ai_incorrect, 5, priority_key="entity_type")
        selected.extend(chosen_incorrect)

        # 3. Target 10 AI_UNCERTAIN
        chosen_uncertain = _select_stratified(ai_uncertain, 10, priority_key="uncertainty_reason")
        selected.extend(chosen_uncertain)

        calibration_records: list[dict[str, Any]] = []
        for c in selected:
            kind = c["_kind"]
            rec: dict[str, Any] = {
                "candidate_type": kind,
            }
            if kind == "ENTITY":
                rec["entity"] = c.get("canonical_name", "")
                rec["assigned_entity_type"] = c.get("entity_type", "")
            else:
                rec["subject"] = c.get("subject", "")
                rec["subject_type"] = c.get("subject_type", "")
                rec["relationship"] = c.get("relationship", "")
                rec["object"] = c.get("object", "")
                rec["object_type"] = c.get("object_type", "")

            rec["primary_source_text"] = c.get("primary_source_text") or c.get("source_text")
            rec["previous_chunk_text"] = c.get("previous_chunk_text")
            rec["next_chunk_text"] = c.get("next_chunk_text")
            rec["section_path"] = c.get("section_path")
            rec["document"] = c.get("source_document")
            rec["location"] = c.get("location")
            rec["parse_quality"] = c.get("parse_quality", "ok")

            rec["ai_verdict"] = c.get("ai_verdict")
            rec["ai_confidence"] = c.get("ai_confidence")
            rec["ai_reason"] = c.get("ai_reason")
            rec["evidence_support"] = c.get("evidence_support")
            rec["supporting_evidence"] = c.get("supporting_evidence", [])
            rec["uncertainty_reason"] = c.get("uncertainty_reason")

            rec["human_verdict"] = ""
            rec["human_notes"] = ""
            rec["error_category"] = ""
            rec["human_question"] = cls.generate_human_question(c)

            calibration_records.append(rec)

        verdict_counts = {
            "AI_CORRECT": sum(1 for r in calibration_records if r["ai_verdict"] == "AI_CORRECT"),
            "AI_INCORRECT": sum(1 for r in calibration_records if r["ai_verdict"] == "AI_INCORRECT"),
            "AI_UNCERTAIN": sum(1 for r in calibration_records if r["ai_verdict"] == "AI_UNCERTAIN"),
        }
        type_counts = {
            "ENTITY": sum(1 for r in calibration_records if r["candidate_type"] == "ENTITY"),
            "RELATIONSHIP": sum(1 for r in calibration_records if r["candidate_type"] == "RELATIONSHIP"),
        }
        reasons_sampled = sorted(list({r["uncertainty_reason"] for r in calibration_records if r["uncertainty_reason"]}))

        return {
            "calibration_sample": calibration_records,
            "diagnostics": {
                "total_sampled": len(calibration_records),
                "verdict_counts": verdict_counts,
                "type_counts": type_counts,
                "uncertainty_reasons_sampled": reasons_sampled,
                "seed": seed,
            },
            "instructions": (
                "HUMAN CALIBRATION SAMPLE INSTRUCTIONS:\n"
                "Review each candidate and set human_verdict to CORRECT, INCORRECT, or UNCERTAIN.\n"
                "Allowed human_verdict values: CORRECT, INCORRECT, UNCERTAIN.\n"
                "If human_verdict is INCORRECT, optionally set error_category to one of:\n"
                "  PARSER_ARTIFACT, WRONG_ENTITY_TYPE, FALSE_ENTITY, WRONG_PREDICATE,\n"
                "  FALSE_RELATIONSHIP, WRONG_SUBJECT, WRONG_OBJECT, COOCCURRENCE_ONLY,\n"
                "  INSUFFICIENT_EVIDENCE, OTHER.\n"
                "Run 'python -m kg.cli evaluation-calibrate tests/golden/calibration_sample.json' when done."
            ),
        }


class CalibrationEvaluator:
    """Analyzes a human-labeled calibration sample."""

    @staticmethod
    def evaluate(sample_data: dict) -> dict[str, Any]:
        records = sample_data.get("calibration_sample", [])
        if not records and isinstance(sample_data, list):
            records = sample_data

        reviewed = [
            r for r in records
            if r.get("human_verdict") in ("CORRECT", "INCORRECT", "UNCERTAIN")
        ]

        if not reviewed:
            return {
                "total_human_reviewed": 0,
                "total_sample_size": len(records),
                "message": "No human verdicts entered yet. Label items with CORRECT, INCORRECT, or UNCERTAIN.",
            }

        def _calc_stats(items: list[dict]) -> dict[str, Any]:
            if not items:
                return {
                    "total_reviewed": 0,
                    "agreements": 0,
                    "agreement_rate": None,
                    "ai_correct_agreements": 0,
                    "ai_incorrect_agreements": 0,
                    "ai_uncertain_breakdown": {},
                    "ai_false_positives": 0,
                    "ai_false_negatives": 0,
                    "human_uncertain_count": 0,
                    "error_categories": {},
                    "diagnostic_error_categories": {},
                    "diagnostic_subcategories": {},
                }

            total = len(items)
            agreements = 0
            ai_correct_agree = 0
            ai_incorrect_agree = 0
            ai_fp = 0
            ai_fn = 0
            human_unc = sum(1 for i in items if i.get("human_verdict") == "UNCERTAIN")

            ai_unc_breakdown: dict[str, dict[str, int]] = {}
            error_cats: dict[str, int] = {}
            diag_error_cats: dict[str, int] = {}
            diag_subcats: dict[str, int] = {}

            for i in items:
                ai = i.get("ai_verdict", "")
                human = i.get("human_verdict", "")
                ai_norm = ai.replace("AI_", "") if ai.startswith("AI_") else ai

                if ai_norm == human:
                    agreements += 1
                    if ai == "AI_CORRECT":
                        ai_correct_agree += 1
                    elif ai == "AI_INCORRECT":
                        ai_incorrect_agree += 1

                if ai == "AI_CORRECT" and human == "INCORRECT":
                    ai_fp += 1
                elif ai == "AI_INCORRECT" and human == "CORRECT":
                    ai_fn += 1

                if ai == "AI_UNCERTAIN":
                    reason = i.get("uncertainty_reason") or "OTHER"
                    ai_unc_breakdown.setdefault(reason, {"total": 0, "human_CORRECT": 0, "human_INCORRECT": 0, "human_UNCERTAIN": 0})
                    ai_unc_breakdown[reason]["total"] += 1
                    if human in ("CORRECT", "INCORRECT", "UNCERTAIN"):
                        ai_unc_breakdown[reason][f"human_{human}"] += 1

                if human == "INCORRECT":
                    cat = i.get("error_category") or "UNSPECIFIED"
                    error_cats[cat] = error_cats.get(cat, 0) + 1
                    diag_cat = i.get("diagnostic_error_category")
                    if diag_cat:
                        diag_error_cats[diag_cat] = diag_error_cats.get(diag_cat, 0) + 1
                    diag_sub = i.get("diagnostic_subcategory")
                    if diag_sub:
                        diag_subcats[diag_sub] = diag_subcats.get(diag_sub, 0) + 1

            return {
                "total_reviewed": total,
                "agreements": agreements,
                "agreement_rate": round(agreements / total, 4) if total > 0 else None,
                "ai_correct_agreements": ai_correct_agree,
                "ai_incorrect_agreements": ai_incorrect_agree,
                "ai_uncertain_breakdown": ai_unc_breakdown,
                "ai_false_positives": ai_fp,
                "ai_false_negatives": ai_fn,
                "human_uncertain_count": human_unc,
                "error_categories": error_cats,
                "diagnostic_error_categories": diag_error_cats,
                "diagnostic_subcategories": diag_subcats,
            }

        overall = _calc_stats(reviewed)
        entities = _calc_stats([r for r in reviewed if r.get("candidate_type") == "ENTITY"])
        relationships = _calc_stats([r for r in reviewed if r.get("candidate_type") == "RELATIONSHIP"])

        all_errors = overall["error_categories"]
        dominant_failure_mode = None
        if all_errors:
            dominant_failure_mode = max(all_errors.items(), key=lambda x: x[1])[0]

        diag_errors = overall["diagnostic_error_categories"]
        dominant_diagnostic_failure_mode = None
        if diag_errors:
            dominant_diagnostic_failure_mode = max(diag_errors.items(), key=lambda x: x[1])[0]

        return {
            "total_human_reviewed": len(reviewed),
            "total_sample_size": len(records),
            "overall": overall,
            "entities": entities,
            "relationships": relationships,
            "dominant_extraction_failure_mode": dominant_failure_mode,
            "dominant_diagnostic_failure_mode": dominant_diagnostic_failure_mode,
        }
