"""Multi-stage entity resolution.

Order (first hit wins):
  1. exact canonical/alias match                    conf 1.00
  2. normalized name match (case/punct/plural)      conf 0.95
  3. acronym ↔ expansion alias match                conf 0.95
  4. part-number signature match / P/N prefix match conf 0.90 / 0.85
     (same *stem family* only → NOT a merge; the pipeline adds a RELATED_TO
      family edge instead)
  5. embedding similarity
       ≥ sim_high AND corroborated (shared subtoken/acronym or type match
         with shared word)                                        → merge
       ≥ sim_low  but uncorroborated                              → MergeSuggestion
                                                                     (never auto-merged)
  6. optional LLM verification for borderline cases (plug-in)

Merges append aliases/properties/provenance to the existing node. Resolution
provenance records which stage matched. New entities with unknown type fall
back to the generic `Entity` type (status=provisional).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from ..config import PipelineConfig
from ..extract.base import LLMProvider
from ..graph.store import GraphStore
from ..models import CandidateEntity, GraphEntity, MergeSuggestion, SourceMention, stable_id
from ..ontology.registry import OntologyRegistry
from .normalize import (
    acronym_of,
    alnum_subtokens,
    extract_structured_ids,
    name_tokens,
    normalize_name,
    part_numbers,
    pn_stem,
    tight_normalize_name,
)

GENERIC_TERMS = {
    "mcu", "controller", "sensor", "display", "memory", "interface",
    "module", "system", "component", "boiler", "boiler system",
    "hybrid", "minimum", "remote", "actuator", "function"
}


@dataclass
class MatchDecision:
    entity: GraphEntity
    stage: str            # exact | normalized | alias | part-number | embedding | new
    confidence: float
    merged_into: Optional[str] = None


class EntityResolver:
    def __init__(self, store: GraphStore, registry: OntologyRegistry,
                 config: PipelineConfig, llm: Optional[LLMProvider] = None):
        self.store = store
        self.registry = registry
        self.config = config
        self.llm = llm
        self._by_key: dict[str, str] = {}          # normalized name -> eid
        self._by_tight_key: dict[str, str] = {}    # tight normalized name -> eid
        self._by_alias: dict[str, str] = {}        # normalized alias -> eid
        self._by_pn: dict[str, set[str]] = {}      # exact pn -> eids
        self._by_stem: dict[str, set[str]] = {}    # pn stem -> eids (family)
        self._names: dict[str, str] = {}           # eid -> canonical name
        self._rejected_pairs: set[tuple[str, str]] = set()
        self._dirty = True
        self.rebuild_index()

    # ------------------------------------------------------------------ #
    def rebuild_index(self) -> None:
        self._by_key.clear()
        self._by_tight_key.clear()
        self._by_alias.clear()
        self._by_pn.clear()
        self._by_stem.clear()
        self._names.clear()
        for e in self.store.iter_entities():
            self._index_entity(e)
        self._dirty = False

    def _index_entity(self, e: GraphEntity) -> None:
        norm_key = normalize_name(e.canonical_name)
        tight_key = tight_normalize_name(e.canonical_name)
        self._by_key.setdefault(norm_key, e.id)
        self._by_tight_key.setdefault(tight_key, e.id)
        for a in e.aliases:
            self._by_alias.setdefault(normalize_name(a), e.id)
            self._by_tight_key.setdefault(tight_normalize_name(a), e.id)
        pns = set(e.properties.get("part_numbers", [])) | part_numbers(e.canonical_name)
        for pn in pns:
            self._by_pn.setdefault(pn, set()).add(e.id)
            stem = pn_stem(pn)
            if stem:
                self._by_stem.setdefault(stem, set()).add(e.id)
        self._names[e.id] = e.canonical_name

    # ------------------------------------------------------------------ #
    def resolve(self, cand: CandidateEntity) -> MatchDecision:
        if self._dirty:
            self.rebuild_index()
        key = normalize_name(cand.name)
        tight_key = tight_normalize_name(cand.name)

        # stage 1-2: exact / normalized / tight alias match ----------------
        eid = self._by_key.get(key) or self._by_alias.get(key) or self._by_tight_key.get(tight_key)
        if eid:
            e = self.store.get_entity(eid)
            if e is not None:
                is_rejected, _why = self.check_rejection(cand.name, cand.proposed_type, e.canonical_name, e.entity_type)
                if not is_rejected:
                    stage_label = "exact" if key == normalize_name(e.canonical_name) else "normalized"
                    return self._merge(e, cand, stage=stage_label, conf=1.0)

        # stage 3: acronym expansion --------------------------------------
        for alias in cand.aliases:
            if alias and normalize_name(alias) in self._by_key:
                e = self.store.get_entity(self._by_key[normalize_name(alias)])
                if e is not None:
                    is_rejected, _ = self.check_rejection(cand.name, cand.proposed_type, e.canonical_name, e.entity_type)
                    if not is_rejected:
                        return self._merge(e, cand, stage="alias",
                                           conf=self.config.alias_merge_confidence)
        ac = acronym_of(cand.name)
        if ac and normalize_name(ac) in self._by_alias:
            e = self.store.get_entity(self._by_alias[normalize_name(ac)])
            if e is not None:
                is_rejected, _ = self.check_rejection(cand.name, cand.proposed_type, e.canonical_name, e.entity_type)
                if not is_rejected:
                    return self._merge(e, cand, stage="alias",
                                       conf=self.config.alias_merge_confidence)

        # stage 4: part-number signatures ---------------------------------
        cand_pns = set(cand.properties.get("part_number", []) and
                       [cand.properties["part_number"]] or []) \
            | part_numbers(cand.name)
        for pn in cand_pns:
            if pn in self._by_pn:
                e = self.store.get_entity(sorted(self._by_pn[pn])[0])
                if e is not None:
                    is_rejected, _ = self.check_rejection(cand.name, cand.proposed_type, e.canonical_name, e.entity_type)
                    if not is_rejected:
                        return self._merge(e, cand, stage="part-number", conf=0.90)
        for pn in cand_pns:
            hit = self._pn_prefix_match(pn)
            if hit:
                e = self.store.get_entity(hit)
                if e is not None:
                    is_rejected, _ = self.check_rejection(cand.name, cand.proposed_type, e.canonical_name, e.entity_type)
                    if not is_rejected:
                        return self._merge(e, cand, stage="part-number",
                                           conf=self.config.part_number_merge_confidence)

        # stage 5: embedding similarity (never alone) ----------------------
        sim_hit = self._embedding_match(cand)
        if sim_hit is not None:
            return sim_hit

        # new entity --------------------------------------------------------
        return MatchDecision(entity=self._create(cand), stage="new",
                             confidence=cand.confidence)

    # ------------------------------------------------------------------ #
    @staticmethod
    def check_rejection(cand_name: str, cand_type: Optional[str],
                        other_name: str, other_type: str) -> tuple[bool, str]:
        """Deterministic rejection gate: structured ID mismatch, type conflict,
        or generic vs specific part number mismatch."""
        # 1. Structured Identifier Protection
        c_ids = extract_structured_ids(cand_name)
        o_ids = extract_structured_ids(other_name)
        if c_ids and o_ids:
            if c_ids != o_ids:
                is_prefix_variant = any(
                    (c.startswith(o) or o.startswith(c)) and pn_stem(c) != o and pn_stem(o) != c
                    for c in c_ids for o in o_ids
                )
                if not is_prefix_variant:
                    return True, f"structured ID mismatch ({c_ids} vs {o_ids})"

        # 2. Entity Type Compatibility Gate
        c_t = cand_type or "Entity"
        o_t = other_type or "Entity"
        if (c_t == "Requirement" and o_t != "Requirement") or \
           (o_t == "Requirement" and c_t != "Requirement"):
            return True, f"type incompatibility ({c_t} vs {o_t})"
        if c_t in {"Standard", "TestCase"} and o_t in {"Component", "Function", "System"}:
            return True, f"type incompatibility ({c_t} vs {o_t})"

        # 3. Generic term vs specific part number
        c_pn = part_numbers(cand_name)
        o_pn = part_numbers(other_name)
        c_low = cand_name.lower()
        o_low = other_name.lower()
        if (c_low in GENERIC_TERMS and o_pn) or (o_low in GENERIC_TERMS and c_pn):
            return True, "generic term vs specific part number"

        return False, ""

    # ------------------------------------------------------------------ #
    def _pn_prefix_match(self, pn: str) -> Optional[str]:
        """Ordering-code rule: one P/N is a strict prefix of another and the
        shorter form is NOT the bare letters+digits family stem of the longer
        (root-of-family stays a *related* entity, never auto-merged)."""
        for known, eids in self._by_pn.items():
            shorter, longer = (pn, known) if len(pn) <= len(known) else (known, pn)
            if longer != shorter and longer.startswith(shorter) \
                    and len(shorter) >= 4 and shorter[-1].isdigit() \
                    and shorter != (pn_stem(longer) or ""):
                return sorted(eids)[0]
        return None

    def family_candidates(self, pn: str) -> set[str]:
        """Same P/N stem, different full P/N → family relation candidates."""
        stem = pn_stem(pn)
        if not stem:
            return set()
        out: set[str] = set()
        for eid in self._by_stem.get(stem, set()):
            out.add(eid)
        return out

    # ------------------------------------------------------------------ #
    def _embedding_match(self, cand: CandidateEntity) -> Optional[MatchDecision]:
        if not self._by_key:
            return None
        try:
            from sklearn.feature_extraction.text import TfidfVectorizer
            from sklearn.metrics.pairwise import cosine_similarity
        except ImportError:  # pragma: no cover
            return None

        names = list(self._by_key.keys())
        try:
            vec = TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 4))
            mat = vec.fit_transform(names)
            q = vec.transform([normalize_name(cand.name)])
            sims = cosine_similarity(q, mat)[0]
        except ValueError:
            return None
        best_i = int(sims.argmax())
        sim = float(sims[best_i])
        if sim < self.config.sim_low:
            return None
        eid = self._by_key[names[best_i]]
        other = self.store.get_entity(eid)
        if other is None:
            return None

        # Rejection Gate
        is_rejected, why_rej = self.check_rejection(cand.name, cand.proposed_type,
                                                    other.canonical_name, other.entity_type)
        if is_rejected:
            self._rejected_pairs.add((normalize_name(cand.name), normalize_name(other.canonical_name)))
            return None

        corroborated, why = self._corroborate(cand, other)
        if sim >= self.config.sim_high and corroborated:
            return self._merge(other, cand, stage="embedding", conf=round(sim, 3),
                               note=why)
        # borderline → optional LLM verification, else suggestion only
        if self.llm is not None:
            verdict = self.llm.verify_merge(
                cand.name, other.canonical_name,
                f"candidate evidence: {cand.provenance.source_text[:200]}")
            if verdict is True:
                return self._merge(other, cand, stage="embedding+llm", conf=0.8,
                                   note=why)

        # File Review-Required suggestion
        sug_id = stable_id("merge", cand.name, other.canonical_name)
        suggestion = MergeSuggestion(
            id=sug_id,
            entity_a_id=other.id,
            entity_b_id=stable_id("entity", normalize_name(cand.name),
                                  cand.proposed_type or "generic"),
            similarity=round(sim, 3),
            reason=f"embedding sim={sim:.2f}; corroboration: {why or 'none'}; "
                   f"NOT auto-merged (policy)",
            evidence=[cand.provenance])
        self.store.put_merge_suggestion(suggestion)
        return None

    def _corroborate(self, cand: CandidateEntity,
                     other: GraphEntity) -> tuple[bool, str]:
        a_sub = alnum_subtokens(cand.name)
        b_sub = alnum_subtokens(other.canonical_name)
        shared = a_sub & b_sub
        shared = {s for s in shared if not s.isdigit() or len(s) >= 3}
        if shared:
            return True, f"shared subtokens {sorted(shared)[:4]}"
        ac_a = acronym_of(cand.name)
        if ac_a and ac_a.lower() in {x.lower() for x in other.aliases}:
            return True, "acronym alias"
        same_type = cand.proposed_type and cand.proposed_type == other.entity_type
        shared_words = name_tokens(cand.name) & name_tokens(other.canonical_name)
        shared_words = {w for w in shared_words if len(w) >= 4}
        if same_type and shared_words:
            return True, f"type match + shared words {sorted(shared_words)[:4]}"
        return False, ""

    # ------------------------------------------------------------------ #
    def _merge(self, entity: GraphEntity, cand: CandidateEntity, *,
               stage: str, conf: float, note: str = "") -> MatchDecision:
        changed = False
        surface = cand.name.strip()
        known_forms = {entity.canonical_name.lower(),
                       *(a.lower() for a in entity.aliases)}
        if surface.lower() not in known_forms:
            entity.aliases.append(surface)
            changed = True
        if len(surface) > len(entity.canonical_name) and " " in surface and entity.canonical_name in surface:
            entity.aliases.append(entity.canonical_name)
            entity.canonical_name = surface
            changed = True
        for a in cand.aliases:
            if a and a.lower() not in known_forms and \
                    a.lower() != entity.canonical_name.lower():
                entity.aliases.append(a)
                changed = True
        # union part-number signatures (properties + both surface forms)
        pns = set(entity.properties.get("part_numbers", [])) \
            | part_numbers(entity.canonical_name) | part_numbers(cand.name)
        if cand.properties.get("part_number"):
            pns.add(cand.properties["part_number"])
        if pns != set(entity.properties.get("part_numbers", [])):
            entity.properties["part_numbers"] = sorted(pns)
            changed = True
        for k, v in cand.properties.items():
            if k not in entity.properties and k != "part_number":
                entity.properties[k] = v
                changed = True
        if cand.description and (not entity.description or
                                 len(cand.description) > len(entity.description)):
            entity.description = cand.description
            changed = True
        specific_types = {"System", "Subsystem", "Microcontroller", "Memory", "Sensor", "Function", "Feature", "Requirement", "Interface", "Protocol"}
        if ((entity.entity_type in {"Entity", "Component", "Module"} and cand.proposed_type in specific_types) or
                (entity.entity_type == "Entity" and cand.proposed_type and self.registry.has_node_type(cand.proposed_type))):
            entity.entity_type = cand.proposed_type
            entity.ontology_layer = self.registry.layer_of(cand.proposed_type)
            entity.status = "confirmed"
            changed = True
        if cand.provenance.source_document_id not in entity.source_documents:
            entity.source_documents.append(cand.provenance.source_document_id)
            changed = True

        mention = SourceMention(
            original_text=cand.name,
            source_document_id=cand.provenance.source_document_id,
            document_version=cand.provenance.document_version,
            section_path=cand.provenance.section_path,
            page=cand.provenance.page,
            chunk_id=cand.provenance.chunk_id
        )
        if not any(m.original_text == mention.original_text and m.source_document_id == mention.source_document_id and m.chunk_id == mention.chunk_id for m in entity.source_mentions):
            entity.source_mentions.append(mention)
            changed = True

        prov = cand.provenance.model_copy(update={
            "extraction_method": f"{cand.provenance.extraction_method}"
                                 f"|resolve:{stage}{':' + note if note else ''}"})
        prov_keys = {p.key() for p in entity.provenance}
        if prov.key() not in prov_keys:
            entity.provenance.append(prov)
            changed = True

        entity.confidence = max(entity.confidence, min(conf, 1.0))
        self.store.upsert_entity(entity)
        self._index_entity(entity)
        return MatchDecision(entity=entity, stage=stage, confidence=conf,
                             merged_into=entity.id)

    def _create(self, cand: CandidateEntity) -> GraphEntity:
        tname = cand.proposed_type if (
            cand.proposed_type and self.registry.has_node_type(cand.proposed_type)
        ) else "Entity"
        typed = tname != "Entity"
        mention = SourceMention(
            original_text=cand.name,
            source_document_id=cand.provenance.source_document_id,
            document_version=cand.provenance.document_version,
            section_path=cand.provenance.section_path,
            page=cand.provenance.page,
            chunk_id=cand.provenance.chunk_id
        )
        e = GraphEntity(
            id=stable_id("entity", normalize_name(cand.name),
                         cand.proposed_type or "generic"),
            canonical_name=cand.name.strip(),
            entity_type=tname,
            ontology_layer=self.registry.layer_of(tname) if typed else "generic",
            description=cand.description,
            aliases=list(cand.aliases),
            properties=dict(cand.properties),
            source_documents=[cand.provenance.source_document_id],
            source_mentions=[mention],
            confidence=cand.confidence,
            status="confirmed" if typed else "provisional",
            provenance=[cand.provenance])
        if "part_number" in e.properties:
            e.properties["part_numbers"] = [e.properties.pop("part_number")]
        self.store.upsert_entity(e)
        self._index_entity(e)
        return e
