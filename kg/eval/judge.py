"""AI-Assisted Evaluation Triage.

Rule-based evidence judge that classifies evaluation candidates as
AI_CORRECT / AI_INCORRECT / AI_UNCERTAIN based ONLY on the evidence window
attached to each candidate (primary source_text + local chunk/table/section context).

AI verdicts are NEVER golden labels. They exist solely to reduce
human review effort by triaging ambiguous cases.
"""
from __future__ import annotations

import math
import random
import re
from typing import Any, Optional


# --------------------------------------------------------------------------- #
# Linguistic / structural heuristics
# --------------------------------------------------------------------------- #

_STOP_WORDS = frozenset({
    "a", "an", "the", "is", "it", "in", "on", "at", "to", "for", "of",
    "and", "or", "but", "if", "not", "no", "by", "as", "be", "was",
    "are", "were", "been", "being", "has", "have", "had", "do", "does",
    "did", "will", "would", "shall", "should", "may", "might", "can",
    "could", "that", "this", "these", "those", "there", "here", "then",
    "than", "when", "where", "which", "who", "whom", "whose", "what",
    "how", "with", "from", "into", "used", "help", "also", "only",
    "just", "very", "so", "too", "each", "every", "all", "any", "some",
    "such", "its", "our", "your", "their", "my", "his", "her", "we",
    "they", "he", "she", "me", "him", "us", "them", "you",
})

_PART_NUMBER_RE = re.compile(
    r"^[A-Z][A-Z0-9]{2,}(?:[-_][A-Z0-9]+)*$", re.IGNORECASE
)

_TRIVIAL_RE = re.compile(r"^[0-9]+$|^.$")

_FRAGMENT_WORDS = frozenset({
    "is", "was", "are", "were", "been", "being", "or", "nor", "if", "not",
    "supported", "clear", "cleared", "used", "using", "there", "here", "local",
})


def _is_fragment(name: str) -> bool:
    """Return True if *name* looks like a sentence fragment rather than a
    legitimate entity name.
    """
    if not name or not name.strip():
        return True

    stripped = name.strip()

    if _TRIVIAL_RE.match(stripped):
        return True

    words = stripped.split()
    lower_words = [w.lower() for w in words]

    if len(words) == 1 and lower_words[0] in _STOP_WORDS:
        return True

    if len(words) >= 2:
        if lower_words[0] in _STOP_WORDS or lower_words[-1] in _STOP_WORDS:
            return True
        if lower_words[-1] in _FRAGMENT_WORDS:
            return True

    clause_markers = {"is", "was", "are", "were", "or", "if", "supported", "used"}
    if len(words) >= 3 and any(w in clause_markers for w in lower_words):
        if not re.match(r"^[A-Z0-9]+-\d+", stripped):
            return True

    stop_count = sum(1 for w in lower_words if w in _STOP_WORDS or w in _FRAGMENT_WORDS)
    if len(words) >= 2 and (stop_count / len(words)) >= 0.4:
        return True

    if len(stripped) > 80 and " " in stripped:
        if not re.match(r"^[A-Z0-9]+-\d+", stripped):
            return True

    return False


def _name_in_span(name: str, span: Optional[str]) -> bool:
    """Check if the entity name (or a close variant) appears in an evidence text span."""
    if not name or not span:
        return False

    span_upper = str(span).upper()
    name_upper = name.strip().upper()

    if name_upper in span_upper:
        return True

    words = [w for w in name_upper.split() if len(w) >= 3 and w.lower() not in _STOP_WORDS]
    if words:
        found = sum(1 for w in words if w in span_upper)
        if found >= len(words) * 0.5:
            return True

    name_clean = re.sub(r"[-_]", "", name_upper)
    if len(name_clean) >= 3 and name_clean in re.sub(r"[-_ ]", "", span_upper):
        return True

    return False


# --------------------------------------------------------------------------- #
# Evidence Judge
# --------------------------------------------------------------------------- #


