"""Relationship extraction.

1. Cue-phrase patterns (DATA — extendable) map surface language to the
   canonical relationship vocabulary. 'flip' marks passive phrasings whose
   arguments swap ("X is used by Y" → Y USES X).
2. Standards compliance links ("per IEC 61000", "according to …").
3. Requirement-matrix column semantics ("test case" column → TESTED_BY,
   "parent" column → PART_OF).
4. Dynamic discovery: *unknown* verb phrases between recognized entities
   do NOT create new relationship types — they emit RELATED_TO plus a
   governed proposal carrying meaning/evidence/source/target types.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from ..config import PipelineConfig
from ..models import (
    CandidateEntity,
    CandidateRelationship,
    ChunkRecord,
    DocumentNode,
    Provenance,
)
from ..ontology.registry import OntologyRegistry, ProposalStore
from ..resolve.normalize import normalize_name

# --------------------------------------------------------------------------- #
# cue phrase table: (regex, canonical rel label, flip)
#   forward: left mention = subject, right mention = object
#   flip:    swap subject/object (passive forms)
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class CuePattern:
    pattern: str
    rel: str
    flip: bool = False
    confidence: float = 0.66


CUE_PATTERNS: list[CuePattern] = [
    CuePattern(r"\bis (?:a )?part of\b|\bforms? part of\b|\bbelongs to\b", "PART_OF"),
    CuePattern(r"\bconsists? of\b|\bcontains?\b|\bcomprises?\b|\bincludes\b", "HAS_PART"),
    CuePattern(r"\bis connected to\b|\bconnects? to\b|\bis wired to\b|\blinked to\b",
               "CONNECTED_TO", confidence=0.6),
    CuePattern(r"\bcommunicates? (?:with|via|through)?\b", "COMMUNICATES_WITH", confidence=0.62),
    CuePattern(r"\buses? (?:the )?(?:interface|bus|protocol)\b|\bcommunicates? via\b|\bcommunicates? through\b", "USES_INTERFACE", confidence=0.7),
    CuePattern(r"\binterfaces? with\b", "COMMUNICATES_WITH", confidence=0.5),
    CuePattern(r"\buses?\b|\butilizes?\b|\bmakes? use of\b|\bemploys\b|\bleverages\b",
               "USES", confidence=0.6),
    CuePattern(r"\bis used by\b|\bis utilized by\b|\bis employed by\b", "USES", flip=True),
    CuePattern(r"\bimplements?\b|\brealizes?\b", "IMPLEMENTS"),
    CuePattern(r"\bis implemented by\b|\bis realized by\b", "IMPLEMENTS", flip=True),
    CuePattern(r"\bsatisfies\b|\bfulfills?\b|\bmeets\b", "SATISFIES"),
    CuePattern(r"\bis satisfied by\b|\bis fulfilled by\b", "SATISFIES", flip=True),
    CuePattern(r"\brequires?\b|\bneeds?\b|\bnecessitates?\b", "REQUIRES", confidence=0.6),
    CuePattern(r"\bis required by\b|\bis needed by\b", "REQUIRES", flip=True),
    CuePattern(r"\bdepends? on\b|\brelies on\b", "DEPENDS_ON"),
    CuePattern(r"\bis tested by\b|\bis verified by\b|\bis validated by\b", "TESTED_BY",
               confidence=0.68),
    CuePattern(r"\btests?\b|\bverifies\b|\bvalidates\b", "TESTED_BY", flip=True,
               confidence=0.68),
    CuePattern(r"\bcompl(?:y|ies) with\b|\bconforms? to\b|\badheres? to\b",
               "COMPLIES_WITH", confidence=0.68),
    CuePattern(r"\bper\b|\baccording to\b", "COMPLIES_WITH", confidence=0.45),
    CuePattern(r"\bis described in\b|\bis documented in\b", "DESCRIBED_IN",
               confidence=0.6),
    CuePattern(r"\bis defined (?:by|in)\b|\bis specified (?:by|in)\b", "DEFINED_BY",
               confidence=0.6),
    CuePattern(r"\bsupersedes?\b|\breplaces?\b|\bobsoletes?\b", "SUPERSEDES",
               confidence=0.7),
    CuePattern(r"\bis superseded by\b|\bis replaced by\b", "SUPERSEDES", flip=True),
    CuePattern(r"\breferences?\b|\brefers? to\b|\bsee\b", "REFERENCES", confidence=0.45),
    CuePattern(r"\bapplies to\b|\bis applicable to\b", "APPLIES_TO", confidence=0.55),
]

_STD_NEAR_RE = re.compile(
    r"\b(ISO|IEC|IEEE|EN|DIN|UL|ASTM|SAE|ITU-T|ETSI|MIL-STD|DO)[ \-]?"
    r"(\d{3,6}(?:[-.:]\d+)*)\b")

_GAP_WORDS_STOP = {
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "with",
    "by", "is", "are", "was", "were", "be", "as", "at", "its", "it",
    "that", "this", "which", "shall", "will", "can", "may", "not",
}

INVALID_REL_WORDS = {
    "WHERE", "AVAILABLE", "FROM", "WITH", "FOR", "THE", "IS", "ARE", "AND",
    "OR", "BUT", "TO", "IN", "ON", "AT", "BY", "OF", "IT", "AS", "BE", "THIS",
    "THAT", "SET", "MODE", "VALUE", "TYPE", "KEY", "TOUCH", "WHEN", "WHICH",
    "THROUGH", "WAY", "VIA", "HOW", "HAS", "HAVE", "HAD", "WAS", "WERE", "CAN",
    "MAY", "MUST", "SHALL", "SHOULD", "WILL", "WOULD", "IF", "SO", "THAN",
    "THEN", "EACH", "ALL", "ANY", "BOTH", "SOME", "MORE", "MOST", "NO", "NOT",
    "ONLY", "SAME", "SUCH", "AN", "A", "OVER", "UNDER", "BETWEEN",
    "NAME", "BOILERS", "BOILER", "REQ", "ROOM", "MENU_ITEM", "MENU", "ITEM",
    "CORRESPONDINGLY", "FACTOR", "VALUES", "RESP", "THOUGH", "BASED", "ANYWHERE",
    "INDICATING", "SELECTION_MCU", "FUEL_REQ", "NGC_LOW_REMOTE",
    "THERMALDISINFECTION_REQ", "DATE_REQUIRED_REQ", "F_FIELD_RELEASE",
    "L_LAB_RELEASE", "GEL_ALL", "THERMALDISINFECTION", "ALSO_SOME_SIGNALS"
}

NOISY_FRAGMENT_SUBSTRINGS = (
    "msec", "duration", "press", "activation", "involved",
    "standbybacklightturnon", "labelling", "qrcode", "lc", "longkeypress"
)

# requirement-matrix column → (rel, flip); flip=False: row's key entity is subject
COLUMN_REL_MAP: dict[str, tuple[str, bool]] = {
    "test case": ("TESTED_BY", False), "test": ("TESTED_BY", False),
    "verified by": ("TESTED_BY", False), "verification": ("TESTED_BY", False),
    "test method": ("TESTED_BY", False),
    "parent": ("PART_OF", False), "parent requirement": ("PART_OF", False),
    "implements": ("IMPLEMENTS", False), "allocated to": ("APPLIES_TO", False),
    "allocation": ("APPLIES_TO", False),
    "standard": ("COMPLIES_WITH", False), "reference": ("REFERENCES", False),
}


def _is_schematic_chunk(text: str, doc: DocumentNode) -> bool:
    doc_type = getattr(doc, "doc_type", "") or ""
    doc_title = getattr(doc, "title", "") or ""
    if "schematic" in doc_type.lower() or "sch" in doc_title.lower() or "schematic" in doc_title.lower():
        return True
    designators = re.findall(r"\b(?:CS\d+|GPO\d+|GUARD\d+|VSS\d+|VDD\d+|P[A-K]\d+|X\d{3,}|R\d{3,}|C\d{3,})\b", text)
    if len(designators) >= 3 and not re.search(r"\b(?:shall|must|should|provides|implements|connects|uses)\b", text, re.I):
        return True
    return False


def _crosses_sentence_boundary(text: str, start: int, end: int) -> bool:
    if start >= end:
        return False
    span = text[start:end]
    if re.search(r"\.\s+[A-Z]", span) or "\n\n" in span or re.search(r"[;?!]\s+[A-Z]", span):
        return True
    if "\n" in span and not re.search(r"\b(?:is|are|uses|requires|supports|connects|with|via)\b", span, re.I):
        return True
    return False


class RelationshipExtractor:
    def __init__(self, registry: OntologyRegistry, config: PipelineConfig,
                 proposals: Optional[ProposalStore] = None):
        self.registry = registry
        self.config = config
        self.proposals = proposals
        self._compiled = [(re.compile(c.pattern, re.I), c) for c in CUE_PATTERNS]

    # ------------------------------------------------------------------ #
    def extract(self, chunks: list[ChunkRecord], doc: DocumentNode,
                candidates: list[CandidateEntity],
                graph_mentions: Optional[dict[str, str]] = None
                ) -> list[CandidateRelationship]:
        out: list[CandidateRelationship] = []
        names: dict[str, str] = {}
        for norm, surface in (graph_mentions or {}).items():
            if len(surface) >= 3:
                names.setdefault(norm, surface)
        for c in candidates:
            names[normalize_name(c.name)] = c.name
            for a in c.aliases:
                names[normalize_name(a)] = c.name
        mention_re = self._mention_regex(names)

        for ch in chunks:
            if ch.kind == "table_row":
                out.extend(self._from_table(ch, doc))
                continue
            text = ch.text
            prov = self._prov(doc, ch)
            is_sch = _is_schematic_chunk(text, doc)
            mentions = list(self._find_mentions(text, mention_re, names))

            # Schematics: do not infer relationships from flattened text token adjacency
            if is_sch:
                continue

            out.extend(self._cue_relationships(text, mentions, prov))
            out.extend(self._standard_links(text, mentions, prov))
            out.extend(self._discover(text, mentions, prov))
        return [r for r in out
                if r.confidence >= self.config.min_relationship_confidence]

    # ------------------------------------------------------------------ #
    def _prov(self, doc, ch) -> Provenance:
        return Provenance(
            source_document_id=doc.id, document_version=doc.version,
            section_path=ch.section_path, page=ch.page, chunk_id=ch.id,
            source_text=ch.text[: self.config.evidence_snippet_chars])

    @staticmethod
    def _mention_regex(names: dict[str, str]) -> Optional[re.Pattern]:
        variants = sorted({n for n in names.values() if len(n) >= 2},
                          key=len, reverse=True)
        if not variants:
            return None
        alt = "|".join(re.escape(v) for v in variants)
        return re.compile(rf"\b({alt})\b")

    @staticmethod
    def _find_mentions(text, mention_re, names):
        if not mention_re:
            return
        for m in mention_re.finditer(text):
            yield m.start(), m.end(), m.group(1)

    def _cue_relationships(self, text, mentions, prov):
        out = []
        for rx, cue in self._compiled:
            for m in rx.finditer(text):
                left = self._nearest(mentions, m.start(), direction=-1, limit=160)
                right = self._nearest(mentions, m.end(), direction=+1, limit=160)
                if not left or not right or left[2] == right[2]:
                    continue
                # Sentence boundary protection
                if _crosses_sentence_boundary(text, left[1], m.start()) or _crosses_sentence_boundary(text, m.end(), right[0]):
                    continue
                src, tgt = (right[2], left[2]) if cue.flip else (left[2], right[2])
                dist_penalty = min(0.15,
                                   0.001 * (m.start() - left[1] + right[0] - m.end()))
                out.append(CandidateRelationship(
                    rel_type=cue.rel, source_name=src, target_name=tgt,
                    confidence=max(cue.confidence - dist_penalty, 0.4),
                    provenance=prov.model_copy(update={
                        "extraction_method": f"rule:cue-phrase:{cue.rel}",
                        "source_text": self._window(text, left[0], right[1])}),
                    properties={"cue": m.group(0)}))
        return out

    def _standard_links(self, text, mentions, prov):
        out = []
        for m in _STD_NEAR_RE.finditer(text):
            std = f"{m.group(1)} {m.group(2)}"
            left = self._nearest(mentions, m.start(), direction=-1, limit=140)
            right = self._nearest(mentions, m.end(), direction=+1, limit=80)
            anchor = left or right
            if not anchor or anchor[2] == std:
                continue
            if _crosses_sentence_boundary(text, anchor[1], m.start()) if left else _crosses_sentence_boundary(text, m.end(), anchor[0]):
                continue
            out.append(CandidateRelationship(
                rel_type="COMPLIES_WITH", source_name=anchor[2], target_name=std,
                confidence=0.55,
                provenance=prov.model_copy(update={
                    "extraction_method": "rule:standard-ref",
                    "source_text": self._window(text, anchor[0],
                                                max(m.end(), anchor[1]))})))
        return out

    def _discover(self, text, mentions, prov):
        """Dynamic relationship discovery with canonical normalization,
        semantic mapping, validation filtering, and safe fallback to RELATED_TO."""
        out = []
        mentions = list(mentions)
        for i in range(len(mentions) - 1):
            a_end, b_start = mentions[i][1], mentions[i + 1][0]
            if b_start - a_end > 70:
                continue
            # Sentence & list line boundary protection
            if _crosses_sentence_boundary(text, a_end, b_start):
                continue
            gap = text[a_end:b_start].strip().lower()
            if not gap or len(gap) > 60:
                continue
            gap_norm = re.sub(r"[^a-z ]", " ", gap)
            gap_norm = re.sub(r"\s+", " ", gap_norm).strip()
            if not gap_norm:
                continue
            words = gap_norm.split()
            if all(w in _GAP_WORDS_STOP for w in words):
                continue
            if words[:2] in [["is", "a"], ["is", "an"], ["is", "the"], ["are", "a"], ["are", "an"], ["are", "the"]]:
                continue  # definition construct, not a relationship phrase
            if any(rx.search(f" {gap} ") or rx.search(gap) for rx, _c in self._compiled):
                continue  # known cue already handled

            src, tgt = mentions[i][2], mentions[i + 1][2]
            if src == tgt:
                continue

            raw_key = gap_norm.upper().replace(" ", "_")
            p = prov.model_copy(update={
                "extraction_method": "discovery:verb-phrase",
                "source_text": self._window(text, mentions[i][0], mentions[i + 1][1])})

            # 1. Attempt canonical normalization via registry aliases
            canonical, flip = self.registry.normalize_rel(raw_key)
            if canonical:
                source_name, target_name = (tgt, src) if flip else (src, tgt)
                out.append(CandidateRelationship(
                    rel_type=canonical, source_name=source_name, target_name=target_name,
                    confidence=0.7, provenance=p, properties={"phrase": gap_norm}))
                continue

            # 2. Heuristic semantic mapping for interface/bus/protocol/uses/connects phrases
            low_gap = gap_norm.lower()
            target_norm = tgt.lower()
            if any(kw in low_gap for kw in ("interface", "bus", "i2c", "spi", "uart", "can", "gpio")) or \
               any(kw in target_norm for kw in ("interface", "bus", "i2c", "spi", "uart", "can", "gpio")):
                if any(w in low_gap for w in ("uses", "via", "through", "communicates", "connected", "with")):
                    out.append(CandidateRelationship(
                        rel_type="USES_INTERFACE", source_name=src, target_name=tgt,
                        confidence=0.75, provenance=p, properties={"phrase": gap_norm}))
                    continue

            if "connected" in low_gap or "wired" in low_gap or "linked" in low_gap:
                out.append(CandidateRelationship(
                    rel_type="CONNECTED_TO", source_name=src, target_name=tgt,
                    confidence=0.7, provenance=p, properties={"phrase": gap_norm}))
                continue

            if any(kw in low_gap for kw in ("uses", "utilizes", "employs")):
                out.append(CandidateRelationship(
                    rel_type="USES", source_name=src, target_name=tgt,
                    confidence=0.7, provenance=p, properties={"phrase": gap_norm}))
                continue

            if "implements" in low_gap or "realizes" in low_gap:
                out.append(CandidateRelationship(
                    rel_type="IMPLEMENTS", source_name=src, target_name=tgt,
                    confidence=0.7, provenance=p, properties={"phrase": gap_norm}))
                continue

            if "satisfies" in low_gap or "fulfills" in low_gap or "meets" in low_gap:
                out.append(CandidateRelationship(
                    rel_type="SATISFIES", source_name=src, target_name=tgt,
                    confidence=0.7, provenance=p, properties={"phrase": gap_norm}))
                continue

            if "described" in low_gap or "documented" in low_gap:
                out.append(CandidateRelationship(
                    rel_type="DESCRIBED_IN", source_name=src, target_name=tgt,
                    confidence=0.7, provenance=p, properties={"phrase": gap_norm}))
                continue

            if "complies" in low_gap or "conforms" in low_gap or "adheres" in low_gap:
                out.append(CandidateRelationship(
                    rel_type="COMPLIES_WITH", source_name=src, target_name=tgt,
                    confidence=0.7, provenance=p, properties={"phrase": gap_norm}))
                continue

            # 3. Semantic Candidate Classification & Proposal Gating
            from kg.ontology.proposal_gate import classify_candidate

            cand_kind = classify_candidate(gap_norm)

            if cand_kind == "SIGNAL":
                out.append(CandidateRelationship(
                    rel_type="HAS_SIGNAL", source_name=src, target_name=tgt,
                    confidence=0.7, provenance=p, properties={"signal": gap_norm}))
                continue

            if cand_kind in {"STATE", "PROPERTY"}:
                rel_kind = "HAS_STATE" if cand_kind == "STATE" else "HAS_PROPERTY"
                out.append(CandidateRelationship(
                    rel_type=rel_kind, source_name=src, target_name=tgt,
                    confidence=0.6, provenance=p, properties={cand_kind.lower(): gap_norm}))
                continue

            if cand_kind in {"COMPONENT", "NOISE"}:
                out.append(CandidateRelationship(
                    rel_type="RELATED_TO", source_name=src, target_name=tgt,
                    confidence=0.4, provenance=p, properties={"phrase": gap_norm}))
                continue

            # 4. Invalid Proposal Filtering
            content_words = [w for w in words if w not in _GAP_WORDS_STOP]
            phrase_label = "_".join(content_words).upper()[:40]

            is_invalid = False
            # Check single grammatical/noise words
            if len(content_words) <= 1:
                single_upper = (content_words[0].upper() if content_words else phrase_label)
                if single_upper in INVALID_REL_WORDS or len(single_upper) < 3:
                    is_invalid = True

            # Check sentence fragments / noisy patterns
            if len(content_words) > 3 or len(words) > 4 or len(gap_norm) > 25:
                is_invalid = True

            if words[0] in {"from", "to", "with", "by", "in", "for", "through", "of", "but", "and", "or", "as", "at", "on"}:
                is_invalid = True
            elif len(words) == 1 and words[-1] in {"from", "to", "with", "by", "in", "for", "through", "of", "but", "and", "or", "as", "at", "on"}:
                is_invalid = True

            if any(sub in gap_norm.replace(" ", "").lower() for sub in NOISY_FRAGMENT_SUBSTRINGS):
                is_invalid = True

            if is_invalid:
                # Emit fallback RELATED_TO without creating a bad proposal
                out.append(CandidateRelationship(
                    rel_type="RELATED_TO", source_name=src, target_name=tgt,
                    confidence=0.4, provenance=p, properties={"phrase": gap_norm}))
                continue

            # 5. Valid, clean candidate for proposal creation
            if self.proposals is not None:
                self.registry.propose_rel_type(
                    name=phrase_label, meaning=f"surface phrase: '{gap_norm}'",
                    source_entity_type=None, target_entity_type=None,
                    evidence=p, confidence=0.35, store=self.proposals)
            out.append(CandidateRelationship(
                rel_type="RELATED_TO", source_name=src, target_name=tgt,
                confidence=0.4, provenance=p,
                properties={"proposed_rel": phrase_label, "phrase": gap_norm}))

        return out

    def _from_table(self, ch: ChunkRecord, doc: DocumentNode):
        out = []
        header = [h.lower().strip() for h in ch.metadata.get("header", [])]
        if not header:
            return out
        key_cols = [i for i, h in enumerate(header)
                    if h in {"requirement", "requirement id", "req id", "id",
                             "component", "part", "item", "test case", "test id"}]
        if not key_cols:
            return out
        key_idx = key_cols[0]
        rel_cols = [(i, COLUMN_REL_MAP[h]) for i, h in enumerate(header)
                    if h in COLUMN_REL_MAP]
        if not rel_cols:
            return out
        prov = self._prov(doc, ch)
        for line in ch.text.splitlines():
            if line.startswith("[table"):
                continue
            cells = [c.strip() for c in line.split(" | ")]
            if len(cells) <= max(key_idx, *(i for i, _ in rel_cols)):
                continue
            key = cells[key_idx]
            if not key:
                continue
            for i, (rel, flip) in rel_cols:
                target = cells[i]
                if not target or target == key:
                    continue
                src, tgt = (target, key) if flip else (key, target)
                out.append(CandidateRelationship(
                    rel_type=rel, source_name=src, target_name=tgt,
                    confidence=0.75,
                    provenance=prov.model_copy(update={
                        "extraction_method": "table:column-rel",
                        "source_text": line[: self.config.evidence_snippet_chars]}),
                    properties={"column": header[i]}))
        return out

    # ------------------------------------------------------------------ #
    @staticmethod
    def _nearest(mentions, pos, direction, limit):
        best = None
        best_d = limit + 1
        for m in mentions:
            d = (pos - m[1]) if direction < 0 else (m[0] - pos)
            if 0 <= d < best_d:
                best, best_d = m, d
        return best if direction < 0 or best else best

    def _window(self, text, start, end):
        span = text[max(0, start):min(len(text), end)]
        return span[: self.config.evidence_snippet_chars]
