"""Graph backend interface. Implementations: NetworkXStore (embedded),
Neo4jStore (server). All engineered knowledge passes through this interface,
so backends are interchangeable without pipeline changes.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Iterable, Optional

from ..models import (
    ChunkRecord,
    DocumentNode,
    GraphEntity,
    GraphRelationship,
    MergeSuggestion,
    SectionNode,
)

STRUCT_CONTAINS = "STRUCT_CONTAINS"     # doc->section->chunk (internal)
STRUCT_MENTIONS = "STRUCT_MENTIONS"     # chunk->entity (internal)


class GraphStore(ABC):
    # ---------------- entities ----------------
    @abstractmethod
    def upsert_entity(self, entity: GraphEntity) -> None: ...
    @abstractmethod
    def get_entity(self, entity_id: str) -> Optional[GraphEntity]: ...
    @abstractmethod
    def iter_entities(self) -> Iterable[GraphEntity]: ...

    # ---------------- structural records ----------------
    @abstractmethod
    def upsert_document(self, doc: DocumentNode) -> None: ...
    @abstractmethod
    def get_document(self, doc_id: str) -> Optional[DocumentNode]: ...
    @abstractmethod
    def iter_documents(self) -> Iterable[DocumentNode]: ...
    @abstractmethod
    def upsert_section(self, section: SectionNode) -> None: ...
    @abstractmethod
    def upsert_chunk(self, chunk: ChunkRecord) -> None: ...
    @abstractmethod
    def iter_chunks(self) -> Iterable[ChunkRecord]: ...
    @abstractmethod
    def link_structural(self, source_id: str, target_id: str, link_type: str) -> None: ...

    # ---------------- relationships ----------------
    @abstractmethod
    def put_relationship(self, rel: GraphRelationship) -> None: ...
    @abstractmethod
    def get_relationship(self, rel_id: str) -> Optional[GraphRelationship]: ...
    @abstractmethod
    def iter_relationships(self) -> Iterable[GraphRelationship]: ...
    @abstractmethod
    def relationships_between(
        self, source_id: str, target_id: str, rel_type: Optional[str] = None
    ) -> list[GraphRelationship]: ...
    @abstractmethod
    def edges_from(self, node_id: str) -> list[GraphRelationship]: ...
    @abstractmethod
    def edges_to(self, node_id: str) -> list[GraphRelationship]: ...
    @abstractmethod
    def neighbors(self, node_id: str, depth: int = 1) -> set[str]: ...

    # ---------------- governance ----------------
    @abstractmethod
    def put_merge_suggestion(self, s: MergeSuggestion) -> None: ...
    @abstractmethod
    def merge_suggestions(self, status: str = "pending") -> list[MergeSuggestion]: ...

    # ---------------- housekeeping ----------------
    @abstractmethod
    def stats(self) -> dict[str, Any]: ...
    @abstractmethod
    def save(self) -> None: ...
    @abstractmethod
    def load(self) -> None: ...
