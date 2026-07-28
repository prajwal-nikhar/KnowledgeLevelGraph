"""Golden Dataset Evaluation Framework.

Compares manually verified ground-truth engineering facts against the
automatically generated Knowledge Graph. Never modifies the graph.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel, Field

from ..graph.store import GraphStore
from ..models import GraphEntity, GraphRelationship


from ..resolve.normalize import normalize_name


def norm_name(s: str) -> str:
    """Normalize surface string for deterministic comparison (incl. unicode superscript/subscript)."""
    return normalize_name(s or "")


def extract_part_numbers(s: str) -> set[str]:
    """Extract part numbers / code identifiers for strict matching."""
    return set(re.findall(r"\b[A-Z0-9]{3,}(?:[-_][A-Z0-9]+)*\b", s.upper()))


def entity_matches_golden(e: GraphEntity, g_entity: dict) -> bool:
    """Return True if graph entity e matches golden entity dictionary g_entity."""
    g_canon = norm_name(g_entity.get("canonical_name", ""))
    g_aliases = {norm_name(a) for a in g_entity.get("aliases", [])}
    g_all = {g_canon} | g_aliases

    e_canon = norm_name(e.canonical_name)
    e_aliases = {norm_name(a) for a in e.aliases}
    e_all = {e_canon} | e_aliases

    # Deterministic engineering identifier mismatch check
    g_pns = extract_part_numbers(g_entity.get("canonical_name", ""))
    e_pns = extract_part_numbers(e.canonical_name)
    if g_pns and e_pns and not (g_pns & e_pns):
        return False

    return bool(e_all & g_all)


class GoldenDataset(BaseModel):
    entities: list[dict[str, Any]] = Field(default_factory=list)
    relationships: list[dict[str, Any]] = Field(default_factory=list)
    negative_relationships: list[dict[str, Any]] = Field(default_factory=list)
    resolution_cases: list[dict[str, Any]] = Field(default_factory=list)
    reviewed_entities: list[dict[str, Any]] = Field(default_factory=list)
    reviewed_relationships: list[dict[str, Any]] = Field(default_factory=list)
    config: dict[str, Any] = Field(default_factory=dict)

    @classmethod
    def load(cls, dir_path: str | Path) -> GoldenDataset:
        p = Path(dir_path)
        if not p.is_dir():
            raise FileNotFoundError(f"Golden dataset directory not found: {p}")

        def read_json(name: str) -> list | dict:
            f = p / name
            if f.exists():
                with open(f, encoding="utf-8") as file:
                    return json.load(file)
            return [] if not name.endswith("config.json") else {}

        return cls(
            entities=read_json("entities.json"),
            relationships=read_json("relationships.json"),
            negative_relationships=read_json("negative_relationships.json"),
            resolution_cases=read_json("resolution_cases.json"),
            reviewed_entities=read_json("reviewed_entities.json"),
            reviewed_relationships=read_json("reviewed_relationships.json"),
            config=read_json("evaluation_config.json")
        )


class GoldenEvaluator:
    """Evaluates a GraphStore against a GoldenDataset without altering graph state."""

    def __init__(self, golden: GoldenDataset, registry: Optional[Any] = None):
        from ..ontology.registry import OntologyRegistry
        self.golden = golden
        self.registry = registry or OntologyRegistry()

    def evaluate(self, store: GraphStore) -> dict[str, Any]:
        graph_entities = list(store.iter_entities())
        graph_rels = list(store.iter_relationships())
        scope = self.golden.config.get("scope", "open_world")

        # Helper entity resolver by name
        def find_entity_by_name(name: str) -> Optional[GraphEntity]:
            norm = norm_name(name)
            for e in graph_entities:
                if norm_name(e.canonical_name) == norm or any(norm_name(a) == norm for a in e.aliases):
                    return e
            return None

        # ------------------------------------------------------------------- #
        # 1. Entity Evaluation
        # ------------------------------------------------------------------- #
        matched_golden_entities = set()
        matched_graph_entities = set()
        correct_entity_types = 0
        wrong_entity_types = []
        fn_entities = []

        for g_idx, g_ent in enumerate(self.golden.entities):
            found = False
            for e in graph_entities:
                if entity_matches_golden(e, g_ent):
                    matched_golden_entities.add(g_idx)
                    matched_graph_entities.add(e.id)
                    found = True
                    # Check type accuracy
                    g_type = g_ent.get("entity_type")
                    if not g_type or e.entity_type.lower() == g_type.lower() or self.registry.is_subtype(e.entity_type, g_type):
                        correct_entity_types += 1
                    else:
                        wrong_entity_types.append({
                            "golden": g_ent.get("canonical_name") or g_ent.get("name"),
                            "expected_type": g_type,
                            "actual_type": e.entity_type,
                            "entity_id": e.id,
                        })
                    break
            if not found:
                fn_entities.append(g_ent)

        tp_ent = len(matched_golden_entities)
        total_golden_ent = len(self.golden.entities)
        total_graph_ent = len(graph_entities)

        # --- Entity precision (open-world vs closed-world) ---
        # Build the reviewed entity set from explicit reviewed_entities file
        reviewed_entity_ids: set[str] = set(matched_graph_entities)  # golden positives are always reviewed
        fp_entities = []
        ent_prec: Optional[float] = None

        if scope == "closed_world":
            # Closed-world: every graph entity not in golden is a false positive
            for e in graph_entities:
                if e.id not in matched_graph_entities:
                    fp_entities.append({
                        "id": e.id,
                        "canonical_name": e.canonical_name,
                        "entity_type": e.entity_type,
                        "label": "FALSE_POSITIVE",
                    })
            reviewed_count = total_graph_ent
            ent_prec = (tp_ent / reviewed_count) if reviewed_count > 0 else 1.0
        elif self.golden.reviewed_entities:
            # Open-world with explicit reviewed sample
            for rev in self.golden.reviewed_entities:
                rev_ent = find_entity_by_name(rev.get("canonical_name", ""))
                if rev_ent:
                    reviewed_entity_ids.add(rev_ent.id)
                    verdict = rev.get("verdict", "CORRECT").upper()
                    if verdict == "INCORRECT" and rev_ent.id not in matched_graph_entities:
                        fp_entities.append({
                            "id": rev_ent.id,
                            "canonical_name": rev_ent.canonical_name,
                            "entity_type": rev_ent.entity_type,
                            "label": "FALSE_POSITIVE",
                        })
            reviewed_count = len(reviewed_entity_ids)
            ent_prec = (tp_ent / reviewed_count) if reviewed_count > 0 else 1.0
        # else: open-world without reviewed sample -> precision is None

        # Count unreviewed entities (NOT_EVALUATED)
        unreviewed_entities = []
        for e in graph_entities:
            if e.id not in reviewed_entity_ids:
                unreviewed_entities.append({
                    "id": e.id,
                    "canonical_name": e.canonical_name,
                    "entity_type": e.entity_type,
                    "label": "NOT_EVALUATED",
                })

        ent_rec = (tp_ent / total_golden_ent) if total_golden_ent > 0 else 1.0
        ent_f1: Optional[float] = None
        if ent_prec is not None:
            ent_f1 = (2 * ent_prec * ent_rec / (ent_prec + ent_rec)) if (ent_prec + ent_rec) > 0 else 0.0
        ent_type_acc = (correct_entity_types / tp_ent) if tp_ent > 0 else 1.0

        # ------------------------------------------------------------------- #
        # 2. Relationship Evaluation
        # ------------------------------------------------------------------- #
        matched_golden_rels = set()
        matched_graph_rels = set()
        correct_rel_types = 0
        wrong_rel_types = []
        fn_rels = []
        provenance_matches = 0
        provenance_mismatches = []

        for g_idx, g_rel in enumerate(self.golden.relationships):
            subj_name = g_rel.get("subject", "")
            obj_name = g_rel.get("object", "")
            expected_rel = g_rel.get("relationship", "")

            subj_ent = find_entity_by_name(subj_name)
            obj_ent = find_entity_by_name(obj_name)

            found_rel = None
            if subj_ent and obj_ent:
                for r in store.relationships_between(subj_ent.id, obj_ent.id):
                    found_rel = r
                    break

            if found_rel:
                matched_golden_rels.add(g_idx)
                matched_graph_rels.add(found_rel.id)
                if found_rel.rel_type.upper() == expected_rel.upper():
                    correct_rel_types += 1
                else:
                    wrong_rel_types.append({
                        "subject": subj_name,
                        "object": obj_name,
                        "expected_rel": expected_rel,
                        "actual_rel": found_rel.rel_type
                    })

                # Check provenance accuracy
                exp_doc = g_rel.get("source_document")
                exp_chunk = g_rel.get("source_chunk")
                prov_ok = False
                if found_rel.provenance:
                    for p in found_rel.provenance:
                        if exp_doc and p.source_document_id != exp_doc:
                            continue
                        if exp_chunk and p.chunk_id != exp_chunk:
                            continue
                        prov_ok = True
                        break
                if prov_ok or (not exp_doc and not exp_chunk):
                    provenance_matches += 1
                else:
                    provenance_mismatches.append({
                        "relationship_id": found_rel.id,
                        "subject": subj_name,
                        "object": obj_name,
                        "expected_document": exp_doc,
                        "expected_chunk": exp_chunk,
                        "actual_provenance": [p.model_dump() for p in found_rel.provenance]
                    })
            else:
                fn_rels.append(g_rel)

        tp_rel = len(matched_golden_rels)
        total_golden_rel = len(self.golden.relationships)
        total_graph_rel = len(graph_rels)

        # --- Relationship precision (open-world vs closed-world) ---
        reviewed_rel_ids: set[str] = set(matched_graph_rels)
        fp_rels = []
        rel_prec: Optional[float] = None

        if scope == "closed_world":
            for r in graph_rels:
                if r.id not in matched_graph_rels:
                    src_ent = store.get_entity(r.source_id)
                    tgt_ent = store.get_entity(r.target_id)
                    fp_rels.append({
                        "id": r.id,
                        "subject": src_ent.canonical_name if src_ent else r.source_id,
                        "relationship": r.rel_type,
                        "object": tgt_ent.canonical_name if tgt_ent else r.target_id,
                        "label": "FALSE_POSITIVE",
                    })
            reviewed_rel_count = total_graph_rel
            rel_prec = (tp_rel / reviewed_rel_count) if reviewed_rel_count > 0 else 1.0
        elif self.golden.reviewed_relationships:
            for rev in self.golden.reviewed_relationships:
                rev_subj = find_entity_by_name(rev.get("subject", ""))
                rev_obj = find_entity_by_name(rev.get("object", ""))
                if rev_subj and rev_obj:
                    for r in store.relationships_between(rev_subj.id, rev_obj.id):
                        reviewed_rel_ids.add(r.id)
                        verdict = rev.get("verdict", "CORRECT").upper()
                        if verdict == "INCORRECT" and r.id not in matched_graph_rels:
                            src_ent = store.get_entity(r.source_id)
                            tgt_ent = store.get_entity(r.target_id)
                            fp_rels.append({
                                "id": r.id,
                                "subject": src_ent.canonical_name if src_ent else r.source_id,
                                "relationship": r.rel_type,
                                "object": tgt_ent.canonical_name if tgt_ent else r.target_id,
                                "label": "FALSE_POSITIVE",
                            })
                        break
            reviewed_rel_count = len(reviewed_rel_ids)
            rel_prec = (tp_rel / reviewed_rel_count) if reviewed_rel_count > 0 else 1.0
        # else: open-world without reviewed sample -> precision is None

        # Count unreviewed relationships (NOT_EVALUATED)
        unreviewed_rels = []
        for r in graph_rels:
            if r.id not in reviewed_rel_ids:
                src_ent = store.get_entity(r.source_id)
                tgt_ent = store.get_entity(r.target_id)
                unreviewed_rels.append({
                    "id": r.id,
                    "subject": src_ent.canonical_name if src_ent else r.source_id,
                    "relationship": r.rel_type,
                    "object": tgt_ent.canonical_name if tgt_ent else r.target_id,
                    "label": "NOT_EVALUATED",
                })

        rel_rec = (tp_rel / total_golden_rel) if total_golden_rel > 0 else 1.0
        rel_f1: Optional[float] = None
        if rel_prec is not None:
            rel_f1 = (2 * rel_prec * rel_rec / (rel_prec + rel_rec)) if (rel_prec + rel_rec) > 0 else 0.0
        rel_type_acc = (correct_rel_types / tp_rel) if tp_rel > 0 else 1.0
        prov_acc = (provenance_matches / tp_rel) if tp_rel > 0 else 1.0

        # ------------------------------------------------------------------- #
        # 3. Negative Case Evaluation (Hallucination Detection)
        # ------------------------------------------------------------------- #
        neg_violations = []
        for n_rel in self.golden.negative_relationships:
            s_name = n_rel.get("subject", "")
            o_name = n_rel.get("object", "")
            rel_label = n_rel.get("relationship", "")

            s_ent = find_entity_by_name(s_name)
            o_ent = find_entity_by_name(o_name)

            if s_ent and o_ent:
                rels = store.relationships_between(s_ent.id, o_ent.id, rel_type=rel_label)
                if rels:
                    neg_violations.append({
                        "subject": s_name,
                        "relationship": rel_label,
                        "object": o_name,
                        "violating_relationship_id": rels[0].id,
                        "source_text": rels[0].provenance[-1].source_text if rels[0].provenance else ""
                    })

        total_neg = len(self.golden.negative_relationships)
        unsupported_rate = (len(neg_violations) / total_neg) if total_neg > 0 else 0.0

        # ------------------------------------------------------------------- #
        # 4. Entity Resolution Cases
        # ------------------------------------------------------------------- #
        res_correct = 0
        incorrect_merges = []
        missed_merges = []

        for case in self.golden.resolution_cases:
            a_name = case.get("entity_a", "")
            b_name = case.get("entity_b", "")
            exp_decision = case.get("expected_decision", "SHOULD_RESOLVE_SAME")

            a_ent = find_entity_by_name(a_name)
            b_ent = find_entity_by_name(b_name)

            if exp_decision == "SHOULD_RESOLVE_SAME":
                if a_ent and b_ent and a_ent.id == b_ent.id:
                    res_correct += 1
                else:
                    missed_merges.append({
                        "entity_a": a_name,
                        "entity_b": b_name,
                        "actual_a_id": a_ent.id if a_ent else None,
                        "actual_b_id": b_ent.id if b_ent else None
                    })
            elif exp_decision == "SHOULD_REMAIN_DIFFERENT":
                if a_ent and b_ent and a_ent.id != b_ent.id:
                    res_correct += 1
                elif not a_ent or not b_ent:
                    res_correct += 1
                else:
                    incorrect_merges.append({
                        "entity_a": a_name,
                        "entity_b": b_name,
                        "merged_entity_id": a_ent.id if a_ent else None
                    })

        total_res_cases = len(self.golden.resolution_cases)
        res_accuracy = (res_correct / total_res_cases) if total_res_cases > 0 else 1.0

        # Provenance Coverage
        rels_with_prov = sum(1 for r in graph_rels if r.provenance and any(p.source_text for p in r.provenance))
        prov_coverage = (rels_with_prov / total_graph_rel) if total_graph_rel > 0 else 1.0

        return {
            "entity_evaluation": {
                "precision": round(ent_prec, 4) if ent_prec is not None else None,
                "recall": round(ent_rec, 4),
                "f1": round(ent_f1, 4) if ent_f1 is not None else None,
                "type_accuracy": round(ent_type_acc, 4),
                "total_expected": total_golden_ent,
                "total_matched": tp_ent,
                "total_in_graph": total_graph_ent,
                "total_reviewed": len(reviewed_entity_ids),
                "total_unreviewed": len(unreviewed_entities),
                "scope": scope,
            },
            "relationship_evaluation": {
                "precision": round(rel_prec, 4) if rel_prec is not None else None,
                "recall": round(rel_rec, 4),
                "f1": round(rel_f1, 4) if rel_f1 is not None else None,
                "type_accuracy": round(rel_type_acc, 4),
                "total_expected": total_golden_rel,
                "total_matched": tp_rel,
                "total_in_graph": total_graph_rel,
                "total_reviewed": len(reviewed_rel_ids),
                "total_unreviewed": len(unreviewed_rels),
                "scope": scope,
            },
            "entity_resolution": {
                "accuracy": round(res_accuracy, 4),
                "total_cases": total_res_cases,
                "correct_cases": res_correct
            },
            "provenance": {
                "coverage": round(prov_coverage, 4),
                "accuracy": round(prov_acc, 4)
            },
            "negative_cases": {
                "tested": total_neg,
                "violations": len(neg_violations),
                "unsupported_relationship_rate": round(unsupported_rate, 4)
            },
            "error_analysis": {
                "false_positive_entities": fp_entities[:20],
                "false_negative_entities": fn_entities[:20],
                "wrong_entity_types": wrong_entity_types[:20],
                "false_positive_relationships": fp_rels[:20],
                "false_negative_relationships": fn_rels[:20],
                "wrong_relationship_types": wrong_rel_types[:20],
                "incorrect_merges": incorrect_merges[:20],
                "missed_merges": missed_merges[:20],
                "negative_case_violations": neg_violations[:20],
                "provenance_mismatches": provenance_mismatches[:20],
                "unreviewed_entity_count": len(unreviewed_entities),
                "unreviewed_relationship_count": len(unreviewed_rels),
            }
        }


class GoldenSampler:
    """Exports enriched, unlabelled candidate samples for human annotation.

    Every sampled item includes full provenance evidence so that a human
    reviewer can make an informed CORRECT / INCORRECT / UNCERTAIN verdict
    without needing to look up the source document separately.
    """

    # ---- annotation instructions embedded in every export ----
    ENTITY_INSTRUCTIONS = (
        "ENTITY REVIEW INSTRUCTIONS:\n"
        "Mark CORRECT only if:\n"
        "  1. the entity is genuinely represented by the source evidence, AND\n"
        "  2. the assigned entity_type is appropriate.\n"
        "Mark INCORRECT if:\n"
        "  - candidate is parser noise,\n"
        "  - entity does not exist in evidence,\n"
        "  - entity type is clearly incorrect,\n"
        "  - candidate is merely a sentence fragment.\n"
        "Mark UNCERTAIN if evidence is insufficient to decide."
    )

    RELATIONSHIP_INSTRUCTIONS = (
        "RELATIONSHIP REVIEW INSTRUCTIONS:\n"
        "Mark CORRECT only if the source evidence supports the complete triple:\n"
        "  SUBJECT --RELATIONSHIP--> OBJECT\n"
        "The presence of both entities in the same text is NOT sufficient.\n"
        "Mark INCORRECT if:\n"
        "  - relationship is unsupported,\n"
        "  - predicate is semantically wrong,\n"
        "  - subject/object is malformed,\n"
        "  - relationship is based only on co-occurrence.\n"
        "Mark UNCERTAIN if the evidence does not allow a confident decision."
    )

    @staticmethod
    def _build_location(prov: Any) -> Optional[str]:
        """Build a human-readable location string from provenance metadata."""
        parts: list[str] = []
        if getattr(prov, "sheet_name", None):
            parts.append(f"sheet:{prov.sheet_name}")
        if getattr(prov, "page", None) is not None:
            parts.append(f"page:{prov.page}")
        if getattr(prov, "section_path", None):
            parts.append(f"section:{prov.section_path}")
        if getattr(prov, "row_number", None) is not None:
            parts.append(f"row:{prov.row_number}")
        return ", ".join(parts) if parts else None

    @staticmethod
    def sample_entities(store: GraphStore, count: int = 50) -> dict[str, Any]:
        """Stratified entity sample with full provenance evidence and local context window."""
        graph_entities = list(store.iter_entities())
        graph_docs = list(store.iter_documents())
        chunks = list(store.iter_chunks())

        doc_map = {d.id: d for d in graph_docs}
        chunk_by_id = {c.id: c for c in chunks}
        chunk_by_doc_idx = {(c.document_id, c.index): c for c in chunks}

        by_type: dict[str, list[GraphEntity]] = {}
        for e in graph_entities:
            by_type.setdefault(e.entity_type, []).append(e)

        eligible: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        per_type = max(2, count // (len(by_type) or 1))

        for etype, ents in by_type.items():
            for e in ents[:per_type]:
                if e.id in seen_ids:
                    continue
                seen_ids.add(e.id)

                prov = e.provenance[0] if e.provenance else None
                doc_id = prov.source_document_id if prov else ""
                doc = doc_map.get(doc_id)
                chunk_id = prov.chunk_id if prov else None
                cur_chunk = chunk_by_id.get(chunk_id) if chunk_id else None

                prev_chunk_text = None
                next_chunk_text = None
                table_headers = None
                sheet_name = getattr(prov, "sheet_name", None)
                row_number = getattr(prov, "row_number", None)

                if cur_chunk:
                    p_c = chunk_by_doc_idx.get((cur_chunk.document_id, cur_chunk.index - 1))
                    n_c = chunk_by_doc_idx.get((cur_chunk.document_id, cur_chunk.index + 1))
                    prev_chunk_text = p_c.text if p_c else None
                    next_chunk_text = n_c.text if n_c else None
                    table_headers = cur_chunk.metadata.get("header") or cur_chunk.metadata.get("columns")
                    if not sheet_name:
                        sheet_name = cur_chunk.metadata.get("sheet")
                    if row_number is None:
                        row_number = cur_chunk.metadata.get("row")

                primary_source = (prov.source_text if prov and prov.source_text else None) or (cur_chunk.text if cur_chunk else None)
                evidence_status = "AVAILABLE" if (primary_source or prev_chunk_text or next_chunk_text or table_headers) else "MISSING"

                sec_path = (prov.section_path if prov else None) or (cur_chunk.section_path if cur_chunk else None)

                eligible.append({
                    "canonical_name": e.canonical_name,
                    "entity_type": e.entity_type,
                    "aliases": e.aliases,
                    "source_document": doc.title if doc else doc_id,
                    "document_type": doc.doc_type if doc else None,
                    "document_version": (prov.document_version if prov else None)
                                        or (doc.version if doc else None),
                    "location": GoldenSampler._build_location(prov) if prov else None,
                    "section_path": sec_path,
                    "source_chunk": chunk_id,
                    "source_text": primary_source,
                    "primary_source_text": primary_source,
                    "previous_chunk_text": prev_chunk_text,
                    "next_chunk_text": next_chunk_text,
                    "table_headers": table_headers,
                    "sheet_name": sheet_name,
                    "row_number": row_number,
                    "parse_quality": doc.parse_status if doc else "ok",
                    "evidence_status": evidence_status,
                    "confidence": e.confidence,
                    "verdict": "",
                    "review_notes": "",
                })

        exported = eligible[:count]
        total_eligible = len(eligible)
        reason = None
        if len(exported) < count:
            reason = (
                f"Only {total_eligible} entities satisfied the current "
                f"eligibility/stratification criteria."
            )

        return {
            "candidates": exported,
            "diagnostics": {
                "requested": count,
                "eligible": total_eligible,
                "exported": len(exported),
                "reason_if_less_than_requested": reason,
            },
        }

    @staticmethod
    def sample_relationships(store: GraphStore, count: int = 100) -> dict[str, Any]:
        """Stratified relationship sample with full provenance evidence and local context window."""
        graph_rels = list(store.iter_relationships())
        graph_docs = list(store.iter_documents())
        chunks = list(store.iter_chunks())

        doc_map = {d.id: d for d in graph_docs}
        chunk_by_id = {c.id: c for c in chunks}
        chunk_by_doc_idx = {(c.document_id, c.index): c for c in chunks}

        by_rel: dict[str, list[GraphRelationship]] = {}
        for r in graph_rels:
            by_rel.setdefault(r.rel_type, []).append(r)

        eligible: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        per_type = max(2, count // (len(by_rel) or 1))

        for rtype, rels in by_rel.items():
            for r in rels[:per_type]:
                if r.id in seen_ids:
                    continue
                seen_ids.add(r.id)

                src_ent = store.get_entity(r.source_id)
                tgt_ent = store.get_entity(r.target_id)
                prov = r.provenance[0] if r.provenance else None
                doc_id = prov.source_document_id if prov else ""
                doc = doc_map.get(doc_id)
                chunk_id = prov.chunk_id if prov else None
                cur_chunk = chunk_by_id.get(chunk_id) if chunk_id else None

                prev_chunk_text = None
                next_chunk_text = None
                table_headers = None
                sheet_name = getattr(prov, "sheet_name", None)
                row_number = getattr(prov, "row_number", None)

                if cur_chunk:
                    p_c = chunk_by_doc_idx.get((cur_chunk.document_id, cur_chunk.index - 1))
                    n_c = chunk_by_doc_idx.get((cur_chunk.document_id, cur_chunk.index + 1))
                    prev_chunk_text = p_c.text if p_c else None
                    next_chunk_text = n_c.text if n_c else None
                    table_headers = cur_chunk.metadata.get("header") or cur_chunk.metadata.get("columns")
                    if not sheet_name:
                        sheet_name = cur_chunk.metadata.get("sheet")
                    if row_number is None:
                        row_number = cur_chunk.metadata.get("row")

                primary_source = (prov.source_text if prov and prov.source_text else None) or (cur_chunk.text if cur_chunk else None)
                evidence_status = "AVAILABLE" if (primary_source or prev_chunk_text or next_chunk_text or table_headers) else "MISSING"

                sec_path = (prov.section_path if prov else None) or (cur_chunk.section_path if cur_chunk else None)

                eligible.append({
                    "subject": src_ent.canonical_name if src_ent else r.source_id,
                    "subject_type": src_ent.entity_type if src_ent else None,
                    "relationship": r.rel_type,
                    "object": tgt_ent.canonical_name if tgt_ent else r.target_id,
                    "object_type": tgt_ent.entity_type if tgt_ent else None,
                    "source_document": doc.title if doc else doc_id,
                    "document_type": doc.doc_type if doc else None,
                    "document_version": (prov.document_version if prov else None)
                                        or (doc.version if doc else None),
                    "location": GoldenSampler._build_location(prov) if prov else None,
                    "section_path": sec_path,
                    "source_chunk": chunk_id,
                    "source_text": primary_source,
                    "primary_source_text": primary_source,
                    "previous_chunk_text": prev_chunk_text,
                    "next_chunk_text": next_chunk_text,
                    "table_headers": table_headers,
                    "sheet_name": sheet_name,
                    "row_number": row_number,
                    "parse_quality": doc.parse_status if doc else "ok",
                    "evidence_status": evidence_status,
                    "confidence": r.confidence,
                    "verdict": "",
                    "review_notes": "",
                })

        exported = eligible[:count]
        total_eligible = len(eligible)
        reason = None
        if len(exported) < count:
            reason = (
                f"Only {total_eligible} relationships satisfied the current "
                f"eligibility/stratification criteria."
            )

        return {
            "candidates": exported,
            "diagnostics": {
                "requested": count,
                "eligible": total_eligible,
                "exported": len(exported),
                "reason_if_less_than_requested": reason,
            },
        }

    @classmethod
    def sample(cls, store: GraphStore, count: int = 50) -> dict[str, Any]:
        """Legacy API: returns combined entity + relationship sample."""
        ent_result = cls.sample_entities(store, count=count)
        rel_result = cls.sample_relationships(store, count=count)
        return {
            "unverified_candidate_entities": ent_result["candidates"],
            "unverified_candidate_relationships": rel_result["candidates"],
            "instructions": (
                "This is an UNLABELLED candidate sample. Human annotators "
                "must inspect source documents to verify ground truth before "
                "moving items into golden datasets."
            ),
        }

    @classmethod
    def evaluation_sample(
        cls,
        store: GraphStore,
        entity_count: int = 50,
        relationship_count: int = 100,
    ) -> dict[str, Any]:
        """Full evaluation sample with diagnostics and annotation instructions."""
        ent_result = cls.sample_entities(store, count=entity_count)
        rel_result = cls.sample_relationships(store, count=relationship_count)
        return {
            "entity_candidates": ent_result["candidates"],
            "entity_diagnostics": ent_result["diagnostics"],
            "relationship_candidates": rel_result["candidates"],
            "relationship_diagnostics": rel_result["diagnostics"],
            "annotation_instructions": {
                "entity_review": cls.ENTITY_INSTRUCTIONS,
                "relationship_review": cls.RELATIONSHIP_INSTRUCTIONS,
                "allowed_verdicts": ["CORRECT", "INCORRECT", "UNCERTAIN"],
                "workflow": (
                    "1. Review each candidate against its source_text evidence.\n"
                    "2. Set verdict to CORRECT, INCORRECT, or UNCERTAIN.\n"
                    "3. Add review_notes explaining your reasoning.\n"
                    "4. Move verified entities to reviewed_entities.json.\n"
                    "5. Move verified relationships to reviewed_relationships.json.\n"
                    "6. Re-run 'python -m kg.cli evaluate' to update precision."
                ),
            },
        }