class EvidenceJudge:
    """Rule-based judge that evaluates candidates using ONLY attached evidence windows.

    Never uses external engineering knowledge. Never modifies golden labels.
    """

    def judge_entity(self, candidate: dict) -> dict:
        result = dict(candidate)
        result.setdefault("human_verdict", "")
        result.setdefault("human_notes", "")

        primary_text = candidate.get("primary_source_text") or candidate.get("source_text") or ""
        prev_text = candidate.get("previous_chunk_text") or ""
        next_text = candidate.get("next_chunk_text") or ""
        sec_path = candidate.get("section_path") or ""
        tbl_headers = candidate.get("table_headers") or []
        parse_quality = candidate.get("parse_quality") or "ok"

        name = candidate.get("canonical_name", "")
        entity_type = candidate.get("entity_type", "")

        # 1. Fragment detection
        if _is_fragment(name):
            result["evidence_support"] = "CONTRADICTED"
            result["supporting_evidence"] = []
            result["uncertainty_reason"] = None
            result["ai_verdict"] = "AI_INCORRECT"
            result["ai_confidence"] = 0.95
            result["ai_reason"] = (
                f"'{name}' appears to be a sentence fragment or parser artifact "
                f"rather than a legitimate entity name."
            )
            return result

        # Check evidence spans
        found_in_primary = _name_in_span(name, primary_text)
        found_in_prev = _name_in_span(name, prev_text)
        found_in_next = _name_in_span(name, next_text)
        found_in_sec = _name_in_span(name, sec_path)
        found_in_tbl = any(_name_in_span(name, str(h)) for h in tbl_headers) if isinstance(tbl_headers, list) else False

        hardware_types = {
            "component", "memory", "microcontroller", "sensor", "interface",
            "powerregulator", "powersupply", "connector", "module", "entity",
            "ic", "transistor", "resistor", "capacitor", "inductor",
        }

        # Check explicit contradiction (e.g. part number typed as CANSignal)
        if _PART_NUMBER_RE.match(name) and entity_type.lower() not in hardware_types:
            result["evidence_support"] = "CONTRADICTED"
            result["supporting_evidence"] = []
            result["uncertainty_reason"] = "ENTITY_TYPE_AMBIGUOUS"
            result["ai_verdict"] = "AI_INCORRECT"
            result["ai_confidence"] = 0.85
            result["ai_reason"] = (
                f"'{name}' is an engineering part number but is typed as '{entity_type}', "
                f"which conflicts with hardware component semantics."
            )
            return result

        # Evaluate support
        if found_in_primary:
            result["evidence_support"] = "DIRECT"
            result["supporting_evidence"] = ["primary_source_text"]
            result["uncertainty_reason"] = None
            result["ai_verdict"] = "AI_CORRECT"
            conf = 0.92 if re.search(r"\b" + re.escape(name) + r"\b", primary_text, re.IGNORECASE) else 0.86
            if parse_quality == "degraded":
                conf = min(conf, 0.75)
            result["ai_confidence"] = round(conf, 2)
            result["ai_reason"] = f"Entity '{name}' (type: {entity_type}) is directly present in primary evidence."
            return result

        citations = []
        if found_in_prev:
            citations.append("previous_chunk_text")
        if found_in_next:
            citations.append("next_chunk_text")
        if found_in_sec:
            citations.append("section_heading")
        if found_in_tbl:
            citations.append("table_headers")

        if citations:
            result["evidence_support"] = "CONTEXTUAL"
            result["supporting_evidence"] = citations
            result["uncertainty_reason"] = None
            result["ai_verdict"] = "AI_CORRECT"
            conf = 0.88
            if parse_quality == "degraded":
                conf = min(conf, 0.75)
            result["ai_confidence"] = round(conf, 2)
            result["ai_reason"] = f"Entity '{name}' (type: {entity_type}) is supported by local context: {', '.join(citations)}."
            return result

        # No evidence found
        result["evidence_support"] = "INSUFFICIENT"
        result["supporting_evidence"] = []
        if parse_quality == "degraded":
            result["uncertainty_reason"] = "DEGRADED_PARSE"
            result["ai_confidence"] = 0.50
            result["ai_reason"] = f"Parse quality is degraded and entity '{name}' was not found in evidence window."
        elif not primary_text and not prev_text and not next_text and not tbl_headers:
            result["uncertainty_reason"] = "MISSING_EVIDENCE"
            result["ai_confidence"] = 0.50
            result["ai_reason"] = "No source evidence available to assess this candidate."
        else:
            result["uncertainty_reason"] = "INSUFFICIENT_CONTEXT"
            result["ai_confidence"] = 0.60
            result["ai_reason"] = f"Entity '{name}' was not found in primary evidence or local context window."

        result["ai_verdict"] = "AI_UNCERTAIN"
        return result

    def judge_relationship(self, candidate: dict) -> dict:
        result = dict(candidate)
        result.setdefault("human_verdict", "")
        result.setdefault("human_notes", "")

        primary_text = candidate.get("primary_source_text") or candidate.get("source_text") or ""
        prev_text = candidate.get("previous_chunk_text") or ""
        next_text = candidate.get("next_chunk_text") or ""
        sec_path = candidate.get("section_path") or ""
        tbl_headers = candidate.get("table_headers") or []
        parse_quality = candidate.get("parse_quality") or "ok"

        subject = candidate.get("subject", "")
        obj = candidate.get("object", "")
        rel_type = candidate.get("relationship", "")

        # 1. Fragment check
        if _is_fragment(subject) or _is_fragment(obj):
            bad = subject if _is_fragment(subject) else obj
            result["evidence_support"] = "CONTRADICTED"
            result["supporting_evidence"] = []
            result["uncertainty_reason"] = None
            result["ai_verdict"] = "AI_INCORRECT"
            result["ai_confidence"] = 0.93
            result["ai_reason"] = f"'{bad}' appears to be a sentence fragment or parser artifact."
            return result

        # Search subject & object across spans
        subj_in_prim = _name_in_span(subject, primary_text)
        subj_in_ctx = subj_in_prim or _name_in_span(subject, prev_text) or _name_in_span(subject, next_text) or _name_in_span(subject, sec_path)
        
        obj_in_prim = _name_in_span(obj, primary_text)
        obj_in_ctx = obj_in_prim or _name_in_span(obj, prev_text) or _name_in_span(obj, next_text) or _name_in_span(obj, sec_path)

        if not subj_in_ctx and not obj_in_ctx:
            result["evidence_support"] = "INSUFFICIENT"
            result["supporting_evidence"] = []
            result["uncertainty_reason"] = "MISSING_EVIDENCE" if (not primary_text and not prev_text) else "INSUFFICIENT_CONTEXT"
            result["ai_verdict"] = "AI_UNCERTAIN"
            result["ai_confidence"] = 0.50
            result["ai_reason"] = f"Neither subject '{subject}' nor object '{obj}' were found in the evidence window."
            return result

        if not subj_in_ctx:
            result["evidence_support"] = "INSUFFICIENT"
            result["supporting_evidence"] = []
            result["uncertainty_reason"] = "SUBJECT_AMBIGUOUS"
            result["ai_verdict"] = "AI_UNCERTAIN"
            result["ai_confidence"] = 0.55
            result["ai_reason"] = f"Subject '{subject}' was not found in the evidence window."
            return result

        if not obj_in_ctx:
            result["evidence_support"] = "INSUFFICIENT"
            result["supporting_evidence"] = []
            result["uncertainty_reason"] = "OBJECT_AMBIGUOUS"
            result["ai_verdict"] = "AI_UNCERTAIN"
            result["ai_confidence"] = 0.55
            result["ai_reason"] = f"Object '{obj}' was not found in the evidence window."
            return result

        # Check explicit contradictory text
        combined_text = " ".join([str(primary_text), str(prev_text), str(next_text)]).lower()
        if f"no {rel_type.lower()}" in combined_text or f"not {rel_type.lower()}" in combined_text or f"does not {rel_type.lower()}" in combined_text:
            result["evidence_support"] = "CONTRADICTED"
            result["supporting_evidence"] = []
            result["uncertainty_reason"] = "CONFLICTING_EVIDENCE"
            result["ai_verdict"] = "AI_INCORRECT"
            result["ai_confidence"] = 0.88
            result["ai_reason"] = f"Evidence explicitly contradicts relationship '{rel_type}' between '{subject}' and '{obj}'."
            return result

        # Check Predicate Support & Citations
        predicate_cues = {
            "has_component": ["has", "contains", "includes", "with", "equipped", "component"],
            "uses_interface": ["uses", "via", "through", "over", "communicates", "interface", "bus"],
            "connected_to": ["connected", "connects", "link", "attached", "wired", "connection"],
            "requires": ["requires", "needs", "depends", "necessary", "must", "requirement"],
            "defines": ["defines", "specifies", "describes", "establishes", "definition"],
            "has_state": ["state", "status", "mode", "condition"],
            "related_to": [],
            "has_property": ["property", "attribute", "characteristic", "value"],
            "has_parameter": ["parameter", "setting", "value", "range"],
            "belongs_to": ["belongs", "part of", "member", "within", "in"],
            "controls": ["controls", "manages", "drives", "regulates"],
            "monitors": ["monitors", "measures", "reads", "senses", "detects"],
        }
        cues = predicate_cues.get(rel_type.lower(), [])

        # Check table structural context
        has_table_ctx = False
        tbl_str = str(tbl_headers).lower() if tbl_headers else ""
        if tbl_headers:
            if any(k in tbl_str for k in ["req", "feature", "component", "type", "description", "interface", "module", "system", "bom", "title", "name", "id"]):
                has_table_ctx = True

        # Check section heading context
        has_sec_ctx = False
        sec_lower = sec_path.lower()
        if sec_path and any(k in sec_lower for k in ["req", "spec", "feature", "component", "interface", "system", "architecture", "bom"]):
            has_sec_ctx = True

        # 1. Direct Primary Support
        prim_lower = str(primary_text).lower()
        prim_cue = any(c in prim_lower for c in cues) if cues else (rel_type.upper() == "RELATED_TO")

        if subj_in_prim and obj_in_prim and prim_cue:
            result["evidence_support"] = "DIRECT"
            result["supporting_evidence"] = ["primary_source_text"]
            result["uncertainty_reason"] = None
            result["ai_verdict"] = "AI_CORRECT"
            conf = 0.90
            if parse_quality == "degraded":
                conf = 0.75
            result["ai_confidence"] = round(conf, 2)
            result["ai_reason"] = f"Primary source evidence explicitly establishes '{subject} --{rel_type}--> {obj}'."
            return result

        # 2. Contextual Support (Table headers / Section heading / Previous / Next chunk)
        citations = []
        if subj_in_prim and obj_in_prim:
            citations.append("primary_source_text")
        if _name_in_span(subject, prev_text) or _name_in_span(obj, prev_text):
            if any(c in str(prev_text).lower() for c in cues) or has_sec_ctx:
                citations.append("previous_chunk_text")
        if _name_in_span(subject, next_text) or _name_in_span(obj, next_text):
            if any(c in str(next_text).lower() for c in cues) or has_sec_ctx:
                citations.append("next_chunk_text")
        if has_sec_ctx:
            citations.append("section_heading")
        if has_table_ctx:
            citations.append("table_headers")

        if (has_table_ctx or has_sec_ctx or len(citations) >= 2) and (rel_type.upper() in {"DEFINES", "REQUIRES", "USES_INTERFACE", "HAS_COMPONENT", "RELATED_TO", "BELONGS_TO"}):
            result["evidence_support"] = "CONTEXTUAL"
            result["supporting_evidence"] = citations or ["table_headers", "primary_source_text"]
            result["uncertainty_reason"] = None
            result["ai_verdict"] = "AI_CORRECT"
            conf = 0.88
            if parse_quality == "degraded":
                conf = 0.75
            result["ai_confidence"] = round(conf, 2)
            result["ai_reason"] = f"Local structural context ({', '.join(result['supporting_evidence'])}) establishes '{subject} --{rel_type}--> {obj}'."
            return result

        # 3. Degraded parse handling
        if parse_quality == "degraded":
            result["evidence_support"] = "INSUFFICIENT"
            result["supporting_evidence"] = []
            result["uncertainty_reason"] = "DEGRADED_PARSE"
            result["ai_verdict"] = "AI_UNCERTAIN"
            result["ai_confidence"] = 0.50
            result["ai_reason"] = f"Parse quality is degraded and evidence does not establish relationship predicate '{rel_type}'."
            return result

        # 4. Insufficient / Co-occurrence only
        result["evidence_support"] = "INSUFFICIENT"
        result["supporting_evidence"] = []
        result["uncertainty_reason"] = "PREDICATE_NOT_ESTABLISHED"
        result["ai_verdict"] = "AI_UNCERTAIN"
        result["ai_confidence"] = 0.65
        result["ai_reason"] = f"Both '{subject}' and '{obj}' appear in the evidence, but no predicate signal or structural table context for '{rel_type}' was found."
        return result

    def judge_sample(self, sample: dict) -> dict:
        result = dict(sample)

        entity_key = "entity_candidates"
        if entity_key in result:
            result[entity_key] = [
                self.judge_entity(c) for c in result[entity_key]
            ]

        rel_key = "relationship_candidates"
        if rel_key in result:
            result[rel_key] = [
                self.judge_relationship(c) for c in result[rel_key]
            ]

        return result


