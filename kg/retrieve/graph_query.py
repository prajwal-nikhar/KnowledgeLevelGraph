"""Graph retrieval API: neighborhoods, paths, and the version-aware queries
required by the spec ("latest known", "history", "what changed")."""
from __future__ import annotations

from typing import Optional

from ..graph.store import GraphStore
from ..models import GraphEntity, GraphRelationship
from ..ontology.registry import OntologyRegistry
from ..versioning import parse_version


class GraphQuery:
    def __init__(self, store: GraphStore, registry: OntologyRegistry):
        self.store = store
        self.registry = registry

    # ------------------------------------------------------------------ #
    def find_entities(self, text: str) -> list[GraphEntity]:
        """Substring search over names + aliases (case-insensitive)."""
        q = text.strip().lower()
        out = []
        for e in self.store.iter_entities():
            hay = [e.canonical_name.lower(), *(a.lower() for a in e.aliases)]
            if any(q in h for h in hay):
                out.append(e)
        return out

    # ------------------------------------------------------------------ #
    def subgraph(self, entity_id: str, depth: int = 2,
                 rel_types: Optional[set[str]] = None) -> dict:
        """Entity-centered subgraph (engineering edges only)."""
        nodes: dict[str, GraphEntity] = {}
        edges: list[GraphRelationship] = []
        frontier = {entity_id}
        seen = set(frontier)
        for _ in range(depth + 1):
            next_frontier: set[str] = set()
            for nid in frontier:
                e = self.store.get_entity(nid)
                if e is not None:
                    nodes[nid] = e
                for rel in [*self.store.edges_from(nid),
                            *self.store.edges_to(nid)]:
                    if rel_types and rel.rel_type not in rel_types:
                        continue
                    edges.append(rel)
                    other = rel.target_id if rel.source_id == nid else rel.source_id
                    if other not in seen:
                        seen.add(other)
                        next_frontier.add(other)
            frontier = next_frontier
            if not frontier:
                break
        return {"nodes": list(nodes.values()), "edges": edges}

    def paths_between(self, a_id: str, b_id: str, max_depth: int = 6) -> list[list[str]]:
        """Simple entity-id paths (up to max_depth), ignoring direction."""
        import networkx as nx
        g = nx.Graph()
        for r in self.store.iter_relationships():
            g.add_edge(r.source_id, r.target_id)
        if a_id not in g or b_id not in g:
            return []
        out = []
        for path in nx.all_simple_paths(g, a_id, b_id, cutoff=max_depth):
            out.append(path)
            if len(out) >= 10:
                break
        return out

    def retrieve_graph(self, query: str, depth: int = 2, top_k: int = 5,
                       is_historical: bool = False) -> GraphRetrievalResult:
        """Controlled graph retrieval: entity linking, alias resolution,
        neighborhood expansion, and provenance extraction."""
        from .retrieval_models import (
            EvidenceChunk, GraphRetrievalResult, MatchedEntity, MatchedRelationship
        )

        matched_ents = self.find_entities(query)
        if not matched_ents:
            # Fallback: tokenize query and look up entity tokens
            words = [w for w in re.findall(r"\b[A-Za-z0-9_\-]{2,}\b", query)
                     if w.lower() not in {"what", "which", "does", "have", "with", "from", "that", "this", "the", "and", "use", "used", "know", "about"}]
            seen_ids = set()
            for w in words:
                for e in self.find_entities(w):
                    if e.id not in seen_ids:
                        seen_ids.add(e.id)
                        matched_ents.append(e)

        matched_entities_list: list[MatchedEntity] = [
            MatchedEntity(
                id=e.id, canonical_name=e.canonical_name, entity_type=e.entity_type,
                aliases=list(e.aliases), confidence=e.confidence,
                source_documents=list(e.source_documents)
            ) for e in matched_ents[:top_k]
        ]

        nodes_map: dict[str, GraphEntity] = {}
        edges_list: list[GraphRelationship] = []
        visited_nodes: set[str] = set()

        for m_ent in matched_entities_list:
            sub = self.subgraph(m_ent.id, depth=depth)
            for n in sub["nodes"]:
                nodes_map[n.id] = n
                visited_nodes.add(n.id)
            for edge in sub["edges"]:
                if not is_historical and edge.status == "superseded":
                    continue
                if edge not in edges_list:
                    edges_list.append(edge)

        matched_ids = {m.id for m in matched_entities_list}
        neighboring_entities_list: list[MatchedEntity] = [
            MatchedEntity(
                id=n.id, canonical_name=n.canonical_name, entity_type=n.entity_type,
                aliases=list(n.aliases), confidence=n.confidence,
                source_documents=list(n.source_documents)
            ) for nid, n in nodes_map.items() if nid not in matched_ids
        ]

        rel_models: list[MatchedRelationship] = []
        prov_chunks_map: dict[str, EvidenceChunk] = {}
        source_docs: set[str] = set()

        for r in edges_list:
            src_ent = self.store.get_entity(r.source_id)
            tgt_ent = self.store.get_entity(r.target_id)
            src_name = src_ent.canonical_name if src_ent else r.source_id
            tgt_name = tgt_ent.canonical_name if tgt_ent else r.target_id

            prov_list = []
            for p in r.provenance:
                doc_id = p.source_document_id
                if doc_id:
                    source_docs.add(doc_id)

                prov_dict = {
                    "source_document_id": doc_id,
                    "document_version": p.document_version,
                    "section_path": p.section_path,
                    "page": p.page,
                    "chunk_id": p.chunk_id,
                    "source_text": p.source_text,
                }
                prov_list.append(prov_dict)

                cid = p.chunk_id or f"prov-{doc_id}-{p.section_path}"
                if cid not in prov_chunks_map:
                    doc = self.store.get_document(doc_id) if doc_id else None
                    prov_chunks_map[cid] = EvidenceChunk(
                        chunk_id=cid,
                        document_id=doc_id or "unknown",
                        document_title=doc.title if doc else doc_id,
                        document_version=p.document_version,
                        section_path=p.section_path,
                        page=p.page,
                        source_text=p.source_text or "",
                        score=0.8,
                        retrieved_by=["GRAPH"],
                    )

            rel_models.append(MatchedRelationship(
                source_name=src_name,
                source_type=src_ent.entity_type if src_ent else None,
                relationship=r.rel_type,
                target_name=tgt_name,
                target_type=tgt_ent.entity_type if tgt_ent else None,
                status=r.status,
                confidence=r.confidence,
                provenance=prov_list,
            ))

        return GraphRetrievalResult(
            query=query,
            depth=depth,
            matched_entities=matched_entities_list,
            relationships=rel_models[:top_k * 4],
            neighboring_entities=neighboring_entities_list[:top_k * 4],
            graph_depth=depth,
            provenance_chunks=list(prov_chunks_map.values())[:top_k * 2],
            source_documents=sorted(source_docs),
        )

    # ------------------------------------------------------------------ #
    # required version-aware queries
    # ------------------------------------------------------------------ #
    def latest(self, entity_id: str, rel_type: str) -> list[GraphRelationship]:
        canonical, _ = self.registry.normalize_rel(rel_type)
        rels = [r for r in self.store.edges_from(entity_id)
                if (canonical is None or r.rel_type == canonical)
                and r.status == "active"]
        rels.sort(key=lambda r: parse_version(r.valid_from), reverse=True)
        return rels

    def history(self, entity_id: str, rel_type: str) -> list[GraphRelationship]:
        canonical, _ = self.registry.normalize_rel(rel_type)
        rels = [r for r in self.store.edges_from(entity_id)
                if canonical is None or r.rel_type == canonical]
        rels.sort(key=lambda r: (r.created_at, r.valid_from or ""))
        return rels

    def what_changed(self, doc_id_old: str, doc_id_new: str) -> dict:
        def rels_of(doc_id: str) -> set[tuple]:
            return {(r.source_id, r.rel_type, r.target_id)
                    for r in self.store.iter_relationships()
                    if any(p.source_document_id == doc_id for p in r.provenance)}
        old_set, new_set = rels_of(doc_id_old), rels_of(doc_id_new)
        return {"added": sorted(new_set - old_set),
                "removed": sorted(old_set - new_set),
                "unchanged": sorted(old_set & new_set)}
