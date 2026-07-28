"""Ontology registry: two-layer (core + domain packs) with governed extension.

Rules enforced here:
  * extraction may only emit types that exist in the registry (core or domain)
    or the generic fallback "Entity";
  * new concepts become ConceptProposals (pending) and are only activated by
    explicit approval — never silently;
  * relationship labels normalize to the canonical set (duplicate-safe).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from ..models import ConceptProposal, Provenance, stable_id, utcnow
from .core import CORE_NODE_TYPES, CORE_REL_TYPES, REL_ALIASES, REL_INVERSES


@dataclass
class NodeTypeDef:
    name: str
    parent: Optional[str]
    description: str = ""
    layer: str = "core"           # core | domain:<pack>
    cues: list[str] = field(default_factory=list)  # surface words hinting this type


@dataclass
class RelTypeDef:
    name: str
    inverse: Optional[str] = None
    symmetric: bool = False
    description: str = ""
    layer: str = "core"
    domain: Optional[str] = None  # soft source-type hint
    range: Optional[str] = None   # soft target-type hint


@dataclass
class DomainPack:
    """A data-only ontology extension for one domain.

    node_types: {TypeName: {"parent": CoreType, "description": str, "cues": [...]}}
    rel_types:  {REL_NAME: {"inverse": REL'|None, "description": str,
                            "symmetric": bool, "domain": type, "range": type}}
    """
    name: str
    version: str = "1.0"
    node_types: dict[str, dict] = field(default_factory=dict)
    rel_types: dict[str, dict] = field(default_factory=dict)
    # extra surface-cue mapping for entity typing, e.g. "sensor" -> "Sensor"
    type_cues: dict[str, str] = field(default_factory=dict)


class OntologyRegistry:
    """Core + loaded domain packs + proposal governance."""

    def __init__(self) -> None:
        self.node_types: dict[str, NodeTypeDef] = {}
        self.rel_types: dict[str, RelTypeDef] = {}
        self.rel_aliases: dict[str, tuple[str, bool]] = dict(REL_ALIASES)
        self.packs: dict[str, DomainPack] = {}
        self._load_core()

    # ------------------------------------------------------------------ core
    def _load_core(self) -> None:
        for name, (parent, desc) in CORE_NODE_TYPES.items():
            self.node_types[name] = NodeTypeDef(name, parent, desc, layer="core")
        for name, (inv, sym, desc) in CORE_REL_TYPES.items():
            self.rel_types[name] = RelTypeDef(
                name, inv, sym, desc, layer="core"
            )

    # ------------------------------------------------------------------ packs
    def register_pack(self, pack: DomainPack) -> None:
        layer = f"domain:{pack.name}"
        for type_name, spec in pack.node_types.items():
            parent = spec.get("parent", "Entity")
            if parent not in self.node_types:
                parent = "Entity"
            self.node_types[type_name] = NodeTypeDef(
                name=type_name,
                parent=parent,
                description=spec.get("description", ""),
                layer=layer,
                cues=list(spec.get("cues", [])),
            )
        for rel_name, spec in pack.rel_types.items():
            rel_name = rel_name.upper().replace(" ", "_")
            self.rel_types[rel_name] = RelTypeDef(
                name=rel_name,
                inverse=spec.get("inverse"),
                symmetric=bool(spec.get("symmetric", False)),
                description=spec.get("description", ""),
                layer=layer,
                domain=spec.get("domain"),
                range=spec.get("range"),
            )
            # domain pack may register its own alias spellings
            for alias in spec.get("aliases", []):
                self.rel_aliases[alias.upper().replace(" ", "_")] = (
                    rel_name,
                    bool(spec.get("alias_flip", False)),
                )
        self.packs[pack.name] = pack

    # --------------------------------------------------------------- queries
    def has_node_type(self, name: str) -> bool:
        return name in self.node_types

    def layer_of(self, node_type: str) -> str:
        td = self.node_types.get(node_type)
        return td.layer if td else "generic"

    def is_subtype(self, child: str, parent: str) -> bool:
        curr = child
        visited = set()
        while curr and curr not in visited:
            if curr.lower() == parent.lower():
                return True
            visited.add(curr)
            td = self.node_types.get(curr)
            curr = td.parent if td else None
        return False

    def type_of_cue(self, cue: str) -> Optional[str]:
        """Resolve a surface cue word ('sensor', 'service'…) to a node type."""
        cue = cue.lower().strip()
        for td in self.node_types.values():
            if td.name.lower() == cue:
                return td.name
        for td in self.node_types.values():
            if cue in [c.lower() for c in td.cues]:
                return td.name
        for pack in self.packs.values():
            if cue in pack.type_cues:
                return pack.type_cues[cue]
        return None

    def all_type_cues(self) -> dict[str, str]:
        """cue word -> node type, across core + packs (for extractors)."""
        out: dict[str, str] = {}
        generic = {
            "requirement": "Requirement", "product": "Product",
            "system": "System", "subsystem": "Subsystem",
            "component": "Component", "module": "Component",
            "interface": "Interface", "protocol": "Protocol",
            "function": "Function", "feature": "Feature",
            "test case": "TestCase", "testcase": "TestCase", "test": "TestCase",
            "standard": "Standard", "role": "PersonRole",
            "organization": "Organization", "organisation": "Organization",
            "company": "Organization", "project": "Project",
            "version": "Version", "revision": "Version",
            "controller": "Component",
            "board": "Component", "assembly": "Component",
            "document": "Document", "manual": "Document",
            "specification": "Document",
        }
        out.update(generic)
        for td in self.node_types.values():
            for c in td.cues:
                out.setdefault(c.lower(), td.name)
        for pack in self.packs.values():
            for cue, tname in pack.type_cues.items():
                if self.has_node_type(tname):
                    out.setdefault(cue.lower(), tname)
        return out

    # --------------------------------------------------- relationship cannon
    def normalize_rel(self, label: str) -> tuple[Optional[str], bool]:
        """Return (canonical_rel, flip_direction) or (None, False) if unknown.

        Aliases are checked first so that duplicate/passive variants
        (UTILIZES, MAKES_USE_OF, USED_BY…) collapse to the canonical type.
        """
        key = label.strip().upper().replace(" ", "_").replace("-", "_")
        if key in self.rel_aliases:
            return self.rel_aliases[key]
        if key in self.rel_types:
            return key, False
        return None, False

    def inverse_of(self, rel: str) -> Optional[str]:
        td = self.rel_types.get(rel)
        if td and td.inverse:
            return td.inverse
        return REL_INVERSES.get(rel)

    def is_symmetric(self, rel: str) -> bool:
        td = self.rel_types.get(rel)
        return bool(td and td.symmetric)

    # ------------------------------------------------------------- proposals
    def propose_node_type(
        self,
        name: str,
        meaning: str,
        suggested_parent: Optional[str],
        evidence: Provenance,
        confidence: float = 0.5,
        store: Optional["ProposalStore"] = None,
    ) -> Optional[ConceptProposal]:
        from .proposal_gate import validate_node_proposal
        valid, _reason = validate_node_proposal(name, meaning, confidence)
        if not valid:
            return None
        return self._propose(
            kind="node_type", name=name, meaning=meaning,
            suggested_parent=suggested_parent, evidence=evidence,
            confidence=confidence, store=store,
        )

    def propose_rel_type(
        self,
        name: str,
        meaning: str,
        source_entity_type: Optional[str],
        target_entity_type: Optional[str],
        evidence: Provenance,
        confidence: float = 0.5,
        store: Optional["ProposalStore"] = None,
    ) -> Optional[ConceptProposal]:
        from .proposal_gate import validate_rel_proposal
        valid, _reason = validate_rel_proposal(name, meaning, confidence)
        if not valid:
            return None
        return self._propose(
            kind="relationship_type", name=name, meaning=meaning,
            source_entity_type=source_entity_type,
            target_entity_type=target_entity_type,
            evidence=evidence, confidence=confidence, store=store,
        )

    def _propose(self, *, kind, name, meaning, evidence, confidence,
                 store=None, suggested_parent=None,
                 source_entity_type=None, target_entity_type=None) -> ConceptProposal:
        pid = stable_id(kind, name.lower())
        if store is not None:
            existing = store.get(pid)
            if existing is not None:
                existing.occurrences += 1
                existing.last_seen = utcnow()
                existing.evidence.append(evidence)
                store.put(existing)
                return existing
        p = ConceptProposal(
            id=pid, kind=kind, proposed_name=name, meaning=meaning,
            suggested_parent=suggested_parent,
            source_entity_type=source_entity_type,
            target_entity_type=target_entity_type,
            confidence=confidence, evidence=[evidence],
        )
        if store is not None:
            store.put(p)
        return p

    def approve(self, proposal: ConceptProposal, pack_name: str = "custom") -> None:
        """Governed extension: the ONLY way new types enter the registry."""
        if proposal.kind == "node_type":
            self.node_types[proposal.proposed_name] = NodeTypeDef(
                name=proposal.proposed_name,
                parent=proposal.suggested_parent or "Entity",
                description=proposal.meaning,
                layer=f"domain:{pack_name}",
            )
        else:
            self.rel_types[proposal.proposed_name.upper().replace(" ", "_")] = RelTypeDef(
                name=proposal.proposed_name.upper().replace(" ", "_"),
                description=proposal.meaning,
                layer=f"domain:{pack_name}",
            )
        proposal.status = "approved"


class ProposalStore:
    """JSONL-backed store for concept/relationship proposals."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._items: dict[str, ConceptProposal] = {}
        self._load()

    def _load(self) -> None:
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                p = ConceptProposal.model_validate(json.loads(line))
                self._items[p.id] = p

    def get(self, pid: str) -> Optional[ConceptProposal]:
        return self._items.get(pid)

    def put(self, p: ConceptProposal) -> None:
        self._items[p.id] = p
        self.flush()

    def pending(self) -> list[ConceptProposal]:
        return [p for p in self._items.values() if p.status == "pending"]

    def flush(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("w", encoding="utf-8") as fh:
            for p in self._items.values():
                fh.write(p.model_dump_json() + "\n")
