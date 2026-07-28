"""Neo4j backend adapter for GraphStore.

Drop-in: implements the same interface as NetworkXStore. Requires the
`neo4j` driver (`pip install neo4j`); raises a clear error otherwise.
All provenance and conflict metadata is stored as JSON properties so the
graph semantics (provenance lists, supersession chains) are backend-neutral.
"""
from __future__ import annotations

import json
from typing import Any, Iterable, Optional

from ..models import (
    ChunkRecord,
    DocumentNode,
    GraphEntity,
    GraphRelationship,
    MergeSuggestion,
    SectionNode,
)
from .store import GraphStore

_KIND_LABEL = {
    "entity": "Entity",
    "document": "Document",
    "section": "DocumentSection",
    "chunk": "Chunk",
}


class Neo4jStore(GraphStore):
    def __init__(self, uri: str, user: str, password: str, database: str = "neo4j"):
        try:
            from neo4j import GraphDatabase  # type: ignore
        except ImportError as exc:  # pragma: no cover
            raise RuntimeError(
                "Neo4j backend requires the 'neo4j' driver: pip install neo4j"
            ) from exc
        self._driver = GraphDatabase.driver(uri, auth=(user, password))
        self._db = database
        self._merge_suggestions: dict[str, MergeSuggestion] = {}

    # ------------------------------------------------------------ utilities
    def _merge_node(self, kind: str, rid: str, record: dict) -> None:
        label = _KIND_LABEL[kind]
        props = {"id": rid, "kind": kind, "record": json.dumps(record)}
        # promote a few queryable fields
        for f in ("canonical_name", "entity_type", "doc_type", "title", "status"):
            if f in record and record[f] is not None:
                props[f] = record[f]
        with self._driver.session(database=self._db) as s:
            s.run(
                f"MERGE (n:{label} {{id: $id}}) SET n += $props",
                id=rid, props=props,
            ).consume()

    def _read_node(self, kind: str, rid: str) -> Optional[dict]:
        label = _KIND_LABEL[kind]
        with self._driver.session(database=self._db) as s:
            rec = s.run(f"MATCH (n:{label} {{id: $id}}) RETURN n.record AS r",
                        id=rid).single()
        return json.loads(rec["r"]) if rec else None

    # ------------------------------------------------------------ entities
    def upsert_entity(self, e: GraphEntity) -> None:
        self._merge_node("entity", e.id, json.loads(e.model_dump_json()))

    def get_entity(self, eid: str) -> Optional[GraphEntity]:
        r = self._read_node("entity", eid)
        return GraphEntity.model_validate(r) if r else None

    def iter_entities(self) -> Iterable[GraphEntity]:
        with self._driver.session(database=self._db) as s:
            for rec in s.run("MATCH (n:Entity) RETURN n.record AS r"):
                yield GraphEntity.model_validate(json.loads(rec["r"]))

    # ------------------------------------------------------------ structural
    def upsert_document(self, d: DocumentNode) -> None:
        self._merge_node("document", d.id, json.loads(d.model_dump_json()))

    def get_document(self, did: str) -> Optional[DocumentNode]:
        r = self._read_node("document", did)
        return DocumentNode.model_validate(r) if r else None

    def iter_documents(self) -> Iterable[DocumentNode]:
        with self._driver.session(database=self._db) as s:
            for rec in s.run("MATCH (n:Document) RETURN n.record AS r"):
                yield DocumentNode.model_validate(json.loads(rec["r"]))

    def upsert_section(self, sec: SectionNode) -> None:
        self._merge_node("section", sec.id, json.loads(sec.model_dump_json()))
        self.link_structural(sec.document_id, sec.id, "STRUCT_CONTAINS")

    def upsert_chunk(self, c: ChunkRecord) -> None:
        self._merge_node("chunk", c.id, json.loads(c.model_dump_json()))
        parent = c.section_id or c.document_id
        self.link_structural(parent, c.id, "STRUCT_CONTAINS")

    def iter_chunks(self) -> Iterable[ChunkRecord]:
        with self._driver.session(database=self._db) as s:
            for rec in s.run("MATCH (n:Chunk) RETURN n.record AS r"):
                yield ChunkRecord.model_validate(json.loads(rec["r"]))

    def link_structural(self, src: str, tgt: str, link: str) -> None:
        with self._driver.session(database=self._db) as s:
            s.run(
                "MATCH (a {id: $a}), (b {id: $b}) "
                f"MERGE (a)-[r:{link}]->(b)", a=src, b=tgt,
            ).consume()

    # ------------------------------------------------------------ relationships
    def put_relationship(self, rel: GraphRelationship) -> None:
        with self._driver.session(database=self._db) as s:
            s.run(
                "MATCH (a {id: $a}), (b {id: $b}) "
                f"MERGE (a)-[r:{rel.rel_type} {{id: $rid}}]->(b) "
                "SET r.record = $rec, r.status = $status",
                a=rel.source_id, b=rel.target_id, rid=rel.id,
                rec=rel.model_dump_json(), status=rel.status,
            ).consume()

    def get_relationship(self, rel_id: str) -> Optional[GraphRelationship]:
        with self._driver.session(database=self._db) as s:
            rec = s.run("MATCH ()-[r {id: $id}]->() RETURN r.record AS x",
                        id=rel_id).single()
        return GraphRelationship.model_validate_json(rec["x"]) if rec else None

    def _scan(self, cypher: str, **params) -> Iterable[GraphRelationship]:
        with self._driver.session(database=self._db) as s:
            for rec in s.run(cypher, **params):
                yield GraphRelationship.model_validate_json(rec["x"])

    def iter_relationships(self) -> Iterable[GraphRelationship]:
        return self._scan("MATCH ()-[r]->() RETURN r.record AS x")

    def relationships_between(self, a, b, rel_type=None):
        if rel_type:
            return list(self._scan(
                f"MATCH (a {{id: $a}})-[r:{rel_type}]->(b {{id: $b}}) RETURN r.record AS x",
                a=a, b=b))
        return list(self._scan(
            "MATCH (a {id: $a})-[r]->(b {id: $b}) RETURN r.record AS x", a=a, b=b))

    def edges_from(self, nid):
        return list(self._scan("MATCH (a {id: $a})-[r]->() RETURN r.record AS x", a=nid))

    def edges_to(self, nid):
        return list(self._scan("MATCH ()-[r]->(b {id: $b}) RETURN r.record AS x", b=nid))

    def neighbors(self, nid, depth=1):
        with self._driver.session(database=self._db) as s:
            return {r["id"] for r in s.run(
                f"MATCH (a {{id: $a}})-[*1..{depth}]-(b) RETURN DISTINCT b.id AS id", a=nid)}

    # ------------------------------------------------------------ governance
    def put_merge_suggestion(self, s: MergeSuggestion) -> None:
        self._merge_suggestions[s.id] = s

    def merge_suggestions(self, status="pending"):
        return [s for s in self._merge_suggestions.values() if s.status == status]

    # ------------------------------------------------------------ housekeeping
    def stats(self) -> dict[str, Any]:
        with self._driver.session(database=self._db) as s:
            nodes = s.run("MATCH (n) RETURN n.kind AS k, count(*) AS c")
            edges = s.run("MATCH ()-[r]->() WHERE r.record IS NOT NULL RETURN count(*) AS c").single()
        return {
            "nodes_by_kind": {r["k"]: r["c"] for r in nodes},
            "engineering_relationships": edges["c"] if edges else 0,
            "pending_merge_suggestions": len(self.merge_suggestions()),
        }

    def save(self) -> None:  # server-side persistence; nothing to flush
        return None

    def load(self) -> None:
        with self._driver.session(database=self._db) as s:
            s.run("CREATE CONSTRAINT kg_id IF NOT EXISTS "
                  "FOR (n:Entity) REQUIRE n.id IS UNIQUE").consume()
