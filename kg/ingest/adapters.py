"""Document adapters: file format -> ParsedDocument (uniform block stream).

Adapters are pluggable: register a new DocumentAdapter to support a new
format. Unsupported/degraded formats still produce a ParsedDocument with
parse_status set — ingestion NEVER rejects a file.
"""
from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from .formats import detect_format


# --------------------------------------------------------------------------- #
# intermediate representation
# --------------------------------------------------------------------------- #


@dataclass
class Block:
    kind: str                       # heading | paragraph | list_item | table
    text: str = ""
    level: int = 0                  # heading level (0 = not a heading)
    page: Optional[int] = None
    table: list[list[str]] = field(default_factory=list)   # for kind=="table"


@dataclass
class ParsedDocument:
    path: str
    format: str
    title: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    blocks: list[Block] = field(default_factory=list)
    parse_status: str = "ok"        # ok | degraded | failed
    notes: list[str] = field(default_factory=list)

    @property
    def full_text(self) -> str:
        parts = []
        for b in self.blocks:
            if b.kind == "table":
                for row in b.table:
                    parts.append(" | ".join(c for c in row))
            elif b.text:
                parts.append(b.text)
        return "\n".join(parts)

    def guess_title(self) -> str:
        if self.title:
            return self.title
        for b in self.blocks:
            if b.kind == "heading" and b.text:
                return b.text.strip()
        stem = Path(self.path).stem
        return re.sub(r"[_\-]+", " ", stem).strip().title() or "Untitled"


class DocumentAdapter:
    """Base class for format adapters."""
    formats: tuple[str, ...] = ()

    def parse(self, path: Path) -> ParsedDocument:  # pragma: no cover
        raise NotImplementedError


# --------------------------------------------------------------------------- #
# docx
# --------------------------------------------------------------------------- #


class DocxAdapter(DocumentAdapter):
    formats = ("docx",)

    def parse(self, path: Path) -> ParsedDocument:
        try:
            from docx import Document  # lazy import
        except ImportError:
            return self._parse_xml_fallback(path)

        parsed = ParsedDocument(path=str(path), format="docx")
        try:
            doc = Document(str(path))
        except Exception as exc:  # corrupt/unsupported zip
            parsed.parse_status = "failed"
            parsed.notes.append(f"docx open failed: {exc}")
            return parsed

        core = doc.core_properties
        parsed.metadata = {
            "title": core.title or "", "author": core.author or "",
            "subject": core.subject or "", "revision": str(core.revision or ""),
            "created": str(core.created or ""), "modified": str(core.modified or ""),
            "keywords": core.keywords or "",
        }
        if core.title:
            parsed.title = core.title.strip()

        for item in doc.iter_inner_content():
            cls = item.__class__.__name__
            if cls == "Paragraph":
                text = item.text.strip()
                if not text:
                    continue
                style = (item.style.name or "") if item.style is not None else ""
                m = re.match(r"Heading\s*(\d+)", style)
                if style.lower() == "title":
                    parsed.blocks.append(Block("heading", text, level=0))
                    if not parsed.title:
                        parsed.title = text
                elif m:
                    parsed.blocks.append(Block("heading", text, level=int(m.group(1))))
                elif style.startswith("List"):
                    parsed.blocks.append(Block("list_item", text))
                else:
                    parsed.blocks.append(Block("paragraph", text))
            elif cls == "Table":
                rows = [[cell.text.strip() for cell in row.cells] for row in item.rows]
                rows = [r for r in rows if any(r)]
                if rows:
                    parsed.blocks.append(Block("table", table=rows))
        # inline shapes/text boxes are ignored (non-flow content)
        return parsed

    def _parse_xml_fallback(self, path: Path) -> ParsedDocument:
        import zipfile
        import xml.etree.ElementTree as ET

        parsed = ParsedDocument(path=str(path), format="docx", parse_status="degraded")
        parsed.notes.append("python-docx not installed; parsed via built-in XML fallback")
        try:
            with zipfile.ZipFile(str(path)) as z:
                if "docProps/core.xml" in z.namelist():
                    try:
                        core_tree = ET.fromstring(z.read("docProps/core.xml"))
                        for child in core_tree:
                            tag = child.tag.split("}")[-1]
                            if tag == "title" and child.text:
                                parsed.title = child.text.strip()
                                parsed.metadata["title"] = child.text.strip()
                            elif child.text:
                                parsed.metadata[tag] = child.text.strip()
                    except Exception:
                        pass

                if "word/document.xml" in z.namelist():
                    doc_tree = ET.fromstring(z.read("word/document.xml"))
                    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
                    body = doc_tree.find("w:body", ns)
                    if body is not None:
                        for elem in body:
                            tag = elem.tag.split("}")[-1]
                            if tag == "p":
                                pStyle = elem.find(".//w:pStyle", ns)
                                style_val = pStyle.attrib.get("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}val", "") if pStyle is not None else ""
                                texts = [t.text for t in elem.findall(".//w:t", ns) if t.text]
                                text = "".join(texts).strip()
                                if not text:
                                    continue
                                m = re.match(r"Heading\s*(\d+)", style_val, re.I)
                                if style_val.lower() == "title":
                                    parsed.blocks.append(Block("heading", text, level=0))
                                    if not parsed.title:
                                        parsed.title = text
                                elif m:
                                    parsed.blocks.append(Block("heading", text, level=int(m.group(1))))
                                elif style_val.lower().startswith("list"):
                                    parsed.blocks.append(Block("list_item", text))
                                else:
                                    parsed.blocks.append(Block("paragraph", text))
                            elif tag == "tbl":
                                rows = []
                                for tr in elem.findall(".//w:tr", ns):
                                    row_cells = []
                                    for tc in tr.findall(".//w:tc", ns):
                                        cell_texts = [t.text for t in tc.findall(".//w:t", ns) if t.text]
                                        row_cells.append("".join(cell_texts).strip())
                                    if any(row_cells):
                                        rows.append(row_cells)
                                if rows:
                                    parsed.blocks.append(Block("table", table=rows))
        except Exception as exc:
            parsed.parse_status = "failed"
            parsed.notes.append(f"docx fallback open failed: {exc}")
        return parsed


