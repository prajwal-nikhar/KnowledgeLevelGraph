"""Structure extraction: block stream -> section tree.

Adapters emit explicit headings (docx styles, markdown '#', sheet names).
For formats without heading markup (pdf text, plain text), generic numbered
heading patterns ("3.2 Power Supply") are recognized. Everything else
accumulates under the current section (or a synthetic front-matter section).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from .adapters import Block, ParsedDocument

_NUMBERED_HEADING = re.compile(
    r"^(\d+(?:\.\d+){0,5})[.)]?\s{1,4}([A-Z0-9][^\n]{1,90})$")
_STANDALONE_NUM = re.compile(r"^(\d+(?:\.\d+){0,5})$")


@dataclass
class StructuredSection:
    number: Optional[str]
    title: str
    level: int
    path: str
    order: int
    page_start: Optional[int] = None
    blocks: list[Block] = field(default_factory=list)
    parent: Optional[str] = None   # path of parent section


@dataclass
class StructureResult:
    sections: list[StructuredSection]
    has_real_headings: bool


def _try_inline_heading(text: str) -> Optional[tuple[str, str]]:
    m = _NUMBERED_HEADING.match(text.strip())
    if m:
        return m.group(1), m.group(2).strip()
    return None


def build_structure(parsed: ParsedDocument) -> StructureResult:
    """Generic block->section assembly (no document-type assumptions)."""
    blocks = list(parsed.blocks)
    has_real_headings = any(b.kind == "heading" for b in blocks)

    # recognize numbered-heading paragraphs when the source had no real headings
    if not has_real_headings:
        upgraded: list[Block] = []
        i = 0
        while i < len(blocks):
            b = blocks[i]
            if b.kind == "paragraph":
                hit = _try_inline_heading(b.text)
                if hit:
                    num, title = hit
                    level = num.count(".") + 1
                    upgraded.append(Block("heading", f"{num} {title}", level=level,
                                          page=b.page))
                    i += 1
                    continue
                # "3.2" on its own line, title on next line
                if _STANDALONE_NUM.match(b.text.strip()) and i + 1 < len(blocks) \
                        and blocks[i + 1].kind == "paragraph":
                    num = b.text.strip()
                    title = blocks[i + 1].text.strip()[:90]
                    level = num.count(".") + 1
                    upgraded.append(Block("heading", f"{num} {title}", level=level,
                                          page=b.page))
                    i += 2
                    continue
            upgraded.append(b)
            i += 1
        blocks = upgraded

    sections: list[StructuredSection] = []
    stack: list[StructuredSection] = []

    def _path_for(num: Optional[str], title: str) -> str:
        parts = [s.path for s in stack]
        label = f"{num} {title}".strip() if num else (title or "Front Matter")
        return " / ".join(parts + [label]) if parts else label

    def attach(b: Block) -> None:
        if not sections:
            sections.append(StructuredSection(
                number=None, title="Front Matter", level=1,
                path="Front Matter", order=len(sections),
                page_start=b.page))
        sections[-1].blocks.append(b)

    for b in blocks:
        if b.kind == "heading":
            num, title = _split_heading(b.text)
            level = max(b.level, 1) or (num.count(".") + 1 if num else 1)
            while stack and stack[-1].level >= level:
                stack.pop()
            parent_path = stack[-1].path if stack else None
            sec = StructuredSection(
                number=num, title=title, level=level,
                path=_path_for(num, title), order=len(sections),
                page_start=b.page, parent=parent_path)
            sections.append(sec)
            stack.append(sec)
        else:
            attach(b)
    return StructureResult(sections=sections,
                           has_real_headings=has_real_headings or len(sections) > 1)


_HEAD_SPLIT = re.compile(r"^(\d+(?:\.\d+){0,5})[.)]?\s+(.*)$")


def _split_heading(text: str) -> tuple[Optional[str], str]:
    m = _HEAD_SPLIT.match(text.strip())
    if m:
        return m.group(1), m.group(2).strip()
    return None, text.strip()
