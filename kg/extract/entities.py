"""Generic entity-candidate extraction.

Signals (all generic linguistic/structural patterns — never product vocab):
  * definition sentences      "X is a <…> sensor for …"
  * acronym/expansion pairs   "Universal Asynchronous Receiver (UART)"
  * cue-noun phrases          "the main power supply", cue→type map is DATA
                              (core map + domain packs), extensible
  * part-number-like tokens   generic alphanum P/N shape (vendor-agnostic)
  * standards references      ISO/IEC/IEEE/… numbers → Standard entities
  * quoted terms              "glossary-style"
  * table rows                column-name→type mapping (data-driven)

Unknown concepts (e.g. a definition whose head noun has no mapped type) are
recorded as ontology concept proposals; the entity itself is typed as the
generic `Entity`. New types never appear silently.
"""
from __future__ import annotations

import re
from typing import Optional

from ..config import PipelineConfig
from ..models import CandidateEntity, ChunkRecord, DocumentNode, Provenance
from ..ontology.registry import OntologyRegistry, ProposalStore

# --------------------------------------------------------------------------- #
# patterns
# --------------------------------------------------------------------------- #

_DEF_RE = re.compile(
    r"(?P<term>[A-Z][A-Za-z0-9+/#.\-]*(?:[ \-][A-Za-z0-9][A-Za-z0-9+/#.\-]*){0,5})"
    r"\s+(?:is|are|denotes|refers to|means)\s+(?:a|an|the)\s+"
    r"(?P<desc>[a-z][A-Za-z0-9 ,;/'()\-]{3,160})")

_ACRO_RE = re.compile(
    r"(?P<exp>[A-Z][A-Za-z0-9][A-Za-z0-9 ,/&\-]{2,60}?)"
    r"\s*\((?P<ac>[A-Z][A-Z0-9/\-]{1,9})\)")

# reverse style: "CAN (Controller Area Network)"
_ACRO_REV_RE = re.compile(
    r"(?P<ac>[A-Z][A-Z0-9/\-]{1,9})\s*\((?P<exp>[A-Z][A-Za-z ]{4,60})\)")

_PN_RE = re.compile(
    r"\b(?P<pn>[A-Z]{2,}[A-Z0-9]*\d{2,}[A-Z0-9]*(?:-[A-Z0-9]{1,6}){0,2})\b")

_STANDARD_RE = re.compile(
    r"\b(?P<body>ISO|IEC|IEEE|EN|DIN|UL|ASTM|SAE|ITU-T|ETSI|MIL-STD|DO)"
    r"[ \-]?(?P<num>\d{3,6}(?:[-.:]\d+)*)\b")

_QUOTED_RE = re.compile(r"[\"“](?P<t>[A-Za-z0-9][^\"”]{1,58}?)[\"”]")

_REQ_ID_RE = re.compile(r"\b[A-Z]{2,6}[-_]\d{2,5}\b")

_STOP_NAME_WORDS = {
    "the", "a", "an", "this", "that", "these", "those", "each", "every",
    "all", "any", "shall", "should", "must", "will", "section", "table",
    "figure", "note", "see", "refer", "general", "overview",
    "introduction", "scope",
}

# generic table header → node type (data, extendable)
COLUMN_TYPE_MAP = {
    "requirement": "Requirement", "requirement id": "Requirement",
    "req id": "Requirement", "id": None,  # decided by row shape
    "component": "Component", "part": "Component", "part name": "Component",
    "part number": "Component", "manufacturer part number": "Component",
    "mfr part number": "Component", "part #": "Component",
    "designator": "Component", "refdes": "Component",
    "item": "Component", "device": "Component", "unit": "Component",
    "test": "TestCase", "test case": "TestCase", "test id": "TestCase",
    "testcase id": "TestCase",
    "interface": "Interface", "protocol": "Protocol", "bus": "Interface",
    "function": "Function", "feature": "Feature",
    "version": "Version", "revision": "Version",
    "standard": "Standard", "reference standard": "Standard",
    "parameter": None, "description": None, "value": None,
    "comment": None, "status": None,
}