# --------------------------------------------------------------------------- #
# xlsx / csv (tabular — requirements matrices, BOMs, datasheets tables)
# --------------------------------------------------------------------------- #


class XlsxAdapter(DocumentAdapter):
    formats = ("xlsx",)
    MAX_ROWS = 5000

    def parse(self, path: Path) -> ParsedDocument:
        parsed = ParsedDocument(path=str(path), format="xlsx")
        try:
            from openpyxl import load_workbook  # lazy import
        except ImportError:
            parsed.parse_status = "degraded"
            parsed.notes.append("openpyxl not installed")
            return parsed
        try:
            wb = load_workbook(str(path), read_only=True, data_only=True)
        except Exception as exc:
            parsed.parse_status = "failed"
            parsed.notes.append(f"xlsx open failed: {exc}")
            return parsed
        for ws in wb.worksheets:
            parsed.blocks.append(Block("heading", ws.title, level=1))
            rows: list[list[str]] = []
            for i, row in enumerate(ws.iter_rows(values_only=True)):
                if i >= self.MAX_ROWS:
                    parsed.notes.append(f"sheet '{ws.title}' truncated at {self.MAX_ROWS} rows")
                    break
                cells = ["" if c is None else str(c).strip() for c in row]
                if any(cells):
                    rows.append(cells)
            if rows:
                parsed.blocks.append(Block("table", table=rows))
        wb.close()
        return parsed


class CsvAdapter(DocumentAdapter):
    formats = ("csv",)
    MAX_ROWS = 5000

    def parse(self, path: Path) -> ParsedDocument:
        parsed = ParsedDocument(path=str(path), format="csv")
        # tolerate delimiters/encodings
        raw = None
        for enc in ("utf-8-sig", "utf-8", "latin-1"):
            try:
                raw = path.read_text(encoding=enc)
                break
            except UnicodeDecodeError:
                continue
        if raw is None:
            parsed.parse_status = "failed"
            parsed.notes.append("csv decode failed")
            return parsed
        sample = raw[:4096]
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel
        rows: list[list[str]] = []
        reader = csv.reader(raw.splitlines(), dialect)
        for i, row in enumerate(reader):
            if i >= self.MAX_ROWS:
                parsed.notes.append(f"truncated at {self.MAX_ROWS} rows")
                break
            cells = [c.strip() for c in row]
            if any(cells):
                rows.append(cells)
        if rows:
            parsed.blocks.append(Block("table", table=rows))
        return parsed


