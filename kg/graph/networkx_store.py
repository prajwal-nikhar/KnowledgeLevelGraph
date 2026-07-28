"""Embedded graph backend: NetworkX MultiDiGraph + JSON persistence."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable, Optional

import networkx as nx

from ..models import (
    ChunkRecord,
    DocumentNode,
    GraphEntity,
    GraphRelationship,
    MergeSuggestion,
    SectionNode,
)
from .store import GraphStore

_KIND_MODEL = {
    "entity": GraphEntity,
    "document": DocumentNode,
    "section": SectionNode,
    "chunk": ChunkRecord,
}


class NetworkXStore(GraphStore):
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else None
        self.g = nx.MultiDiGraph()
        self._merge_suggestions: dict[str, MergeSuggestion] = {}

    # ------------------------------------------------------------ entities
    def upsert_entity(self, entity: GraphEntity) -> None:
        self.g.add_node(entity.id, kind="entity",
                        record=json.loads(entity.model_dump_json()))

    def get_entity(self, entity_id: str) -> Optional[GraphEntity]:
        return self._get("entity", entity_id)  # type: ignore[return-value]

    def iter_entities(self) -> Iterable[GraphEntity]:
        return self._iter("entity")  # type: ignore[return-value]

    # ------------------------------------------------------------- structural
    def upsert_document(self, doc: DocumentNode) -> None:
        self.g.add_node(doc.id, kind="document",
                        record=json.loads(doc.model_dump_json()))

    def get_document(self, doc_id: str) -> Optional[DocumentNode]:
        return self._get("document", doc_id)  # type: ignore[return-value]

    def iter_documents(self) -> Iterable[DocumentNode]:
        return self._iter("document")  # type: ignore[return-value]

    def upsert_section(self, section: SectionNode) -> None:
        self.g.add_node(section.id, kind="section",
                        record=json.loads(section.model_dump_json()))
        self.link_structural(section.document_id, section.id, "STRUCT_CONTAINS")

    def upsert_chunk(self, chunk: ChunkRecord) -> None:
        self.g.add_node(chunk.id, kind="chunk",
                        record=json.loads(chunk.model_dump_json()))
        if chunk.section_id:
            self.link_structural(chunk.section_id, chunk.id, "STRUCT_CONTAINS")
        else:
            self.link_structural(chunk.document_id, chunk.id, "STRUCT_CONTAINS")

    def iter_chunks(self) -> Iterable[ChunkRecord]:
        return self._iter("chunk")  # type: ignore[return-value]

    def iter_sections(self) -> Iterable[SectionNode]:
        return self._iter("section")  # type: ignore[return-value]

    def link_structural(self, source_id: str, target_id: str, link_type: str) -> None:
        if source_id in self.g and target_id in self.g:
            if not any(
                d.get("link") == link_type
                for _k, d in self.g.get_edge_data(source_id, target_id, default={}).items()
            ):
                self.g.add_edge(source_id, target_id, key=f"{link_type}:{source_id}:{target_id}",
                                link=link_type, structural=True)

    # ---------------------------------------------------------- relationships
    def put_relationship(self, rel: GraphRelationship) -> None:
        if rel.source_id not in self.g or rel.target_id not in self.g:
            raise KeyError(f"relationship endpoint missing: {rel.id}")
        self.g.add_edge(rel.source_id, rel.target_id, key=rel.id,
                        record=json.loads(rel.model_dump_json()),
                        structural=False)

    def get_relationship(self, rel_id: str) -> Optional[GraphRelationship]:
        for _s, _t, d in self.g.edges(data=True):
            if not d.get("structural") and d["record"]["id"] == rel_id:
                return GraphRelationship.model_validate(d["record"])
        return None

    def iter_relationships(self) -> Iterable[GraphRelationship]:
        for _s, _t, d in self.g.edges(data=True):
            if not d.get("structural"):
                yield GraphRelationship.model_validate(d["record"])

    def relationships_between(self, source_id, target_id, rel_type=None):
        out = []
        for s, t, d in self.g.edges(data=True):
            if d.get("structural"):
                continue
            if s == source_id and t == target_id:
                r = GraphRelationship.model_validate(d["record"])
                if rel_type is None or r.rel_type == rel_type:
                    out.append(r)
        return out

    def edges_from(self, node_id: str) -> list[GraphRelationship]:
        return [GraphRelationship.model_validate(d["record"])
                for _s, _t, d in self.g.out_edges(node_id, data=True)
                if not d.get("structural")]

    def edges_to(self, node_id: str) -> list[GraphRelationship]:
        return [GraphRelationship.model_validate(d["record"])
                for _s, _t, d in self.g.in_edges(node_id, data=True)
                if not d.get("structural")]

    def neighbors(self, node_id: str, depth: int = 1) -> set[str]:
        if node_id not in self.g:
            return set()
        lengths = nx.single_source_shortest_path_length(
            self.g.to_undirected(as_view=True), node_id, cutoff=depth
        )
        return {n for n in lengths if n != node_id}

    # ------------------------------------------------------------- governance
    def put_merge_suggestion(self, s: MergeSuggestion) -> None:
        self._merge_suggestions[s.id] = s

    def merge_suggestions(self, status: str = "pending") -> list[MergeSuggestion]:
        return [s for s in self._merge_suggestions.values() if s.status == status]

    # ------------------------------------------------------------- internals
    def _get(self, kind: str, rid: str):
        node = self.g.nodes.get(rid)
        if not node or node.get("kind") != kind:
            return None
        return _KIND_MODEL[kind].model_validate(node["record"])

    def _iter(self, kind: str):
        model = _KIND_MODEL[kind]
        for _n, data in self.g.nodes(data=True):
            if data.get("kind") == kind:
                yield model.model_validate(data["record"])

    # ------------------------------------------------------------- persistence
    def stats(self) -> dict[str, Any]:
        kinds: dict[str, int] = {}
        for _n, d in self.g.nodes(data=True):
            kinds[d.get("kind", "?")] = kinds.get(d.get("kind", "?"), 0) + 1
        eng_edges = sum(1 for _s, _t, d in self.g.edges(data=True)
                        if not d.get("structural"))
        return {
            "nodes_by_kind": kinds,
            "engineering_relationships": eng_edges,
            "structural_edges": self.g.number_of_edges() - eng_edges,
            "pending_merge_suggestions": len(self.merge_suggestions()),
        }

    def save(self) -> None:
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "nodes": [
                {"id": n, "kind": d.get("kind"), "record": d.get("record")}
                for n, d in self.g.nodes(data=True)
            ],
            "edges": [
                {"source": s, "target": t, "key": k,
                 "structural": bool(d.get("structural")),
                 "link": d.get("link"),
                 "record": d.get("record")}
                for s, t, k, d in self.g.edges(keys=True, data=True)
            ],
            "merge_suggestions": [
                json.loads(s.model_dump_json())
                for s in self._merge_suggestions.values()
            ],
        }
        self.path.write_text(json.dumps(payload, indent=1), encoding="utf-8")

    def load(self) -> None:
        if not self.path or not self.path.exists():
            return
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        self.g = nx.MultiDiGraph()
        for n in payload.get("nodes", []):
            self.g.add_node(n["id"], kind=n.get("kind"), record=n.get("record"))
        for e in payload.get("edges", []):
            self.g.add_edge(e["source"], e["target"], key=e["key"],
                            structural=e.get("structural", False),
                            link=e.get("link"), record=e.get("record"))
        self._merge_suggestions = {
            s["id"]: MergeSuggestion.model_validate(s)
            for s in payload.get("merge_suggestions", [])
        }