_PHYSICAL_NOUNS = {
    "foil", "connector", "resistor", "capacitor", "sensor", "display",
    "diode", "transistor", "board", "switch", "relay", "harness", "cable",
    "module", "housing", "enclosure", "led", "inductor", "crystal", "oscillator",
    "touch flex foil", "flex foil", "touch foil"
}


class EntityExtractor:
    def __init__(self, registry: OntologyRegistry, config: PipelineConfig,
                 proposals: Optional[ProposalStore] = None):
        self.registry = registry
        self.config = config
        self.proposals = proposals
        self._cue_map = registry.all_type_cues()
        single_word_cues = sorted(
            (c for c in self._cue_map if " " not in c and len(c) >= 3),
            key=len, reverse=True)
        cue_alt = "|".join(re.escape(c) for c in single_word_cues)
        self._cue_re = re.compile(
            rf"(?P<mods>(?:[A-Z][A-Za-z0-9+/#.\-]*[ \-]){{1,4}})"
            rf"(?i:(?P<cue>{cue_alt}))s?\b") if cue_alt else None
        self._multi_cues = sorted(
            (c for c in self._cue_map if " " in c), key=len, reverse=True)

    # ------------------------------------------------------------------ #
    def extract(self, chunks: list[ChunkRecord], doc: DocumentNode,
                exclude_ids: Optional[set[str]] = None) -> list[CandidateEntity]:
        out: list[CandidateEntity] = []
        exclude_ids = {x.upper() for x in (exclude_ids or set())}
        for ch in chunks:
            prov = self._prov(doc, ch)
            if ch.kind == "table_row":
                out.extend(self._from_table(ch, prov, doc, exclude_ids))
            text = ch.text
            out.extend(self._from_definitions(text, prov, exclude_ids))
            out.extend(self._from_acronyms(text, prov, exclude_ids))
            out.extend(self._from_cue_phrases(text, prov, exclude_ids))
            out.extend(self._from_part_numbers(text, prov, exclude_ids))
            out.extend(self._from_standards(text, prov))
            out.extend(self._from_quoted(text, prov, exclude_ids))
        out = dedupe_candidates(out)
        return [c for c in out if self._is_valid_candidate(c) and (
            c.confidence >= self.config.min_entity_confidence
            or c.proposed_type is not None)]

    # ------------------------------------------------------------------ #
    INVALID_ENTITY_EXPRESSIONS = {
        "last year", "year before last", "greater than or equal to", "greater than",
        "un intended", "unintended", "removed", "removed :", "the interface",
        "w the interface", "w. the interface", "key", "public key"
    }

    def _is_valid_candidate(self, c: CandidateEntity) -> bool:
        name = c.name.strip(" .,:;()[]")
        nl = name.lower()
        if not name or len(name) < 2:
            return False
        if nl in self.INVALID_ENTITY_EXPRESSIONS:
            return False
        # Clean trailing sentence fragment attached via sentence boundary parser artifact
        if re.search(r"\.\s+[A-Z]", name):
            name = re.split(r"\.\s+", name)[0].strip()
            c.name = name
            nl = name.lower()
        if nl.startswith("sub chapter ") or nl.startswith("chapter ") or "takes care of it" in nl:
            return False
        if nl.endswith(":") or nl.endswith(".this") or nl.endswith(".there"):
            return False
        # Reject excessively long sentence fragments (>70 chars) unless structured ID / type
        if len(name) > 70 and not (c.proposed_type in {"Requirement", "Standard"} or c.properties.get("part_number")):
            return False
        return True

    # ------------------------------------------------------------------ #
    def _prov(self, doc: DocumentNode, ch: ChunkRecord) -> Provenance:
        return Provenance(
            source_document_id=doc.id, document_version=doc.version,
            section_path=ch.section_path, page=ch.page, chunk_id=ch.id,
            source_text=ch.text[: self.config.evidence_snippet_chars])

    @staticmethod
    def _clean(name: str) -> str:
        name = re.sub(r"\s+", " ", name).strip(" .,:;()[]")
        # drop leading stopwords from captured modifier chains
        words = name.split(" ")
        while words and words[0].lower() in _STOP_NAME_WORDS:
            words.pop(0)
        out_name = " ".join(words).strip(" .,:;()[]")
        if re.search(r"\.\s+[A-Z]", out_name):
            out_name = re.split(r"\.\s+", out_name)[0].strip()
        return out_name

    def _type_from_text(self, text: str, is_schematic_or_bom: bool = False) -> Optional[str]:
        """Map the head noun of a phrase to a type: the FIRST cue in the
        text wins (ties → longer/more specific cue)."""
        tl = text.lower()
        best: Optional[tuple[int, int, str]] = None
        for cue, tname in self._cue_map.items():
            # Suppress software acronym mappings in hardware schematic/BOM contexts
            if is_schematic_or_bom and cue in {"db", "pc", "db14"}:
                continue
            idx = tl.find(cue)
            if idx < 0:
                continue
            key = (idx, -len(cue))
            if best is None or key < best[0]:
                best = (key, 0, tname)
        return best[2] if best else None

    def _head_noun(self, desc: str) -> Optional[str]:
        words = re.findall(r"[A-Za-z][A-Za-z\-]{2,}", desc)
        return words[-1].lower() if words else None

    # ------------------------------------------------------------------ #
    def _from_definitions(self, text, prov, exclude_ids):
        out = []
        for m in _DEF_RE.finditer(text):
            term = self._clean(m.group("term"))
            desc = m.group("desc").split(". ")[0].strip()
            if not term or term.upper() in exclude_ids:
                continue
            tname = self._type_from_text(m.group("desc")[:60])
            conf = 0.78 if tname else 0.6
            p = prov.model_copy(update={
                "extraction_method": "rule:definition",
                "source_text": m.group(0)[: self.config.evidence_snippet_chars]})
            cand = CandidateEntity(
                name=term, proposed_type=tname, description=desc,
                confidence=conf, provenance=p)
            out.append(cand)
            if tname is None:
                # dynamic concept discovery: unknown head noun → proposal
                head = self._head_noun(m.group("desc")[:60])
                if head and head not in _STOP_NAME_WORDS:
                    self.registry.propose_node_type(
                        name=head.capitalize(),
                        meaning=f"concept introduced by definition: "
                                f"'{m.group(0)[:160]}'",
                        suggested_parent="Entity", evidence=p,
                        confidence=0.4, store=self.proposals)
        return out

    def _from_acronyms(self, text, prov, exclude_ids):
        out = []
        for rx, flipped in ((_ACRO_RE, False), (_ACRO_REV_RE, True)):
            for m in rx.finditer(text):
                exp = self._clean(m.group("exp"))
                ac = m.group("ac").strip()
                if flipped:
                    exp, ac = exp.strip(), ac
                if not exp or len(exp) < 3 or exp.upper() in exclude_ids:
                    continue
                words = exp.split()
                if len(words) < 2 and not any(c.isdigit() for c in exp):
                    continue
                tname = self._type_from_text(exp)
                p = prov.model_copy(update={
                    "extraction_method": "rule:acronym-pair",
                    "source_text": m.group(0)[: self.config.evidence_snippet_chars]})
                out.append(CandidateEntity(
                    name=exp, proposed_type=tname, aliases=[ac],
                    confidence=0.72, provenance=p,
                    properties={"acronym": ac}))
        return out

    def _from_cue_phrases(self, text, prov, exclude_ids):
        out = []
        if self._cue_re:
            for m in self._cue_re.finditer(text):
                cue = m.group("cue").lower()
                mods = m.group("mods").strip()
                name = self._clean(f"{mods} {m.group('cue')}")
                nl = name.lower()
                if not name or name.upper() in exclude_ids or len(name) < 4 \
                        or nl == cue or nl in _STOP_NAME_WORDS:
                    continue
                tname = self._cue_map.get(cue)

                # Section heading rule & physical noun protection:
                # Numbered section headers (e.g. 3.1.6.2 Touch flex foil) or physical nouns
                # must not automatically become Requirement.
                if any(w in _PHYSICAL_NOUNS for w in nl.split()) or nl in _PHYSICAL_NOUNS:
                    tname = "Component"
                elif tname == "Requirement" and not re.search(r"\b(?:REQ|shall|must|should|specification)\b", text, re.I):
                    tname = "Entity"

                p = prov.model_copy(update={"extraction_method": "rule:cue-phrase"})
                out.append(CandidateEntity(
                    name=name, proposed_type=tname, confidence=0.62,
                    provenance=p, properties={"cue": cue}))
        for cue in self._multi_cues:
            for m in re.finditer(
                    rf"(?P<mods>(?:[A-Z][A-Za-z0-9+/#.\-]*[ \-]){{0,3}})"
                    rf"(?i:(?P<cue>{re.escape(cue)}))s?", text):
                name = self._clean(f"{m.group('mods').strip()} {m.group('cue')}")
                nl = name.lower()
                if len(name) < 4 or name.upper() in exclude_ids \
                        or nl == cue:
                    continue
                tname = self._cue_map.get(cue)
                if any(w in _PHYSICAL_NOUNS for w in nl.split()) or nl in _PHYSICAL_NOUNS:
                    tname = "Component"
                p = prov.model_copy(update={"extraction_method": "rule:cue-phrase"})
                out.append(CandidateEntity(
                    name=name, proposed_type=tname,
                    confidence=0.62, provenance=p, properties={"cue": cue}))
        return out

    def _infer_pn_type(self, pn: str, is_schematic_or_bom: bool = False) -> Optional[str]:
        up = pn.upper()
        if re.search(r"\b(?:MCU|CPU|DSP|SOC)\b", up):
            return "Microcontroller"
        if re.search(r"\b(?:FLASH|SRAM|SDRAM|ROM|MEM)\b", up) or re.search(r"(?i)\be{2,3}prom\b", up):
            return "Memory"
        if re.search(r"^(?:QFP|SOIC|SOP|BGA|QFN|TSSOP|DIP|SMD|SOT)\d*", up):
            return "Component"
        # Bipolar transistors, regulators, IC part numbers
        if re.search(r"^(?:BC|2N|TL|TPS|MAX|LM|GCM|C|R|L|D|V|Q|U)\d+", up):
            return "Component"
        # GPIO pin identifiers (PC14, PE2, PA0)
        if re.search(r"^P[A-K]\d{1,2}(?:_[A-Z0-9]+)?$", up):
            return "Signal"
        # Peripheral timers / IP blocks (TIM16, LPTIM2, SPI1, I2C1)
        if re.search(r"^(?:L?P?TIM|SPI|I2C|USART|UART|ADC|DAC)\d+$", up):
            return "Component"
        return "Component" if any(c.isdigit() for c in pn) and any(c.isalpha() for c in pn) else None

    def _from_part_numbers(self, text, prov, exclude_ids):
        out = []
        for m in _PN_RE.finditer(text):
            pn = m.group("pn")
            if pn in exclude_ids or _REQ_ID_RE.fullmatch(pn):
                continue
            if len(pn.strip("-")) < 4:
                continue
            idx = m.start()
            window = text[max(0, idx - 100):min(len(text), idx + len(pn) + 100)]
            is_pkg = bool(re.search(r"^(?:QFP|SOIC|SOP|BGA|QFN|TSSOP|DIP)\d*", pn.upper()))
            inferred = self._infer_pn_type(pn)
            context_type = self._type_from_text(window)
            tname = "Component" if is_pkg else (inferred or context_type or "Component")
            p = prov.model_copy(update={"extraction_method": "rule:part-number"})
            out.append(CandidateEntity(
                name=pn, proposed_type=tname, confidence=0.65 if tname else 0.55,
                properties={"part_number": pn}, provenance=p))
        return out

    def _from_standards(self, text, prov):
        out = []
        for m in _STANDARD_RE.finditer(text):
            name = f"{m.group('body')} {m.group('num')}"
            p = prov.model_copy(update={"extraction_method": "rule:standard-ref"})
            out.append(CandidateEntity(
                name=name, proposed_type="Standard", confidence=0.8,
                provenance=p,
                properties={"standards_body": m.group("body"),
                            "standard_number": m.group("num")}))
        return out

    def _from_quoted(self, text, prov, exclude_ids):
        out = []
        for m in _QUOTED_RE.finditer(text):
            t = self._clean(m.group("t"))
            if len(t) < 3 or t.upper() in exclude_ids or t.lower() in _STOP_NAME_WORDS:
                continue
            p = prov.model_copy(update={"extraction_method": "rule:quoted-term"})
            out.append(CandidateEntity(
                name=t, proposed_type=self._type_from_text(t),
                confidence=0.42, provenance=p))
        return out

    def _from_table(self, ch: ChunkRecord, prov: Provenance,
                    doc: DocumentNode, exclude_ids) -> list[CandidateEntity]:
        out: list[CandidateEntity] = []
        header = [h.lower().strip() for h in ch.metadata.get("header", [])]
        if not header:
            return out
        lines = ch.text.splitlines()
        rows = [ln for ln in lines if not ln.startswith("[table")]
        for line in rows:
            cells = [c.strip() for c in line.split(" | ")]
            if not any(cells):
                continue
            for col, cell in zip(header, cells):
                if not cell or cell.upper() in exclude_ids:
                    continue
                tname = COLUMN_TYPE_MAP.get(col)
                if tname is None:
                    continue
                p = prov.model_copy(update={
                    "extraction_method": "table:row",
                    "section_path": ch.section_path,
                    "source_text": line[: self.config.evidence_snippet_chars]})
                out.append(CandidateEntity(
                    name=cell, proposed_type=tname, confidence=0.8,
                    provenance=p,
                    properties={
                        "table_column": col,
                        "row": {h: c for h, c in zip(header, cells)},
                        "table_document": doc.title,
                    }))
                # description-ish columns enrich the entity
                for dc in ("description", "parameter", "function"):
                    if dc in header and dc != col:
                        idx = header.index(dc)
                        if idx < len(cells):
                            out[-1].description = cells[idx][:200]
                            break
        return out


def dedupe_candidates(candidates: list[CandidateEntity]) -> list[CandidateEntity]:
    """One candidate per normalized mention within a document: the typed /
    highest-confidence variant wins; aliases, descriptions and properties of
    the rest fold in."""
    from ..resolve.normalize import normalize_name

    groups: dict[str, list[CandidateEntity]] = {}
    for c in candidates:
        groups.setdefault(normalize_name(c.name), []).append(c)
    out: list[CandidateEntity] = []
    for _key, group in groups.items():
        group.sort(key=lambda c: ((c.proposed_type is not None), c.confidence),
                   reverse=True)
        primary = group[0]
        known = {primary.name.lower(), *(a.lower() for a in primary.aliases)}
        for other in group[1:]:
            for a in [other.name, *other.aliases]:
                if a and a.lower() not in known:
                    primary.aliases.append(a)
                    known.add(a.lower())
            if other.description and (not primary.description
                                      or len(other.description)
                                      > len(primary.description)):
                primary.description = other.description
            for k, v in other.properties.items():
                primary.properties.setdefault(k, v)
        out.append(primary)
    return out