# --------------------------------------------------------------------------- #
# Review Queue Builder
# --------------------------------------------------------------------------- #


class ReviewQueue:
    """Builds a human review queue from AI-judged candidates."""

    def __init__(self, seed: int | None = None):
        self._rng = random.Random(seed)

    def build(self, judged_sample: dict) -> dict:
        ent_queue = self._build_queue(
            judged_sample.get("entity_candidates", [])
        )
        rel_queue = self._build_queue(
            judged_sample.get("relationship_candidates", [])
        )

        return {
            "entity_review_queue": ent_queue["items"],
            "entity_review_diagnostics": ent_queue["diagnostics"],
            "relationship_review_queue": rel_queue["items"],
            "relationship_review_diagnostics": rel_queue["diagnostics"],
            "instructions": (
                "Items in this queue require human review. "
                "Set human_verdict to CORRECT, INCORRECT, or UNCERTAIN. "
                "Add human_notes explaining your reasoning."
            ),
        }

    def _build_queue(self, candidates: list[dict]) -> dict:
        review_items: list[dict] = []
        seen_ids: set[int] = set()

        uncertain = []
        low_conf = []
        high_conf_correct = []
        high_conf_incorrect = []

        for i, c in enumerate(candidates):
            verdict = c.get("ai_verdict", "")
            conf = c.get("ai_confidence", 0.0)

            if verdict == "AI_UNCERTAIN":
                uncertain.append(i)
            elif conf < 0.90:
                low_conf.append(i)
            elif verdict == "AI_CORRECT":
                high_conf_correct.append(i)
            elif verdict == "AI_INCORRECT":
                high_conf_incorrect.append(i)

        for i in uncertain:
            if i not in seen_ids:
                item = dict(candidates[i])
                item["review_reason"] = "AI_UNCERTAIN"
                review_items.append(item)
                seen_ids.add(i)

        for i in low_conf:
            if i not in seen_ids:
                item = dict(candidates[i])
                item["review_reason"] = "LOW_CONFIDENCE"
                review_items.append(item)
                seen_ids.add(i)

        audit_correct_count = max(1, math.ceil(len(high_conf_correct) * 0.10))
        audit_correct = self._rng.sample(
            high_conf_correct,
            min(audit_correct_count, len(high_conf_correct))
        ) if high_conf_correct else []
        for i in audit_correct:
            if i not in seen_ids:
                item = dict(candidates[i])
                item["review_reason"] = "AUDIT_SAMPLE"
                review_items.append(item)
                seen_ids.add(i)

        audit_incorrect_count = max(1, math.ceil(len(high_conf_incorrect) * 0.10))
        audit_incorrect = self._rng.sample(
            high_conf_incorrect,
            min(audit_incorrect_count, len(high_conf_incorrect))
        ) if high_conf_incorrect else []
        for i in audit_incorrect:
            if i not in seen_ids:
                item = dict(candidates[i])
                item["review_reason"] = "AUDIT_SAMPLE"
                review_items.append(item)
                seen_ids.add(i)

        return {
            "items": review_items,
            "diagnostics": {
                "total_candidates": len(candidates),
                "uncertain": len(uncertain),
                "low_confidence": len(low_conf),
                "audit_correct_sampled": len(audit_correct),
                "audit_incorrect_sampled": len(audit_incorrect),
                "total_requiring_review": len(review_items),
            },
        }