# --------------------------------------------------------------------------- #
# text / markdown
# --------------------------------------------------------------------------- #

_MD_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")


class TextAdapter(DocumentAdapter):
    formats = ("text", "markdown", "xml")

    def parse(self, path: Path) -> ParsedDocument:
        fmt = detect_format(path)
        parsed = ParsedDocument(path=str(path), format=fmt)
        raw = None
        for enc in ("utf-8", "utf-8-sig", "latin-1"):
            try:
                raw = path.read_text(encoding=enc)
                break
            except UnicodeDecodeError:
                continue
        if raw is None:
            parsed.parse_status = "failed"
            parsed.notes.append("text decode failed")
            return parsed

        buf: list[str] = []

        def flush() -> None:
            text = " ".join(x.strip() for x in buf).strip()
            buf.clear()
            if text:
                if text.startswith(("- ", "* ")):
                    parsed.blocks.append(Block("list_item", text[2:].strip()))
                else:
                    parsed.blocks.append(Block("paragraph", text))

        for line in raw.splitlines():
            m = _MD_HEADING.match(line)
            if m:
                flush()
                parsed.blocks.append(Block("heading", m.group(2).strip(), level=len(m.group(1))))
            elif not line.strip():
                flush()
            else:
                buf.append(line)
        flush()
        return parsed


# --------------------------------------------------------------------------- #
# html
# --------------------------------------------------------------------------- #


class HtmlAdapter(DocumentAdapter):
    formats = ("html",)

    def parse(self, path: Path) -> ParsedDocument:
        parsed = ParsedDocument(path=str(path), format="html")
        raw = path.read_text(encoding="utf-8", errors="replace")
        try:
            from bs4 import BeautifulSoup
        except ImportError:
            # ultra-light fallback: strip tags
            text = re.sub(r"<[^>]+>", "\n", raw)
            for chunk in re.split(r"\n\s*\n", text):
                chunk = chunk.strip()
                if chunk:
                    parsed.blocks.append(Block("paragraph", re.sub(r"\s+", " ", chunk)))
            parsed.parse_status = "degraded"
            parsed.notes.append("bs4 unavailable; tag-stripped fallback used")
            return parsed

        soup = BeautifulSoup(raw, "html.parser")
        if soup.title and soup.title.string:
            parsed.title = soup.title.string.strip()
        body = soup.body or soup
        for el in body.find_all(["h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "table"]):
            if el.name and el.name.startswith("h") and len(el.name) == 2:
                parsed.blocks.append(Block("heading", el.get_text(" ", strip=True),
                                           level=int(el.name[1])))
            elif el.name == "table":
                rows = []
                for tr in el.find_all("tr"):
                    cells = [c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])]
                    if any(cells):
                        rows.append(cells)
                if rows:
                    parsed.blocks.append(Block("table", table=rows))
            else:
                text = el.get_text(" ", strip=True)
                if text:
                    kind = "list_item" if el.name == "li" else "paragraph"
                    if not el.find_parent("table"):     # avoid duplicating table cells
                        parsed.blocks.append(Block(kind, text))
        return parsed


# --------------------------------------------------------------------------- #
# pdf (lazy: pypdf or pdfplumber; degrades gracefully when unavailable)
# --------------------------------------------------------------------------- #


