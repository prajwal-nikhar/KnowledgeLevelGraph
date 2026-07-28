"""Extensible document-type classifier + generic metadata extraction.

Rules are DATA (zones of weighted terms + optional format hints). Add or
override rules with DocumentClassifier.register_rule — no code changes.
Below the confidence threshold a document is classified "Unknown/Other"
(and still fully processed by the generic pipeline).

No product names anywhere: rules match document *genre* signals only.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from .adapters import ParsedDocument

# the known document types (classifier output labels)
KNOWN_DOC_TYPES = [
    "Requirements Specification",
    "Design Specification",
    "Architecture Document",
    "Software Specification",
    "Hardware Specification",
    "Test Specification",
    "Interface Specification",
    "User Manual",
    "Technical Manual",
    "Datasheet",
    "Research Document",
    "Project Documentation",
    "Meeting/Decision Document",
    "Requirement Matrix",
    "Unknown/Other",
]


@dataclass
class DocTypeRule:
    doc_type: str
    filename_terms: list[str] = field(default_factory=list)
    title_terms: list[str] = field(default_factory=list)
    content_terms: list[str] = field(default_factory=list)
    formats: Optional[set[str]] = None       # if set: only these formats
    strong_terms: list[str] = field(default_factory=list)  # title phrases w/ big weight


def _rules() -> list[DocTypeRule]:
    return [
        DocTypeRule(
            "Requirements Specification",
            filename_terms=["req", "spec", "hrs", "srs", "syrs", "prd"],
            title_terms=["requirements specification", "software requirements",
                         "hardware requirements", "system requirements",
                         "requirement specification"],
            content_terms=["shall", "requirement", "the system shall",
                           "shall be able", "must provide", "verification",
                           "traceability", "mandatory"],
            strong_terms=["requirements specification"],
        ),
        DocTypeRule(
            "Design Specification",
            filename_terms=["design", "hdd", "sdd", "dds", "des"],
            title_terms=["design specification", "detailed design",
                         "design description", "hardware design", "software design"],
            content_terms=["design", "implementation", "block diagram", "circuit",
                           "schematic", "layout", "architecture", "component selection",
                           "tolerance", "worst case"],
            strong_terms=["design specification", "design document"],
        ),
        DocTypeRule(
            "Architecture Document",
            filename_terms=["architecture", "arch", "sad"],
            title_terms=["architecture", "system architecture",
                         "software architecture", "architecture description"],
            content_terms=["architecture", "layer", "context diagram", "deployment",
                           "decomposition", "viewpoint", "rationale", "quality attribute"],
            strong_terms=["architecture document", "system architecture"],
        ),
        DocTypeRule(
            "Software Specification",
            filename_terms=["software", "sw", "sds", "api"],
            title_terms=["software specification", "software design",
                         "software requirements", "api specification"],
            content_terms=["software", "module", "function", "class", "api",
                           "algorithm", "state machine", "task", "interrupt",
                           "compile", "firmware"],
        ),
        DocTypeRule(
            "Hardware Specification",
            filename_terms=["hardware", "hw", "pcb", "sch", "bom"],
            title_terms=["hardware specification", "hardware requirements",
                         "hardware design", "electrical specification"],
            content_terms=["pcb", "schematic", "voltage", "current", "resistor",
                           "capacitor", "connector", "pinout", "power supply",
                           "hardware", "board", "signal integrity"],
        ),
        DocTypeRule(
            "Test Specification",
            filename_terms=["test", "tst", "verification", "validation", "atp", "tp"],
            title_terms=["test specification", "test plan", "test procedure",
                         "verification plan", "validation plan", "test cases"],
            content_terms=["test case", "test procedure", "pass", "fail",
                           "expected result", "test setup", "precondition",
                           "acceptance criteria", "verification method", "test step"],
            strong_terms=["test specification", "test plan", "test procedure"],
        ),
        DocTypeRule(
            "Interface Specification",
            filename_terms=["interface", "icd", "if", "pinout"],
            title_terms=["interface specification", "interface control",
                         "interface description", "communication protocol"],
            content_terms=["interface", "protocol", "pinout", "signal", "byte order",
                           "message format", "frame", "register map", "timing diagram",
                           "connector pin", "baud rate", "bit rate"],
            strong_terms=["interface control document", "interface specification"],
        ),
        DocTypeRule(
            "User Manual",
            filename_terms=["user", "guide", "manual", "handbook", "quickstart"],
            title_terms=["user manual", "user guide", "operating instructions",
                         "getting started", "quick start", "handbook"],
            content_terms=["instructions", "how to", "step 1", "warning",
                           "before you begin", "getting started", "screen",
                           "button", "menu"],
            strong_terms=["user manual", "user guide"],
        ),
        DocTypeRule(
            "Technical Manual",
            filename_terms=["technical", "service", "maintenance", "repair"],
            title_terms=["technical manual", "service manual",
                         "maintenance manual", "repair manual"],
            content_terms=["maintenance", "service", "troubleshooting", "spare part",
                           "disassembly", "calibration", "inspection"],
            strong_terms=["technical manual", "service manual"],
        ),
        DocTypeRule(
            "Datasheet",
            filename_terms=["datasheet", "data", "ds"],
            title_terms=["datasheet", "data sheet", "technical data"],
            content_terms=["absolute maximum", "electrical characteristics",
                           "typical application", "package", "ordering information",
                           "thermal resistance", "operating conditions",
                           "pin configuration", "features", "applications"],
            strong_terms=["datasheet", "data sheet"],
        ),
        DocTypeRule(
            "Research Document",
            filename_terms=["research", "paper", "study", "analysis", "report"],
            title_terms=["abstract", "study", "analysis", "investigation",
                         "research", "white paper"],
            content_terms=["abstract", "references", "bibliography", "hypothesis",
                           "methodology", "results", "conclusion", "et al",
                           "experiment"],
        ),
        DocTypeRule(
            "Project Documentation",
            filename_terms=["project", "plan", "schedule", "roadmap"],
            title_terms=["project plan", "project documentation", "project charter",
                         "statement of work", "roadmap"],
            content_terms=["milestone", "deliverable", "schedule", "stakeholder",
                           "risk management", "work package", "gantt", "scope of work",
                           "project manager"],
        ),
        DocTypeRule(
            "Meeting/Decision Document",
            filename_terms=["meeting", "minutes", "mom", "decision", "review"],
            title_terms=["minutes", "meeting notes", "meeting minutes",
                         "decision log", "action items", "review meeting"],
            content_terms=["attendees", "agenda", "action item", "decision",
                           "minutes", "apologies", "next meeting", "voted",
                           "resolved"],
            strong_terms=["meeting minutes", "minutes of"],
        ),
        DocTypeRule(
            "Requirement Matrix",
            filename_terms=["matrix", "traceability", "trace", "rtm", "crm",
                            "compliance", "req"],
            title_terms=["requirement matrix", "traceability matrix",
                         "compliance matrix", "requirements traceability"],
            content_terms=["requirement id", "verification method", "compliance",
                           "trace", "allocation", "applicable", "comment"],
            formats={"xlsx", "csv"},
            strong_terms=["traceability matrix", "compliance matrix",
                          "requirement matrix"],
        ),
    ]


DEFAULT_RULES: list[DocTypeRule] = _rules()

_REQ_ID_RE = re.compile(r"\b[A-Z]{2,6}[-_ ]?\d{2,5}\b")
_VER_RES = [
    re.compile(r"\b(?:rev(?:ision)?|version|ver|issue|release|v)\s*[:#.\-\/ ]?\s*"
               r"([A-Za-z]?\d+(?:\.\d+){0,3}[A-Za-z]?)\b", re.I),
    re.compile(r"\b(?:doc(?:ument)?)\s*rev\s*[:#.\- ]?\s*([A-Za-z0-9.\-]+)\b", re.I),
]
_DOCNO_RE = re.compile(
    r"\b(?:doc(?:ument)?\s*(?:no|number|id)|part\s*no|reference)\s*[:#]?\s*"
    r"([A-Z][A-Z0-9\-]{3,})\b", re.I)
_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2}|\d{1,2}[./]\d{1,2}[./]\d{2,4}|"
                      r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*"
                      r"\s+\d{1,2},?\s+\d{4})\b")


def extract_generic_metadata(parsed: ParsedDocument, filename: str) -> dict:
    """Version / doc-number / date detection — purely generic patterns."""
    sample = "\n".join(
        [parsed.title, PathSafe(filename)] +
        [b.text for b in parsed.blocks[:40] if b.text]
    )[:8000]
    meta: dict = {}
    for rx in _VER_RES:
        m = rx.search(sample)
        if m:
            meta["version"] = m.group(1).strip().lstrip("vV")
            break
    m = _DOCNO_RE.search(sample)
    if m:
        meta["doc_number"] = m.group(1)
    m = _DATE_RE.search(sample)
    if m:
        meta["date"] = m.group(1)
    return meta


def PathSafe(name: str) -> str:  # small helper for readability above
    return name.replace("_", " ").replace("-", " ")


class DocumentClassifier:
    """Weighted-zone rule classifier. Extensible via register_rule()."""

    def __init__(self, rules: Optional[list[DocTypeRule]] = None,
                 min_confidence: float = 0.30):
        self.rules = list(rules) if rules is not None else list(DEFAULT_RULES)
        self.min_confidence = min_confidence

    def register_rule(self, rule: DocTypeRule) -> None:
        """Extension point: new document types, no pipeline changes."""
        self.rules.insert(0, rule)
        if rule.doc_type not in KNOWN_DOC_TYPES:
            KNOWN_DOC_TYPES.insert(len(KNOWN_DOC_TYPES) - 1, rule.doc_type)

    # ------------------------------------------------------------------ #
    @staticmethod
    def _norm(text: str) -> str:
        """Lowercase + light de-pluralization for tolerant term matching."""
        text = text.lower()
        text = re.sub(r"[_\-./()#:]+", " ", text)
        return re.sub(r"\b([a-z]{4,})s\b", r"\1", text)

    def classify(self, parsed: ParsedDocument, filename: str) -> tuple[str, float, dict]:
        fname = self._norm(filename)
        title = self._norm(parsed.title or "")
        sample = self._norm(parsed.full_text[:20000])
        has_table = any(b.kind == "table" for b in parsed.blocks)
        n_req_ids = len(_REQ_ID_RE.findall(sample))

        # zone caps: a document isn't expected to hit EVERY term in a rule,
        # so each zone saturates at a fixed weight
        W_FILE, W_TITLE, W_STRONG, W_CONTENT = 1.0, 2.5, 2.0, 2.5

        scores: dict[str, float] = {}
        for rule in self.rules:
            criteria = self._norm
            if rule.formats is not None and parsed.format not in rule.formats:
                format_factor = 0.25    # penalty, not veto
            elif rule.formats is not None and parsed.format in rule.formats:
                format_factor = 1.15
            else:
                format_factor = 1.0
            got = possible = 0.0
            if rule.filename_terms:
                possible += W_FILE
                hits = sum(1 for t in rule.filename_terms if criteria(t) in fname)
                got += W_FILE * min(hits, 1)
            if rule.title_terms:
                possible += W_TITLE
                hits = sum(1 for t in rule.title_terms if criteria(t) in title)
                got += W_TITLE * min(hits, 1)
            if rule.strong_terms:
                possible += W_STRONG
                hits = sum(1 for t in rule.strong_terms if criteria(t) in title)
                got += W_STRONG * min(hits, 1)
            if rule.content_terms:
                possible += W_CONTENT
                hits = sum(1 for t in rule.content_terms if criteria(t) in sample)
                got += W_CONTENT * min(hits * 0.34, 1.0)
            score = (got / possible) if possible else 0.0
            score *= format_factor
            # generic genre boosters (signals, not product vocab)
            if rule.doc_type in {"Requirements Specification", "Requirement Matrix"} \
                    and n_req_ids >= 3:
                score += min(0.06, 0.004 * n_req_ids)
            if rule.doc_type == "Requirement Matrix" and has_table:
                score += 0.05
            scores[rule.doc_type] = round(score, 4)

        best_type = max(scores, key=scores.get) if scores else "Unknown/Other"
        best_score = scores.get(best_type, 0.0)
        if best_score < self.min_confidence:
            return "Unknown/Other", best_score, scores
        return best_type, min(best_score, 1.0), scores