# --------------------------------------------------------------------------- #
# Judge Audit (AI vs Human agreement)
# --------------------------------------------------------------------------- #


class JudgeAudit:
    """Compares AI verdicts against human verdicts to assess judge reliability."""

    @staticmethod
    def compare(judged_sample: dict) -> dict:
        all_candidates = (
            judged_sample.get("entity_candidates", [])
            + judged_sample.get("relationship_candidates", [])
        )

        reviewed = [
            c for c in all_candidates
            if c.get("human_verdict") in ("CORRECT", "INCORRECT", "UNCERTAIN")
        ]

        if not reviewed:
            return {
                "total_reviewed": 0,
                "agreement_rate": None,
                "ai_false_positive_rate": None,
                "ai_false_negative_rate": None,
                "ai_estimated_precision": None,
                "human_validated_precision": None,
                "details": "No human-reviewed items available.",
            }

        agreements = 0
        ai_false_positives = 0
        ai_false_negatives = 0
        ai_correct_count = 0
        ai_incorrect_count = 0
        human_correct_count = 0

        for c in reviewed:
            ai = c.get("ai_verdict", "")
            human = c.get("human_verdict", "")

            ai_norm = ai.replace("AI_", "") if ai.startswith("AI_") else ai

            if ai_norm == human:
                agreements += 1

            if ai_norm == "CORRECT":
                ai_correct_count += 1
                if human == "INCORRECT":
                    ai_false_positives += 1
            elif ai_norm == "INCORRECT":
                ai_incorrect_count += 1
                if human == "CORRECT":
                    ai_false_negatives += 1

            if human == "CORRECT":
                human_correct_count += 1

        total = len(reviewed)
        agreement_rate = round(agreements / total, 4) if total > 0 else None

        ai_fp_rate = round(ai_false_positives / ai_correct_count, 4) if ai_correct_count > 0 else None
        ai_fn_rate = round(ai_false_negatives / ai_incorrect_count, 4) if ai_incorrect_count > 0 else None
        human_validated_precision = round(human_correct_count / total, 4) if total > 0 else None

        all_ai = (
            judged_sample.get("entity_candidates", [])
            + judged_sample.get("relationship_candidates", [])
        )
        total_ai_judged = len(all_ai)
        total_ai_correct = sum(
            1 for c in all_ai if c.get("ai_verdict") == "AI_CORRECT"
        )
        ai_estimated_precision = round(
            total_ai_correct / total_ai_judged, 4
        ) if total_ai_judged > 0 else None

        return {
            "total_reviewed": total,
            "agreements": agreements,
            "agreement_rate": agreement_rate,
            "ai_false_positives": ai_false_positives,
            "ai_false_positive_rate": ai_fp_rate,
            "ai_false_negatives": ai_false_negatives,
            "ai_false_negative_rate": ai_fn_rate,
            "ai_estimated_precision": ai_estimated_precision,
            "human_validated_precision": human_validated_precision,
        }