class PdfAdapter(DocumentAdapter):
    formats = ("pdf",)

    def parse(self, path: Path) -> ParsedDocument:
        parsed = ParsedDocument(path=str(path), format="pdf")
        lib = None
        try:
            import pdfplumber  # type: ignore  # noqa: F401
            lib = "pdfplumber"
        except ImportError:
            try:
                import pypdf  # type: ignore  # noqa: F401
                lib = "pypdf"
            except ImportError:
                try:
                    import PyPDF2  # type: ignore  # noqa: F401
                    lib = "PyPDF2"
                except ImportError:
                    lib = None
        if lib is None:
            parsed.parse_status = "degraded"
            parsed.notes.append(
                "no pdf library available (install pypdf or pdfplumber); "
                "file registered with metadata only"
            )
            return parsed

        try:
            if lib == "pdfplumber":
                import pdfplumber
                with pdfplumber.open(str(path)) as pdf:
                    for i, page in enumerate(pdf.pages, start=1):
                        for para in (page.extract_text() or "").split("\n"):
                            para = para.strip()
                            if para:
                                parsed.blocks.append(Block("paragraph", para, page=i))
                        for tbl in page.extract_tables() or []:
                            rows = [[("" if c is None else str(c).strip()) for c in r]
                                    for r in tbl if r]
                            if rows:
                                parsed.blocks.append(Block("table", table=rows, page=i))
            else:
                reader_mod = __import__(lib)
                reader = reader_mod.PdfReader(str(path))
                meta = getattr(reader, "metadata", None) or {}
                parsed.metadata = {str(k).lstrip("/"): str(v) for k, v in meta.items()}
                if parsed.metadata.get("Title"):
                    parsed.title = parsed.metadata["Title"]
                for i, page in enumerate(reader.pages, start=1):
                    for para in (page.extract_text() or "").split("\n"):
                        para = para.strip()
                        if para:
                            parsed.blocks.append(Block("paragraph", para, page=i))
        except Exception as exc:
            parsed.parse_status = "degraded"
            parsed.notes.append(f"pdf parse error: {exc}")
        return parsed


# --------------------------------------------------------------------------- #
# pptx (lazy) + legacy fallback
# --------------------------------------------------------------------------- #


class PptxAdapter(DocumentAdapter):
    formats = ("pptx",)

    def parse(self, path: Path) -> ParsedDocument:
        parsed = ParsedDocument(path=str(path), format="pptx")
        try:
            from pptx import Presentation
        except ImportError:
            parsed.parse_status = "degraded"
            parsed.notes.append("python-pptx not installed")
            return parsed
        try:
            prs = Presentation(str(path))
        except Exception as exc:
            parsed.parse_status = "failed"
            parsed.notes.append(f"pptx open failed: {exc}")
            return parsed
        for i, slide in enumerate(prs.slides, start=1):
            for shape in slide.shapes:
                if shape.has_text_frame:
                    text = shape.text_frame.text.strip()
                    if text:
                        parsed.blocks.append(Block("paragraph", text, page=i))
                if getattr(shape, "has_table", False):
                    rows = [[c.text.strip() for c in row.cells]
                            for row in shape.table.rows]
                    if rows:
                        parsed.blocks.append(Block("table", table=rows, page=i))
        return parsed


class UnsupportedAdapter(DocumentAdapter):
    """Catch-all: never reject a file; register it with status."""
    formats = ("zip", "binary", "legacy-office", "unknown")

    def parse(self, path: Path) -> ParsedDocument:
        fmt = detect_format(path)
        parsed = ParsedDocument(path=str(path), format=fmt, parse_status="degraded")
        parsed.notes.append(
            f"no adapter for format '{fmt}'; file registered, content not extracted"
        )
        if fmt == "legacy-office":
            parsed.notes.append("convert legacy Office file to OOXML (.docx/.xlsx) for full parsing")
        return parsed


# --------------------------------------------------------------------------- #
# adapter registry
# --------------------------------------------------------------------------- #

_ADAPTERS: list[DocumentAdapter] = [
    DocxAdapter(), XlsxAdapter(), CsvAdapter(), TextAdapter(),
    HtmlAdapter(), PdfAdapter(), PptxAdapter(), UnsupportedAdapter(),
]


def register_adapter(adapter: DocumentAdapter) -> None:
    """Extension point: custom format support."""
    _ADAPTERS.insert(0, adapter)


def get_adapter(fmt: str) -> DocumentAdapter:
    for a in _ADAPTERS:
        if fmt in a.formats:
            return a
    return _ADAPTERS[-1]
