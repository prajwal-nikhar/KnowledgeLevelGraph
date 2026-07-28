"""Validation gate.

Everything reaching the graph has passed through here. Failures are never
silently dropped: they are counted and quarantined in the ingestion report.
Graph-level audit available via validate_graph().
"""
from __future__ import annotations

from .config import PipelineConfig
from .graph.store import GraphStore
from .models import CandidateEntity, CandidateRelationship, ValidationIssue, ValidationReport
from .ontology.registry import OntologyRegistry


class Validator:
    def __init__(self, registry: OntologyRegistry, config: PipelineConfig):
        self.registry = registry
        self.config = config

    # ------------------------------------------------------------------ #
    def gate_candidates(
        self,
        entities: list[CandidateEntity],
        relationships: list[CandidateRelationship],
    ) -> tuple[list[CandidateEntity], list[CandidateRelationship], list[dict]]:
        ok_e, ok_r, quarantined = [], [], []
        for c in entities:
            issue = self._check_candidate(c)
            if issue is None:
                ok_e.append(c)
            else:
                quarantined.append({"kind": "entity", "name": c.name,
                                    "reason": issue})
        for r in relationships:
            issue = self._check_relationship(r)
            if issue is None:
                ok_r.append(r)
            else:
                quarantined.append({
                    "kind": "relationship",
                    "name": f"{r.source_name} -[{r.rel_type}]-> {r.target_name}",
                    "reason": issue})
        return ok_e, ok_r, quarantined

    def _check_candidate(self, c: CandidateEntity) -> str | None:
        if not c.name or len(c.name.strip()) < 2:
            return "empty/too-short name"
        if not (0.0 <= c.confidence <= 1.0):
            return "confidence out of bounds"
        if c.provenance is None or not c.provenance.source_document_id:
            return "missing provenance (policy: no fact without provenance)"
        if c.proposed_type is not None and not self.registry.has_node_type(c.proposed_type):
            return f"unknown ontology type '{c.proposed_type}'"
        if c.confidence < self.config.min_entity_confidence:
            return f"confidence {c.confidence:.2f} below threshold"
        return None

    def _check_relationship(self, r: CandidateRelationship) -> str | None:
        if not r.source_name or not r.target_name:
            return "missing endpoint"
        if r.source_name.strip().lower() == r.target_name.strip().lower():
            return "self-loop"
        canonical, _ = self.registry.normalize_rel(r.rel_type)
        if canonical is None:
            return f"non-canonical relationship label '{r.rel_type}'"
        if r.provenance is None or not r.provenance.source_document_id:
            return "missing provenance"
        if r.confidence < self.config.min_relationship_confidence:
            return f"confidence {r.confidence:.2f} below threshold"
        return None

    # ------------------------------------------------------------------ #
    def validate_graph(self, store: GraphStore) -> ValidationReport:
        """Audit an existing store (CI-friendly invariant check)."""
        report = ValidationReport()
        ids = {e.id for e in store.iter_entities()}
        ids |= {d.id for d in store.iter_documents()}
        ids |= {c.id for c in store.iter_chunks()}

        doc_ids = {d.id for d in store.iter_documents()}
        chunk_ids = {c.id for c in store.iter_chunks()}

        for e in store.iter_entities():
            if not e.provenance:
                report.add(ValidationIssue(
                    subject_id=e.id, subject_kind="entity",
                    reason="entity without provenance"))
            if not getattr(e, "source_mentions", []):
                report.add(ValidationIssue(
                    severity="info", subject_id=e.id, subject_kind="entity",
                    reason="entity has no source mentions"))
            if not self.registry.has_node_type(e.entity_type):
                report.add(ValidationIssue(
                    subject_id=e.id, subject_kind="entity",
                    reason=f"entity type '{e.entity_type}' not in ontology"))
            if not (0.0 <= e.confidence <= 1.0):
                report.add(ValidationIssue(
                    subject_id=e.id, subject_kind="entity",
                    reason="confidence out of bounds"))

        for r in store.iter_relationships():
            if r.source_id not in ids or r.target_id not in ids:
                report.add(ValidationIssue(
                    subject_id=r.id, subject_kind="relationship",
                    reason="dangling endpoint"))
            if r.rel_type not in self.registry.rel_types:
                report.add(ValidationIssue(
                    subject_id=r.id, subject_kind="relationship",
                    reason=f"relationship type '{r.rel_type}' not canonical"))
            if not r.provenance:
                report.add(ValidationIssue(
                    subject_id=r.id, subject_kind="relationship",
                    reason="relationship without provenance"))
            else:
                if all(not p.source_text for p in r.provenance):
                    report.add(ValidationIssue(
                        severity="warning", subject_id=r.id,
                        subject_kind="relationship",
                        reason="all provenance lacks source_text"))
                # Check for missing document or chunk references
                for p in r.provenance:
                    if p.source_document_id and doc_ids and p.source_document_id not in doc_ids and p.source_document_id not in ids:
                        report.add(ValidationIssue(
                            severity="warning", subject_id=r.id,
                            subject_kind="relationship",
                            reason=f"provenance points to missing document '{p.source_document_id}'"))
                    if p.chunk_id and chunk_ids and p.chunk_id not in chunk_ids and p.chunk_id not in ids:
                        report.add(ValidationIssue(
                            severity="info", subject_id=r.id,
                            subject_kind="relationship",
                            reason=f"provenance points to missing chunk '{p.chunk_id}'"))
                # Check duplicate provenance records
                p_keys = [p.key() for p in r.provenance]
                if len(p_keys) > len(set(p_keys)):
                    report.add(ValidationIssue(
                        severity="info", subject_id=r.id,
                        subject_kind="relationship",
                        reason="duplicate provenance records found"))
        return report
