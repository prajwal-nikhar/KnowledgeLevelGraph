"""Conflict & version management for relationships.

Principles:
  * A relationship assertion is never overwritten or deleted.
  * If a NEWER document version re-asserts the same (subject, predicate),
    it co-exists with the old one; the older edge becomes
    status=superseded (superseded_by → new edge). History is queryable.
  * Same-version conflicting objects → both edges flagged conflict=True.
  * 'Single-valued' predicates (config.single_valued_rels, default USES)
    trigger supersession; multi-valued predicates accrete by design.
"""
from __future__ import annotations

import re
from typing import Optional

from .config import PipelineConfig
from .graph.store import GraphStore
from .models import GraphRelationship, Provenance
from .ontology.registry import OntologyRegistry
from .resolve.normalize import normalize_name

_VER_TAIL = re.compile(r"\b(?:rev(?:ision)?|version|ver|issue|v)\s*"
                       r"[:#.\- ]?\s*[\w.]+\s*$", re.I)


def doc_family(store: GraphStore, doc_id: str) -> str:
    """Identity of a document *family* across revisions: doc number if the
    document recorded one, else its title with version markers stripped,
    else the raw id (unregistered docs, e.g. in unit tests)."""
    doc = store.get_document(doc_id)
    if doc is None:
        return doc_id
    number = doc.metadata.get("doc_number")
    if number:
        return str(number).lower()
    title = _VER_TAIL.sub("", normalize_name(doc.title)).strip()
    return title or doc_id


def parse_version(v: Optional[str]) -> tuple:
    """Semver-ish tuple for comparison; None/unknown -> (-1,)."""
    if not v:
        return (-1,)
    parts = re.split(r"[.\-]", str(v))
    out: list = []
    for p in parts:
        if p.isdigit():
            out.append(int(p))
            break_after = False
        else:
            m = re.match(r"(\d+)?([A-Za-z]+)?$", p)
            if m:
                if m.group(1):
                    out.append(int(m.group(1)))
                if m.group(2):
                    out.append(m.group(2))
        if len(out) >= 4:
            break
    return tuple(out) if out else (-1,)


class RelationshipManager:
    def __init__(self, store: GraphStore, registry: OntologyRegistry,
                 config: PipelineConfig):
        self.store = store
        self.registry = registry
        self.config = config

    # ------------------------------------------------------------------ #
    def assert_relationship(
        self,
        source_id: str,
        target_id: str,
        rel_label: str,
        prov: Provenance,
        properties: Optional[dict] = None,
        confidence: float = 0.5,
    ) -> Optional[GraphRelationship]:
        canonical, flip = self.registry.normalize_rel(rel_label)
        if canonical is None:
            return None  # unknown types must go through proposals first
        if flip:
            source_id, target_id = target_id, source_id
        if source_id == target_id:
            return None
        # canonical endpoint order for symmetric relations (dedupe stability)
        key_source, key_target = source_id, target_id
        if self.registry.is_symmetric(canonical) and target_id < source_id:
            key_source, key_target = target_id, source_id

        existing = self.store.relationships_between(
            key_source, key_target, rel_type=canonical)
        if existing:
            rel = existing[0]
            prov_keys = {p.key() for p in rel.provenance}
            if prov.key() not in prov_keys:
                rel.provenance.append(prov)
            rel.confidence = max(rel.confidence, confidence)
            rel.properties.update({k: v for k, v in (properties or {}).items()
                                   if k not in rel.properties})
            self.store.put_relationship(rel)
            return rel

        new_rel = GraphRelationship(
            id=GraphRelationship(
                id="", rel_type=canonical, source_id=key_source,
                target_id=key_target).natural_key(),
            rel_type=canonical, source_id=key_source, target_id=key_target,
            properties=dict(properties or {}), confidence=confidence,
            status="active", valid_from=prov.document_version,
            provenance=[prov])

        # supersession / conflict on single-valued predicates
        if canonical in set(self.config.single_valued_rels):
            self._apply_supersession(new_rel, prov)

        self.store.put_relationship(new_rel)
        return new_rel

    # ------------------------------------------------------------------ #
    def _apply_supersession(self, new_rel: GraphRelationship,
                            prov: Provenance) -> None:
        """Supersession is *document-family scoped*: a newer revision of the
        same document family replaces that family's earlier assertion for the
        same (subject, single-valued predicate). Assertions from other
        documents co-exist (a product may legitimately USE many things)."""
        new_v = parse_version(prov.document_version)
        new_family = doc_family(self.store, prov.source_document_id)
        for old in self.store.edges_from(new_rel.source_id):
            if old.rel_type != new_rel.rel_type or \
                    old.target_id == new_rel.target_id or \
                    old.status == "superseded":
                continue
            old_doc_id = old.provenance[-1].source_document_id \
                if old.provenance else ""
            if not old_doc_id or doc_family(self.store, old_doc_id) != new_family:
                continue  # different document family → co-exist, don't supersede
            old_v = parse_version(old.valid_from)
            if new_v > old_v:
                old.status = "superseded"
                old.superseded_by = new_rel.id
                old.valid_to = prov.document_version
                self.store.put_relationship(old)
            elif new_v == old_v and prov.document_version:
                # same-version disagreement → visible conflict, keep both
                old.conflict = True
                new_rel.conflict = True
                old.status = "conflict"
                new_rel.status = "conflict"
                self.store.put_relationship(old)
            else:
                # assertion from an older document: still recorded (no overwrite)
                new_rel.status = "conflict"
                new_rel.conflict = True

    # ------------------------------------------------------------------ #
    # queries required by the spec
    # ------------------------------------------------------------------ #
    def latest(self, source_id: str, rel_type: str) -> list[GraphRelationship]:
        """Current best-known object(s) for (subject, predicate)."""
        canonical, _ = self.registry.normalize_rel(rel_type)
        rels = [r for r in self.store.edges_from(source_id)
                if r.rel_type == canonical and r.status == "active"]
        rels.sort(key=lambda r: parse_version(r.valid_from), reverse=True)
        return rels

    def history(self, source_id: str, rel_type: str) -> list[GraphRelationship]:
        """Full assertion history incl. superseded and conflicted edges."""
        canonical, _ = self.registry.normalize_rel(rel_type)
        rels = [r for r in self.store.edges_from(source_id)
                if canonical is None or r.rel_type == canonical]
        rels.sort(key=lambda r: (r.created_at, r.valid_from or ""))
        return rels

    def what_changed(self, doc_id_old: str, doc_id_new: str) -> dict:
        """Relationships asserted by two document versions → added/removed."""
        def rels_of(doc_id: str) -> set[tuple]:
            out = set()
            for r in self.store.iter_relationships():
                if any(p.source_document_id == doc_id for p in r.provenance):
                    out.add((r.source_id, r.rel_type, r.target_id))
            return out

        old_set, new_set = rels_of(doc_id_old), rels_of(doc_id_new)
        return {
            "added": sorted(new_set - old_set),
            "removed": sorted(old_set - new_set),
            "unchanged": sorted(old_set & new_set),
        }
