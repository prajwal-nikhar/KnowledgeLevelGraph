"""Vector index for chunks.

Default: local TF-IDF embeddings (offline). Plug any dense embedding model
by implementing EmbeddingProvider — the retrieval path is unchanged.
The index rebuilds lazily from the graph store when dirty; chunks are the
same nodes used for provenance, so hits map back to graph entities.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Optional

from ..models import ChunkRecord


class EmbeddingProvider(ABC):
    @abstractmethod
    def embed(self, texts: list[str]) -> list[list[float]]: ...


class TfidfEmbeddingProvider:
    """Deterministic local baseline (word 1-2 grams + char 3-5 grams)."""

    def __init__(self):
        from sklearn.feature_extraction.text import TfidfVectorizer
        self._vec = TfidfVectorizer(
            lowercase=True, ngram_range=(1, 2), sublinear_tf=True,
            token_pattern=r"(?u)\b[\w\-]{2,}\b", max_features=60000)
        self._fitted = False

    def fit(self, texts: list[str]) -> None:
        self._vec.fit(texts or [""])
        self._fitted = True

    def transform(self, texts: list[str]):
        if not self._fitted:
            raise RuntimeError("provider not fitted")
        return self._vec.transform(texts)


class VectorIndex:
    def __init__(self, provider: Optional[TfidfEmbeddingProvider] = None):
        self.provider = provider or TfidfEmbeddingProvider()
        self._ids: list[str] = []
        self._meta: dict[str, dict] = {}
        self._matrix = None
        self._dirty = True

    # ------------------------------------------------------------------ #
    def add_chunks(self, chunks: list[ChunkRecord]) -> None:
        for c in chunks:
            if c.id not in self._meta:
                self._ids.append(c.id)
            self._meta[c.id] = {
                "document_id": c.document_id, "section_path": c.section_path,
                "kind": c.kind, "page": c.page, "text": c.text,
            }
        self._dirty = True

    def rebuild_from(self, chunk_iter) -> None:
        self._ids, self._meta = [], {}
        self.add_chunks(list(chunk_iter))

    # ------------------------------------------------------------------ #
    def search(self, query: str, k: int = 8) -> list[dict]:
        if self._dirty:
            self._rebuild()
        if self._matrix is None or not self._ids:
            return []
        from sklearn.metrics.pairwise import cosine_similarity
        q = self.provider.transform([query])
        sims = cosine_similarity(q, self._matrix)[0]
        top = sims.argsort()[::-1][:k]
        out = []
        for i in top:
            if sims[i] <= 0:
                continue
            meta = dict(self._meta[self._ids[i]])
            meta["chunk_id"] = self._ids[i]
            meta["score"] = round(float(sims[i]), 4)
            out.append(meta)
        return out

    def retrieve_vector(self, query: str, top_k: int = 5, store=None,
                        is_historical: bool = False) -> VectorRetrievalResult:
        from .retrieval_models import EvidenceChunk, VectorRetrievalResult

        hits = self.search(query, k=top_k * 2)
        chunks: list[EvidenceChunk] = []

        for h in hits:
            doc_id = h.get("document_id", "")
            doc_title = None
            doc_ver = None
            doc_status = "active"

            if store is not None:
                d = store.get_document(doc_id)
                if d is not None:
                    doc_title = d.title
                    doc_ver = d.version
                    doc_status = getattr(d, "status", "active")

            score = float(h.get("score", 0.0))
            # Version awareness adjustment for non-historical queries
            if not is_historical and doc_status == "superseded":
                score = round(score * 0.85, 4)

            chunks.append(EvidenceChunk(
                chunk_id=h["chunk_id"],
                document_id=doc_id,
                document_title=doc_title or doc_id,
                document_version=doc_ver,
                section_path=h.get("section_path"),
                page=h.get("page"),
                source_text=h.get("text", ""),
                score=score,
                retrieved_by=["VECTOR"],
            ))

        chunks.sort(key=lambda c: c.score, reverse=True)
        return VectorRetrievalResult(
            query=query,
            top_k=top_k,
            chunks=chunks[:top_k],
        )

    def _rebuild(self) -> None:
        if not self._ids:
            self._matrix = None
            self._dirty = False
            return
        texts = [self._meta[i]["text"] for i in self._ids]
        self.provider.fit(texts)
        self._matrix = self.provider.transform(texts)
        self._dirty = False

    def __len__(self) -> int:
        return len(self._ids)
