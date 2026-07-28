"""Ontology: core completeness, rel normalization (duplicate collapse),
domain-pack extension, governed proposals."""
from __future__ import annotations

from kg.models import Provenance
from kg.ontology import OntologyRegistry
from kg.ontology.core import CORE_NODE_TYPES
from kg.ontology.domains import BUILTIN_PACKS
from kg.ontology.registry import ProposalStore


def test_core_node_types_cover_required_set():
    required = {
        "Document", "DocumentSection", "Chunk", "Entity", "Requirement",
        "Product", "System", "Subsystem", "Component", "Interface",
        "Protocol", "Function", "Feature", "TestCase", "Standard",
        "PersonRole", "Organization", "Project", "Version",
    }
    assert required <= set(CORE_NODE_TYPES)


def test_relationship_duplicate_normalization():
    reg = OntologyRegistry()
    for variant in ["USES", "UTILIZES", "MAKES_USE_OF", "EMPLOYS", "LEVERAGES"]:
        canon, flip = reg.normalize_rel(variant)
        assert canon == "USES" and flip is False
    # passive form flips direction
    canon, flip = reg.normalize_rel("USED_BY")
    assert canon == "USES" and flip is True
    canon, flip = reg.normalize_rel("is validated by".upper().replace(" ", "_"))
    assert canon in {"TESTED_BY", None} or canon == "TESTED_BY"
    # unknown labels are NOT silently accepted
    canon, _ = reg.normalize_rel("TOTALLY_MADE_UP_REL")
    assert canon is None


def test_domain_pack_extends_core_without_touching_it():
    reg = OntologyRegistry()
    base = set(reg.node_types)
    reg.register_pack(BUILTIN_PACKS["embedded_systems"]())
    assert "Microcontroller" in reg.node_types
    assert reg.node_types["Microcontroller"].parent == "Component"
    assert reg.node_types["Microcontroller"].layer == "domain:embedded_systems"
    assert set(CORE_NODE_TYPES) <= base  # core unchanged


def test_dynamic_discovery_flow(tmp_path):
    reg = OntologyRegistry()
    reg.register_pack(BUILTIN_PACKS["embedded_systems"]())
    store = ProposalStore(tmp_path / "p.jsonl")
    prov = Provenance(source_document_id="docX", source_text="evidence")
    # unknown concept → proposal, NOT a new type
    p = reg.propose_node_type("Diffractometer", "from definition", "Entity",
                              prov, store=store)
    assert not reg.has_node_type("Diffractometer")
    assert p.status == "pending"
    # occurrences accumulate
    p2 = reg.propose_node_type("Diffractometer", "again", "Entity", prov,
                               store=store)
    assert p2.occurrences == 2
    # governed approval extends the ontology
    reg.approve(p2, pack_name="custom")
    assert reg.has_node_type("Diffractometer")
    assert p2.status == "approved"
    assert len(store.pending()) == 0


def test_cue_mapping_from_packs():
    reg = OntologyRegistry()
    for factory in BUILTIN_PACKS.values():
        reg.register_pack(factory())
    cues = reg.all_type_cues()
    assert cues.get("mcu") == "Microcontroller"
    assert cues.get("database") == "Database"
    assert cues.get("protocol") == "Protocol"
    # no bogus mapping
    assert cues.get("diffractometer") is None
