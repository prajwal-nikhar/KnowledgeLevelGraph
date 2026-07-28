"""Name normalization + part-number signature utilities (vendor-agnostic)."""
from __future__ import annotations

import re

_PUNCT = re.compile(r"[^\w\s/+\-]")
_WS = re.compile(r"\s+")
_PN_RE = re.compile(r"\b[A-Z]{2,}[A-Z0-9]*\d{1,}[A-Z0-9]*(?:-[A-Z0-9]{1,6}){0,2}\b")
_STEM_RE = re.compile(r"^([A-Z]+\d+)")
_SUBTOK = re.compile(r"[A-Za-z]+|\d+")
_STRUCT_ID_RE = re.compile(
    r"\b(?:[A-Z]{2,10}(?:[-_]?\d{1,6})+|[A-Z]{2,}\d+[A-Z0-9]*(?:-[A-Z0-9.]+)*)\b"
)
_STD_ID_RE = re.compile(
    r"\b(?:EN|ISO|IEC|IEEE|DIN|UL|ASTM|SAE|DO)[ \-]?\d{3,6}(?:[-.:]\d+)*\b", re.I
)


def normalize_name(name: str) -> str:
    """Canonical comparison key: case/punctuation/plural-insensitive."""
    s = name.strip().lower()
    # Normalize unicode superscript/subscript digits: I²C -> i2c
    s = s.translate(str.maketrans("²³¹⁰⁴⁵⁶⁷⁸⁹", "2310456789"))
    s = _PUNCT.sub(" ", s)
    s = s.replace("-", " ").replace("_", " ").replace("/", " ")
    s = _WS.sub(" ", s).strip()
    # naive singular for the last word only (safer than stemming everything)
    words = s.split(" ")
    if words and len(words[-1]) > 3 and words[-1].endswith("s") \
            and not words[-1].endswith("ss"):
        words[-1] = words[-1][:-1]
    return " ".join(words)


def tight_normalize_name(name: str) -> str:
    """Extra whitespace/space-insensitive key for safe alias matching, e.g.
    'Alpha Power Controller' -> 'alphapowercontroller'."""
    return normalize_name(name).replace(" ", "")


def extract_structured_ids(name: str) -> set[str]:
    """Extract formal engineering structured identifiers (Requirement IDs,
    Part Numbers, Standard Numbers, Test Case IDs)."""
    ids = set()
    up = name.upper()
    for m in _STRUCT_ID_RE.finditer(up):
        ids.add(m.group(0).replace("_", "-"))
    for m in _STD_ID_RE.finditer(up):
        ids.add(re.sub(r"\s+", " ", m.group(0)))
    return ids


def name_tokens(name: str) -> set[str]:
    return {t for t in re.split(r"[^A-Za-z0-9]+", name.lower()) if t}


def alnum_subtokens(name: str) -> set[str]:
    """Split mixed tokens into alpha/digit runs: 'AB12C3' -> {ab, 12, c, 3}."""
    out: set[str] = set()
    for tok in name_tokens(name):
        out.update(t.lower() for t in _SUBTOK.findall(tok) if len(t) >= 2)
    return out


def part_numbers(text: str) -> set[str]:
    return set(_PN_RE.findall(text))


def pn_stem(pn: str) -> str | None:
    """Letters+digits family stem of a part-number token, e.g.
    'AB12C34-TR' -> 'AB12'. Used for RELATED 'family' links, never merges."""
    m = _STEM_RE.match(pn.upper())
    return m.group(1) if m else None


def acronym_of(name: str) -> str | None:
    words = [w for w in re.split(r"[\s\-/]+", name.strip()) if w]
    if len(words) < 2:
        return None
    ac = "".join(w[0] for w in words if w[0].isalnum()).upper()
    return ac if 2 <= len(ac) <= 8 else None
