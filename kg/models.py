"""Core data models.

Everything is product-agnostic by construction: models store *types* and
*references*, never domain vocabulary. Every fact carries Provenance.
"""
from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timezone
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def stable_id(*parts: str) -> str:
    """Deterministic UUID from string parts (idempotent re-ingestion)."""
    raw = "::".join(p for p in parts if p is not None)
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return str(uuid.UUID(hex=digest[:32]))


# --------------------------------------------------------------------------- #
# provenance
# --------------------------------------------------------------------------- #


class Provenance(BaseModel):
    """Traceability record attached to every node/edge assertion."""

    provenance_id: Optional[str] = None
    source_document_id: str
    document_title: Optional[str] = None
    document_version: Optional[str] = None
    section_path: Optional[str] = None
    page: Optional[int] = None
    chunk_id: Optional[str] = None
    source_text: str = ""                       # verbatim evidence (truncated)
    sheet_name: Optional[str] = None
    row_number: Optional[int] = None
    column_name: Optional[str] = None
    parser_name: Optional[str] = None
    extraction_timestamp: datetime = Field(default_factory=utcnow)
    extraction_method: str = "unknown"          # e.g. "rule:cue-phrase", "table:row"
    extractor_version: str = "0.1.0"
    confidence: float = 0.5

    def key(self) -> str:
        return stable_id(
            self.source_document_id,
            self.document_version or "",
            self.chunk_id or "",
            self.extraction_method,
            self.source_text[:80],
        )


class SourceMention(BaseModel):
    original_text: str
    source_document_id: str
    document_version: Optional[str] = None
    section_path: Optional[str] = None
    page: Optional[int] = None
    chunk_id: Optional[str] = None
    timestamp: datetime = Field(default_factory=utcnow)


# --------------------------------------------------------------------------- #
# document-side structural records (also become graph nodes)
# --------------------------------------------------------------------------- #


class DocumentNode(BaseModel):
    id: str
    title: str
    doc_type: str = "Unknown/Other"
    doc_type_confidence: float = 0.0
    format: str = "unknown"
    version: Optional[str] = None
    path: str = ""
    checksum: str = ""
    product_refs: list[str] = Field(default_factory=list)   # resolved entity ids
    system_refs: list[str] = Field(default_factory=list)
    project_refs: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    parse_status: str = "ok"                # ok | degraded | failed
    status: str = "active"                  # active | superseded
    ingested_at: datetime = Field(default_factory=utcnow)


class SectionNode(BaseModel):
    id: str
    document_id: str
    number: Optional[str] = None            # "3.2"
    title: str = ""
    path: str = ""                          # "1 Intro / 1.2 Scope"
    level: int = 1
    order: int = 0
    page_start: Optional[int] = None


class ChunkRecord(BaseModel):
    id: str
    document_id: str
    section_id: Optional[str] = None
    section_path: str = ""
    index: int = 0
    kind: str = "text"                      # text | table_row
    text: str = ""
    page: Optional[int] = None
    metadata: dict[str, Any] = Field(default_factory=dict)


# --------------------------------------------------------------------------- #
# extraction candidates (pre-resolution)
# --------------------------------------------------------------------------- #


class CandidateEntity(BaseModel):
    """An entity mention extracted from text, not yet resolved to the graph."""

    name: str
    proposed_type: Optional[str] = None     # None -> unmapped -> generic Entity
    description: Optional[str] = None
    properties: dict[str, Any] = Field(default_factory=dict)
    aliases: list[str] = Field(default_factory=list)
    confidence: float = 0.5
    provenance: Provenance


class CandidateRelationship(BaseModel):
    """A relationship asserted between two candidate/known entity names."""

    rel_type: str                            # pre-normalization label is fine
    source_name: str
    target_name: str
    direction_flipped: bool = False          # set by passive-phrase patterns
    properties: dict[str, Any] = Field(default_factory=dict)
    confidence: float = 0.5
    provenance: Provenance


# --------------------------------------------------------------------------- #
# graph-resident records
# --------------------------------------------------------------------------- #


class GraphEntity(BaseModel):
    id: str
    canonical_name: str
    entity_type: str = "Entity"             # must exist in ontology registry
    ontology_layer: str = "core"            # core | domain:<pack> | generic
    description: Optional[str] = None
    aliases: list[str] = Field(default_factory=list)
    properties: dict[str, Any] = Field(default_factory=dict)
    source_documents: list[str] = Field(default_factory=list)
    source_mentions: list[SourceMention] = Field(default_factory=list)
    confidence: float = 0.5
    status: str = "confirmed"               # confirmed | provisional
    provenance: list[Provenance] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class GraphRelationship(BaseModel):
    id: str
    rel_type: str                            # canonical ontology relationship
    source_id: str
    target_id: str
    properties: dict[str, Any] = Field(default_factory=dict)
    confidence: float = 0.5
    status: str = "active"                   # active | superseded | conflict | pending
    valid_from: Optional[str] = None         # doc version that introduced it
    valid_to: Optional[str] = None
    superseded_by: Optional[str] = None      # relationship id
    conflict: bool = False
    provenance: list[Provenance] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utcnow)

    def natural_key(self) -> str:
        return stable_id(self.rel_type, self.source_id, self.target_id)


# --------------------------------------------------------------------------- #
# governance records
# --------------------------------------------------------------------------- #


class ConceptProposal(BaseModel):
    """A proposed new ontology concept (node type or relationship type).

    Never auto-applied: requires explicit approval to join a domain pack.
    """

    id: str
    kind: Literal["node_type", "relationship_type"]
    proposed_name: str
    meaning: str = ""                        # raw phrase / inferred gloss
    suggested_parent: Optional[str] = None   # for node types
    source_entity_type: Optional[str] = None # for relationships
    target_entity_type: Optional[str] = None # for relationships
    occurrences: int = 1
    confidence: float = 0.5
    status: str = "pending"                  # pending | approved | rejected
    evidence: list[Provenance] = Field(default_factory=list)
    first_seen: datetime = Field(default_factory=utcnow)
    last_seen: datetime = Field(default_factory=utcnow)


class MergeSuggestion(BaseModel):
    """Similarity-only candidate merge. NEVER applied automatically."""

    id: str
    entity_a_id: str
    entity_b_id: str
    similarity: float
    reason: str
    status: str = "pending"                  # pending | approved | rejected
    evidence: list[Provenance] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utcnow)


# --------------------------------------------------------------------------- #
# validation
# --------------------------------------------------------------------------- #


class ValidationIssue(BaseModel):
    severity: str = "error"                  # error | warning
    subject_id: str = ""
    subject_kind: str = ""                   # entity | relationship | chunk | ...
    reason: str = ""


class ValidationReport(BaseModel):
    ok: bool = True
    issues: list[ValidationIssue] = Field(default_factory=list)
    quarantined: int = 0

    def add(self, issue: ValidationIssue) -> None:
        self.issues.append(issue)
        if issue.severity == "error":
            self.ok = False
