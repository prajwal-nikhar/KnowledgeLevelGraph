"""Hybrid retrieval: vector hits -> chunk->entity links -> graph expansion.

Returns an LLM-ready context dict with citations (document, section, chunk)
for every included fact.
"""
from __future__ import annotations

from ..config import PipelineConfig
from ..graph.store import STRUCT_MENTIONS, GraphStore
from ..ontology.registry import OntologyRegistry
from .graph_query import GraphQuery
from .vector import VectorIndex


class HybridRetriever:
    def __init__(self, store: GraphStore, registry: OntologyRegistry,
                 vector: VectorIndex, config: PipelineConfig):
        self.store = store
        self.registry = registry
        self.vector = vector
        self.config = config
        self.gq = GraphQuery(store, registry)

    # ------------------------------------------------------------------ #
    def entities_of_chunk(self, chunk_id: str) -> list[str]:
        return [e.target_id for e in
                self._structural_from(chunk_id) if e.target_id]

    def _structural_from(self, node_id):
        # structural edges are accessible through the store's neighbors API;
        # we filter here by checking entity existence.
        for nid in self.store.neighbors(node_id, depth=1):
            ent = self.store.get_entity(nid)
            if ent is not None:
                class _E:  # lightweight edge shim
                    target_id = nid
                yield _E()

    # ------------------------------------------------------------------ #
    def build_context(self, query: str, top_k: int | None = None,
                      depth: int | None = None) -> dict:
        top_k = top_k or self.config.vector_top_k
        depth = depth or self.config.graph_expand_depth

        hits = self.vector.search(query, k=top_k)
        chunks: dict[str, dict] = {}
        entity_ids: list[str] = []
        for h in hits:
            h = dict(h)
            chunks[h["chunk_id"]] = h
            for eid in self.entities_of_chunk(h["chunk_id"]):
                if eid not in entity_ids:
                    entity_ids.append(eid)

        # graph expansion around hit entities + explicit name matches
        for e in self.gq.find_entities(query):
            if e.id not in entity_ids:
                entity_ids.append(e.id)

        entities: dict[str, dict] = {}
        triples: list[dict] = []
        for eid in entity_ids:
            sub = self.gq.subgraph(eid, depth=depth)
            for n in sub["nodes"]:
                entities[n.id] = {
                    "id": n.id, "name": n.canonical_name, "type": n.entity_type,
                    "confidence": n.confidence,
                    "source_documents": n.source_documents,
                }
            for r in sub["edges"]:
                key = (r.source_id, r.rel_type, r.target_id)
                if any((t["source"], t["rel"], t["target"]) == key
                       for t in triples):
                    continue
                src = self.store.get_entity(r.source_id)
                tgt = self.store.get_entity(r.target_id)
                src_name = src.canonical_name if src else self._doc_title(r.source_id)
                tgt_name = tgt.canonical_name if tgt else self._doc_title(r.target_id)
                first_prov = r.provenance[0] if r.provenance else None
                triples.append({
                    "source": src_name,
                    "rel": r.rel_type,
                    "target": tgt_name,
                    "status": r.status,
                    "confidence": r.confidence,
                    "citation": ({
                        "document": first_prov.source_document_id,
                        "version": first_prov.document_version,
                        "section": first_prov.section_path,
                        "chunk": first_prov.chunk_id,
                    } if first_prov else None),
                })
        return {
            "query": query,
            "chunks": list(chunks.values()),
            "entities": list(entities.values()),
            "relationships": triples,
        }

    # ------------------------------------------------------------------ #
    def retrieve_hybrid(self, query: str, top_k: int = 5, depth: int = 2,
                        is_historical: bool = False) -> HybridRetrievalResult:
        """Combine Vector + Graph retrieval with transparent weighted scoring
        and deduplication."""
        from .retrieval_models import EvidenceChunk, HybridRetrievalResult

        v_res = self.vector.retrieve_vector(
            query, top_k=top_k * 2, store=self.store, is_historical=is_historical
        )
        g_res = self.gq.retrieve_graph(
            query, depth=depth, top_k=top_k * 2, is_historical=is_historical
        )

        merged_chunks: dict[str, EvidenceChunk] = {}

        # Process vector hits
        for vc in v_res.chunks:
            cid = vc.chunk_id
            merged_chunks[cid] = EvidenceChunk(
                chunk_id=vc.chunk_id,
                document_id=vc.document_id,
                document_title=vc.document_title,
                document_version=vc.document_version,
                section_path=vc.section_path,
                page=vc.page,
                source_text=vc.source_text,
                score=vc.score,
                retrieved_by=["VECTOR"],
            )

        # Process graph provenance chunks
        for gc in g_res.provenance_chunks:
            cid = gc.chunk_id
            if cid in merged_chunks:
                if "GRAPH" not in merged_chunks[cid].retrieved_by:
                    merged_chunks[cid].retrieved_by.append("GRAPH")
            else:
                merged_chunks[cid] = EvidenceChunk(
                    chunk_id=gc.chunk_id,
                    document_id=gc.document_id,
                    document_title=gc.document_title,
                    document_version=gc.document_version,
                    section_path=gc.section_path,
                    page=gc.page,
                    source_text=gc.source_text,
                    score=gc.score,
                    retrieved_by=["GRAPH"],
                )

        # Calculate transparent hybrid scoring
        weights = getattr(self.config, "retrieval_hybrid_weights", {
            "vector": 0.4, "entity": 0.2, "graph": 0.2, "provenance": 0.2
        })
        matched_entity_names = {e.canonical_name.lower() for e in g_res.matched_entities}
        matched_entity_names.update(a.lower() for e in g_res.matched_entities for a in e.aliases)

        evidence_list: list[EvidenceChunk] = []

        for cid, chunk in merged_chunks.items():
            # 1. vector score
            v_score = chunk.score if "VECTOR" in chunk.retrieved_by else 0.0

            # 2. entity score
            st_lower = chunk.source_text.lower()
            ent_score = 1.0 if any(en in st_lower for en in matched_entity_names) else (0.5 if matched_entity_names else 0.0)

            # 3. graph score
            g_score = 1.0 if "GRAPH" in chunk.retrieved_by else 0.0

            # 4. provenance score
            p_score = 1.0 if (chunk.source_text and chunk.document_id) else 0.5

            raw_hybrid_score = (
                weights.get("vector", 0.4) * v_score +
                weights.get("entity", 0.2) * ent_score +
                weights.get("graph", 0.2) * g_score +
                weights.get("provenance", 0.2) * p_score
            )

            # Version boost for active document versions in non-historical queries
            doc = self.store.get_document(chunk.document_id) if chunk.document_id else None
            doc_status = getattr(doc, "status", "active") if doc else "active"
            if not is_historical and doc_status == "active":
                raw_hybrid_score *= getattr(self.config, "retrieval_active_version_boost", 1.15)

            chunk.score = round(raw_hybrid_score, 4)
            chunk.scoring_breakdown = {
                "vector": round(v_score, 4),
                "entity": round(ent_score, 4),
                "graph": round(g_score, 4),
                "provenance": round(p_score, 4),
            }
            evidence_list.append(chunk)

        evidence_list.sort(key=lambda c: c.score, reverse=True)

        return HybridRetrievalResult(
            query=query,
            top_k=top_k,
            depth=depth,
            evidence=evidence_list[:top_k],
            matched_entities=g_res.matched_entities,
            matched_relationships=g_res.relationships,
            scores=weights,
        )

    def _doc_title(self, node_id: str) -> str:
        d = self.store.get_document(node_id)
        return d.title if d is not None else node_id[:12]

    def format_for_llm(self, context: dict) -> str:
        """Render hybrid context as an LLM prompt block with citations."""
        lines = [f"# Context for query: {context['query']}", ""]
        lines.append("## Knowledge-graph facts (subject —REL→ object)")
        for t in context["relationships"]:
            cit = t.get("citation") or {}
            lines.append(
                f"- {t['source']} —{t['rel']}→ {t['target']} "
                f"[{t['status']}, conf {t['confidence']:.2f}"
                + (f", doc {cit.get('document', '?')[:8]} §{cit.get('section')}"
                   if cit else "") + "]")
        lines.append("")
        lines.append("## Source chunks")
        for c in context["chunks"]:
            lines.append(
                f"- ({c['score']:.2f}) §{c.get('section_path', '?')} :: "
                f"{c['text'][:400].replace(chr(10), ' ')}")
        return "\n".join(lines)