# --------------------------------------------------------------------------- #
# Summary helpers
# --------------------------------------------------------------------------- #


def summarize_judgements(judged_sample: dict) -> dict:
    """Produce a summary of AI judgement results."""
    ent_candidates = judged_sample.get("entity_candidates", [])
    rel_candidates = judged_sample.get("relationship_candidates", [])
    all_candidates = ent_candidates + rel_candidates

    def _counts(items: list[dict]) -> dict:
        correct = sum(1 for c in items if c.get("ai_verdict") == "AI_CORRECT")
        incorrect = sum(1 for c in items if c.get("ai_verdict") == "AI_INCORRECT")
        uncertain = sum(1 for c in items if c.get("ai_verdict") == "AI_UNCERTAIN")
        high_conf = sum(1 for c in items if c.get("ai_confidence", 0) >= 0.90)

        direct = sum(1 for c in items if c.get("evidence_support") == "DIRECT")
        contextual = sum(1 for c in items if c.get("evidence_support") == "CONTEXTUAL")
        insufficient = sum(1 for c in items if c.get("evidence_support") == "INSUFFICIENT")
        contradicted = sum(1 for c in items if c.get("evidence_support") == "CONTRADICTED")

        reasons: dict[str, int] = {}
        for c in items:
            if c.get("ai_verdict") == "AI_UNCERTAIN":
                r = c.get("uncertainty_reason") or "OTHER"
                reasons[r] = reasons.get(r, 0) + 1

        return {
            "total": len(items),
            "AI_CORRECT": correct,
            "AI_INCORRECT": incorrect,
            "AI_UNCERTAIN": uncertain,
            "high_confidence": high_conf,
            "evidence_support": {
                "DIRECT": direct,
                "CONTEXTUAL": contextual,
                "INSUFFICIENT": insufficient,
                "CONTRADICTED": contradicted,
            },
            "uncertainty_reasons": reasons,
        }

    return {
        "total": _counts(all_candidates),
        "entities": _counts(ent_candidates),
        "relationships": _counts(rel_candidates),
    }
