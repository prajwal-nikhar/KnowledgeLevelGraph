"""Standard models for retrieval evidence outputs across Vector, Graph, and Hybrid modes.
"""
from __future__ import annotations

from typing import Optional, Literal
from pydantic import BaseModel, Field


class EvidenceChunk(BaseModel):
    chunk_id: str
    document_id: str
    document_title: Optional[str] = None
    document_version: Optional[str] = None
    section_path: Optional[str] = None
    page: Optional[int] = None
    source_text: str
    score: float = 0.0
    retrieved_by: list[Literal["VECTOR", "GRAPH"]] = Field(default_factory=list)
    confidence: Optional[float] = None
    scoring_breakdown: Optional[dict[str, float]] = None


class MatchedEntity(BaseModel):
    id: str
    canonical_name: str
    entity_type: str
    aliases: list[str] = Field(default_factory=list)
    confidence: float = 1.0
    source_documents: list[str] = Field(default_factory=list)


class MatchedRelationship(BaseModel):
    source_name: str
    source_type: Optional[str] = None
    relationship: str
    target_name: str
    target_type: Optional[str] = None
    status: str = "active"
    confidence: float = 1.0
    provenance: list[dict] = Field(default_factory=list)


class VectorRetrievalResult(BaseModel):
    query: str
    mode: Literal["VECTOR"] = "VECTOR"
    top_k: int
    chunks: list[EvidenceChunk] = Field(default_factory=list)


class GraphRetrievalResult(BaseModel):
    query: str
    mode: Literal["GRAPH"] = "GRAPH"
    depth: int
    matched_entities: list[MatchedEntity] = Field(default_factory=list)
    relationships: list[MatchedRelationship] = Field(default_factory=list)
    neighboring_entities: list[MatchedEntity] = Field(default_factory=list)
    graph_depth: int = 1
    provenance_chunks: list[EvidenceChunk] = Field(default_factory=list)
    source_documents: list[str] = Field(default_factory=list)


class HybridRetrievalResult(BaseModel):
    query: str
    mode: Literal["HYBRID"] = "HYBRID"
    top_k: int
    depth: int
    evidence: list[EvidenceChunk] = Field(default_factory=list)
    matched_entities: list[MatchedEntity] = Field(default_factory=list)
    matched_relationships: list[MatchedRelationship] = Field(default_factory=list)
    scores: dict[str, float] = Field(default_factory=dict)
