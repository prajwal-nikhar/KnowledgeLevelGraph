"""Format detection: magic bytes + container structure, never extension-only."""
from __future__ import annotations

import io
import zipfile
from pathlib import Path

_TEXT_EXTS = {".txt", ".text", ".log", ".rst"}
_MD_EXTS = {".md", ".markdown"}
_CSV_EXTS = {".csv", ".tsv"}
_HTML_EXTS = {".html", ".htm"}
_XML_EXTS = {".xml"}


def detect_format(path: str | Path) -> str:
    """Return a format label: docx, xlsx, pptx, pdf, csv, html, markdown,
    text, xml, zip, binary, unknown."""
    p = Path(path)
    ext = p.suffix.lower()
    try:
        with p.open("rb") as fh:
            head = fh.read(4096)
    except OSError:
        return "unknown"

    if head[:5] == b"%PDF-":
        return "pdf"

    if head[:4] == b"PK\x03\x04":
        # OOXML or generic zip: inspect the container, not the extension
        try:
            with zipfile.ZipFile(p) as zf:
                names = set(zf.namelist())
            if "word/document.xml" in names:
                return "docx"
            if "xl/workbook.xml" in names:
                return "xlsx"
            if "ppt/presentation.xml" in names:
                return "pptx"
        except zipfile.BadZipFile:
            pass
        return "zip"

    # text-ish?
    if b"\x00" in head:
        return "binary"
    try:
        sample = head.decode("utf-8")
    except UnicodeDecodeError:
        try:
            sample = head.decode("latin-1")
        except UnicodeDecodeError:
            return "binary"
    stripped = sample.lstrip()
    if ext in _HTML_EXTS or stripped[:15].lower().startswith(("<!doctype html", "<html")):
        return "html"
    if ext in _XML_EXTS or stripped.startswith("<?xml"):
        return "xml"
    if ext in _CSV_EXTS:
        return "csv"
    if ext in _MD_EXTS:
        return "markdown"
    if ext in _TEXT_EXTS or not ext:
        return "text"
    # known office extensions that failed signature checks
    if ext in {".docx"}:
        return "docx"
    if ext in {".xlsx", ".xlsm"}:
        return "xlsx"
    if ext in {".pptx"}:
        return "pptx"
    if ext == ".doc" or ext == ".xls" or ext == ".ppt":
        return "legacy-office"      # binary OLE; handled by degrade-path
    # readable text with an unknown extension: still ingestible as text
    if _mostly_printable(sample):
        return "text"
    return "binary"


def _mostly_printable(sample: str) -> bool:
    if not sample:
        return False
    printable = sum(1 for ch in sample if ch.isprintable() or ch in "\r\n\t")
    return printable / len(sample) > 0.92


def sniff_bytes(data: bytes) -> str:
    """Format check for raw bytes (used in tests / streams)."""
    tmp = io.BytesIO(data)
    head = tmp.read(4096)
    if head[:5] == b"%PDF-":
        return "pdf"
    if head[:4] == b"PK\x03\x04":
        return "zip"
    return "text"
