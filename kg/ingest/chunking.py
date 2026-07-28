"""Section-aware, table-aware chunking.

Chunks are the units of provenance (chunk_id) and of vector indexing.
Stable ids make re-ingestion idempotent.
"""
from __future__ import annotations

from .adapters import Block
from .structure import StructureResult
from ..models import ChunkRecord, SectionNode, stable_id

_TABLE_ROW_CAP = 40      # rows per table-chunk (header context repeated)


def chunk_document(
    doc_id: str,
    structure: StructureResult,
    max_chars: int = 1800,
) -> tuple[list[SectionNode], list[ChunkRecord]]:
    sections: list[SectionNode] = []
    chunks: list[ChunkRecord] = []

    for sec in structure.sections:
        sec_id = stable_id(doc_id, sec.path)
        sections.append(SectionNode(
            id=sec_id, document_id=doc_id, number=sec.number, title=sec.title,
            path=sec.path, level=sec.level, order=sec.order,
            page_start=sec.page_start))

        buf: list[str] = []
        buf_pages: list[int | None] = []

        def flush() -> None:
            text = "\n".join(buf).strip()
            if not text:
                buf.clear()
                return
            cid = stable_id(doc_id, sec_id, str(len(chunks)))
            page = next((p for p in buf_pages if p), None)
            chunks.append(ChunkRecord(
                id=cid, document_id=doc_id, section_id=sec_id,
                section_path=sec.path, index=len(chunks), kind="text",
                text=text, page=page))
            buf.clear()
            buf_pages.clear()

        for b in sec.blocks:
            if b.kind == "table":
                flush()
                _table_chunks(doc_id, sec_id, sec.path, b, chunks)
            else:
                projected = sum(len(x) + 1 for x in buf) + len(b.text) + 1
                if buf and projected > max_chars:
                    flush()
                buf.append(b.text)
                buf_pages.append(b.page)
        flush()

    return sections, chunks


def _table_chunks(doc_id: str, sec_id: str, sec_path: str,
                  block: Block, chunks: list[ChunkRecord]) -> None:
    rows = block.table
    if not rows:
        return
    header, body = rows[0], rows[1:]
    header_txt = " | ".join(c for c in header if c)
    for start in range(0, len(body), _TABLE_ROW_CAP):
        part = body[start:start + _TABLE_ROW_CAP]
        lines = [f"[table header] {header_txt}" if header_txt else "[table]"]
        for row in part:
            lines.append(" | ".join(c for c in row))
        text = "\n".join(lines)
        cid = stable_id(doc_id, sec_id, str(len(chunks)))
        chunks.append(ChunkRecord(
            id=cid, document_id=doc_id, section_id=sec_id,
            section_path=sec_path, index=len(chunks), kind="table_row",
            text=text, page=block.page,
            metadata={"header": header, "row_range": [start, start + len(part) - 1]}))
    if not body:  # header-only table
        cid = stable_id(doc_id, sec_id, str(len(chunks)))
        chunks.append(ChunkRecord(
            id=cid, document_id=doc_id, section_id=sec_id,
            section_path=sec_path, index=len(chunks), kind="table_row",
            text=f"[table header] {header_txt}", page=block.page,
            metadata={"header": header, "row_range": [0, 0]}))
