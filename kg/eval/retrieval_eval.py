"""Retrieval evaluation framework: metrics (Recall@K, MRR, Hit Rate), failure classification,
and comparative evaluation across VECTOR, GRAPH, and HYBRID modes.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional, Literal

from ..models import GraphEntity
from ..pipeline import IngestionPipeline


class RetrievalEvaluator:
    def __init__(self, pipeline: IngestionPipeline):
        self.pipeline = pipeline

    def evaluate_mode(self, query_spec: dict, mode: Literal["VECTOR", "GRAPH", "HYBRID"],
                      top_k: int = 5, depth: int = 2) -> dict:
        q_id = query_spec["query_id"]
        q_text = query_spec["question"]
        q_type = query_spec.get("query_type", "FACTUAL")
        exp_ents = [e.lower() for e in query_spec.get("expected_entities", [])]
        exp_docs = [d.lower() for d in query_spec.get("expected_documents", [])]
        exp_rels = query_spec.get("expected_relationships", [])
        is_historical = (q_type == "VERSION_HISTORY" or "changed" in q_text.lower() or "revision" in q_text.lower())

        if mode == "VECTOR":
            res = self.pipeline.vector.retrieve_vector(
                q_text, top_k=max(top_k, 10), store=self.pipeline.store, is_historical=is_historical
            )
            ret_chunks = res.chunks
            ret_docs = [c.document_id.lower() for c in ret_chunks]

            # Vector entity extraction from retrieved text
            ret_ents = []
            for c in ret_chunks:
                for exp in exp_ents:
                    if exp in c.source_text.lower() and exp not in ret_ents:
                        ret_ents.append(exp)

            ret_rels = []

        elif mode == "GRAPH":
            res = self.pipeline.gq.retrieve_graph(
                q_text, depth=depth, top_k=max(top_k, 10), is_historical=is_historical
            )
            ret_chunks = res.provenance_chunks
            ret_docs = [d.lower() for d in res.source_documents]
            ret_ents = [m.canonical_name.lower() for m in res.matched_entities + res.neighboring_entities]
            ret_ents.extend(a.lower() for m in res.matched_entities + res.neighboring_entities for a in m.aliases)
            ret_rels = [(r.source_name, r.relationship, r.target_name) for r in res.relationships]

        else:  # HYBRID
            res = self.pipeline.hr.retrieve_hybrid(
                q_text, top_k=max(top_k, 10), depth=depth, is_historical=is_historical
            )
            ret_chunks = res.evidence
            ret_docs = [c.document_id.lower() for c in ret_chunks]
            ret_ents = [m.canonical_name.lower() for m in res.matched_entities]
            for c in ret_chunks:
                for exp in exp_ents:
                    if exp in c.source_text.lower() and exp not in ret_ents:
                        ret_ents.append(exp)
            ret_rels = [(r.source_name, r.relationship, r.target_name) for r in res.matched_relationships]

        # Calculate metrics for K=1, 3, 5, 10
        metrics = {}
        for k in [1, 3, 5, 10]:
            k_chunks = ret_chunks[:k]
            k_docs = ret_docs[:k]
            k_ents = ret_ents[:k * 2]

            # Entity Recall@K
            ent_hit = sum(1 for e in exp_ents if any(e in re for re in k_ents))
            ent_recall = round(ent_hit / len(exp_ents), 4) if exp_ents else 1.0

            # Document Recall@K
            doc_hit = sum(1 for d in exp_docs if d in k_docs)
            doc_recall = round(doc_hit / len(exp_docs), 4) if exp_docs else 1.0

            # Combined Recall@K
            total_exp = len(exp_ents) + len(exp_docs)
            total_found = (ent_hit if exp_ents else 0) + (doc_hit if exp_docs else 0)
            overall_recall = round(total_found / total_exp, 4) if total_exp > 0 else 1.0

            metrics[f"Recall@{k}"] = overall_recall
            metrics[f"Entity_Recall@{k}"] = ent_recall
            metrics[f"Document_Recall@{k}"] = doc_recall

        # Hit Rate & MRR
        first_hit_rank = None
        for idx, c in enumerate(ret_chunks, 1):
            c_doc = c.document_id.lower()
            c_text = c.source_text.lower()
            if (exp_docs and c_doc in exp_docs) or (exp_ents and any(e in c_text for e in exp_ents)):
                first_hit_rank = idx
                break

        metrics["Hit_Rate"] = 1.0 if first_hit_rank is not None else 0.0
        metrics["MRR"] = round(1.0 / first_hit_rank, 4) if first_hit_rank is not None else 0.0

        # Failure Taxonomy
        failure_category = None
        if metrics["Recall@5"] < 1.0:
            failure_category = self._classify_failure(
                mode=mode, query_spec=query_spec,
                ret_ents=ret_ents, ret_docs=ret_docs, ret_rels=ret_rels,
                ret_chunks=ret_chunks
            )

        return {
            "query_id": q_id,
            "question": q_text,
            "query_type": q_type,
            "mode": mode,
            "metrics": metrics,
            "failure_category": failure_category,
            "retrieved_chunks_count": len(ret_chunks),
            "retrieved_entities_count": len(ret_ents),
        }

    def _classify_failure(self, mode: str, query_spec: dict, ret_ents: list[str],
                          ret_docs: list[str], ret_rels: list[dict], ret_chunks: list) -> str:
        exp_ents = [e.lower() for e in query_spec.get("expected_entities", [])]
        exp_docs = [d.lower() for d in query_spec.get("expected_documents", [])]
        q_type = query_spec.get("query_type", "FACTUAL")

        if exp_ents and not any(e in ret_ents for e in exp_ents):
            if mode == "GRAPH":
                return "ENTITY_LINKING_FAILURE"
            if mode == "VECTOR":
                return "VECTOR_MISS"

        if exp_docs and not any(d in ret_docs for d in exp_docs):
            if mode == "VECTOR":
                return "VECTOR_MISS"
            if mode == "GRAPH":
                return "GRAPH_MISS"

        if q_type == "VERSION_HISTORY":
            return "VERSION_FAILURE"

        if any(d in ret_docs[5:] for d in exp_docs) or any(e in ret_ents[10:] for e in exp_ents):
            return "RANKING_FAILURE"

        return "GRAPH_MISS" if mode == "GRAPH" else "OTHER"

    def evaluate_queries(self, queries_file: str | Path, top_k: int = 5) -> dict:
        data = json.load(open(queries_file))
        queries = data.get("queries", [])

        results_by_mode = {"VECTOR": [], "GRAPH": [], "HYBRID": []}

        for q in queries:
            for mode in ["VECTOR", "GRAPH", "HYBRID"]:
                res = self.evaluate_mode(q, mode=mode, top_k=top_k)
                results_by_mode[mode].append(res)

        summary = {}
        for mode, res_list in results_by_mode.items():
            num_q = len(res_list)
            summary[mode] = {
                "Recall@1": round(sum(r["metrics"]["Recall@1"] for r in res_list) / num_q, 4),
                "Recall@3": round(sum(r["metrics"]["Recall@3"] for r in res_list) / num_q, 4),
                "Recall@5": round(sum(r["metrics"]["Recall@5"] for r in res_list) / num_q, 4),
                "Recall@10": round(sum(r["metrics"]["Recall@10"] for r in res_list) / num_q, 4),
                "MRR": round(sum(r["metrics"]["MRR"] for r in res_list) / num_q, 4),
                "Hit_Rate": round(sum(r["metrics"]["Hit_Rate"] for r in res_list) / num_q, 4),
                "Entity_Recall@5": round(sum(r["metrics"]["Entity_Recall@5"] for r in res_list) / num_q, 4),
                "Document_Recall@5": round(sum(r["metrics"]["Document_Recall@5"] for r in res_list) / num_q, 4),
            }

        comparison_table = []
        for i, q in enumerate(queries):
            v_res = results_by_mode["VECTOR"][i]
            g_res = results_by_mode["GRAPH"][i]
            h_res = results_by_mode["HYBRID"][i]
            comparison_table.append({
                "query_id": q["query_id"],
                "question": q["question"],
                "query_type": q["query_type"],
                "vector_r5": v_res["metrics"]["Recall@5"],
                "graph_r5": g_res["metrics"]["Recall@5"],
                "hybrid_r5": h_res["metrics"]["Recall@5"],
                "hybrid_mrr": h_res["metrics"]["MRR"],
                "hybrid_failure": h_res["failure_category"],
            })

        failures = [
            {
                "query_id": r["query_id"],
                "question": r["question"],
                "mode": r["mode"],
                "failure_category": r["failure_category"],
            }
            for mode_res in results_by_mode.values()
            for r in mode_res if r["failure_category"] is not None
        ]

        return {
            "summary": summary,
            "comparison_table": comparison_table,
            "failures": failures,
            "total_queries": len(queries),
        }
