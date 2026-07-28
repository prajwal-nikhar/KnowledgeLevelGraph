"""Meta-test: the pipeline source must contain ZERO product/project/platform
vocabulary. Product names may only exist in tests/ and examples/ (per the
generalization requirement)."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KG_DIR = ROOT / "kg"

FORBIDDEN = [
    "CR120", "NGC Low", "STM32", "EEPROM", "EMS",
    "Controller Mode", "Remote Mode", "Acme Robotics",
    "TMP117", "SHT45", "AQM-2", "HC-1", "CX100", "CY200", "M24C64",
    "REQ-HC", "REQ-AQM", "TC45", "TC47",
]


def _sources():
    return [p for p in KG_DIR.rglob("*.py")]


def _contains(token: str, text: str) -> bool:
    """Whole-word, case-sensitive-ish detection (avoid substring noise like
    'ems' inside 'systems')."""
    return re.search(rf"(?<![\w]){re.escape(token)}(?![\w])", text) is not None


def test_kg_sources_are_product_agnostic():
    offenders = []
    for path in _sources():
        text = path.read_text(encoding="utf-8")
        for token in FORBIDDEN:
            if _contains(token, text):
                offenders.append(f"{path.relative_to(ROOT)}: {token}")
    assert not offenders, "product-specific tokens in kg/:\n" + "\n".join(offenders)


def test_no_product_tokens_in_docs_either():
    for path in (ROOT / "docs").rglob("*.md"):
        text = path.read_text(encoding="utf-8")
        for token in FORBIDDEN[:9]:
            assert not _contains(token, text), f"{token} leaked into {path}"
