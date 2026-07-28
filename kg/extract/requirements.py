"""Requirement extraction — generic.

Detects requirement IDs (configurable patterns), modal verbs (shall/must/
should/may), and requirement rows in matrices. Works for any document;
below-ID documents in requirement-type genres still yield anonymous
requirement candidates with lower confidence.
"""
from __future__ import annotations

import re
from typing import Optional

from ..config import PipelineConfig
from ..models import CandidateEntity, ChunkRecord, DocumentNode, Provenance

# generic requirement-id shapes (extend in config if a project differs).
# supports multi-segment ids like PREFIX-FAMILY-0001 and simple ABC-123.
REQ_ID_PATTERNS = [
    re.compile(r"\b(?P<rid>[A-Z]{2,8}(?:-[A-Z]{1,12}){0,2}-\d{2,6}(?:\.\d+)?)\b"),
    re.compile(r"\b(?P<rid>[A-Z]{2,8}_\d{2,6})\b"),
]

_MODALS = [
    (re.compile(r"\bshall\b", re.I), "mandatory"),
    (re.compile(r"\bmust\b", re.I), "mandatory"),
    (re.compile(r"\bshould\b", re.I), "recommended"),
    (re.compile(r"\bmay\b|\bcan\b", re.I), "optional"),
    (re.compile(r"\bwill\b", re.I), "declared"),
]

_SENT_SPLIT = re.compile(r"(?<=[.;:!?])\s+|\n")

_KEY_COLS = {"requirement", "requirement id", "req id", "id"}
_TEXT_COLS = {"description", "requirement text", "requirement", "title", "text"}


class RequirementExtractor:
    def __init__(self, config: PipelineConfig):
        self.config = config

    def extract(
        self, chunks: list[ChunkRecord], doc: DocumentNode
    ) -> tuple[list[CandidateEntity], set[str]]:
        reqs: dict[str, CandidateEntity] = {}
        anon_n = 0
        for ch in chunks:
            prov = Provenance(
                source_document_id=doc.id, document_version=doc.version,
                section_path=ch.section_path, page=ch.page, chunk_id=ch.id,
                source_text=ch.text[: self.config.evidence_snippet_chars])
            if ch.kind == "table_row":
                for cand in self._from_table(ch, prov):
                    reqs.setdefault(cand.properties["req_key"], cand)
                continue
            text = ch.text
            hits: list[tuple[re.Match, str]] = []
            for rx in REQ_ID_PATTERNS:
                hits.extend((m, m.group("rid")) for m in rx.finditer(text))
            for m, rid in hits:
                sent = self._sentence_with(text, m.start())
                modal = self._modal(sent)
                if modal is None and len(sent) < 25:
                    # bare id mention (heading/listing) — still register,
                    # but with lower confidence and no modal
                    modal = None
                key = rid.upper().replace("_", "-")
                if key in reqs:
                    continue
                reqs[key] = CandidateEntity(
                    name=rid, proposed_type="Requirement",
                    description=self._clean_desc(sent),
                    confidence=0.85 if modal else 0.6,
                    provenance=prov.model_copy(update={
                        "extraction_method": "rule:req-id",
                        "source_text": sent[: self.config.evidence_snippet_chars]}),
                    properties={"req_key": key, "modal": modal,
                                "requirement_text": sent.strip()[:500]})
            # anonymous 'shall' sentences in requirement-flavoured docs
            if doc.doc_type in {"Requirements Specification"}:
                for sent in _SENT_SPLIT.split(text):
                    modal = self._modal(sent)
                    if modal is None or len(sent.strip()) < 25:
                        continue
                    if any(rx.search(sent) for rx in REQ_ID_PATTERNS):
                        continue  # already covered by its id
                    anon_n += 1
                    key = f"ANON-{doc.checksum[:6]}-{anon_n:03d}"
                    reqs.setdefault(key, CandidateEntity(
                        name=f"anonymous requirement {anon_n}",
                        proposed_type="Requirement",
                        description=self._clean_desc(sent),
                        confidence=0.55,
                        provenance=prov.model_copy(update={
                            "extraction_method": "rule:modal-verb",
                            "source_text": sent[: self.config.evidence_snippet_chars]}),
                        properties={"req_key": key, "modal": modal,
                                    "anonymous": True,
                                    "requirement_text": sent.strip()[:500]}))
        return list(reqs.values()), set(reqs.keys())

    # ------------------------------------------------------------------ #
    def _from_table(self, ch: ChunkRecord, prov: Provenance):
        header = [h.lower().strip() for h in ch.metadata.get("header", [])]
        if not header or not (_KEY_COLS & set(header)):
            return
        key_idx = next(i for i, h in enumerate(header) if h in _KEY_COLS)
        text_idx = next((i for i, h in enumerate(header) if h in _TEXT_COLS),
                        None)
        for line in ch.text.splitlines():
            if line.startswith("[table"):
                continue
            cells = [c.strip() for c in line.split(" | ")]
            if len(cells) <= key_idx:
                continue
            rid = cells[key_idx]
            if not rid or len(rid) > 40:
                continue
            key = rid.upper().replace("_", "-")
            text = ""
            if text_idx is not None and text_idx != key_idx and len(cells) > text_idx:
                text = cells[text_idx]
            modal = self._modal(text) if text else None
            yield CandidateEntity(
                name=rid, proposed_type="Requirement",
                description=self._clean_desc(text or rid),
                confidence=0.85,
                provenance=prov.model_copy(update={
                    "extraction_method": "table:requirement-row",
                    "source_text": line[: self.config.evidence_snippet_chars]}),
                properties={"req_key": key, "modal": modal,
                            "requirement_text": text[:500],
                            "row": {h: c for h, c in zip(header, cells)}})

    # ------------------------------------------------------------------ #
    @staticmethod
    def _sentence_with(text: str, pos: int) -> str:
        start = max(text.rfind(x, 0, pos) for x in (".", "\n", ";", ":", "!", "?"))
        start = 0 if start < 0 else start + 1
        end = len(text)
        for x in (".\n", "; ", "\n"):
            j = text.find(x, pos)
            if j >= 0:
                end = min(end, j + len(x))
        return text[start:end].strip()

    @staticmethod
    def _modal(sent: str) -> Optional[str]:
        for rx, label in _MODALS:
            if rx.search(sent):
                return label
        return None

    @staticmethod
    def _clean_desc(text: str) -> str:
        return re.sub(r"\s+", " ", text).strip()[:200]
