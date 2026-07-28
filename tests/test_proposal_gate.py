"""Tests for candidate classification and proposal gating (Correction #3)."""
from __future__ import annotations

from kg.models import Provenance
from kg.ontology import OntologyRegistry
from kg.ontology.proposal_gate import (
    classify_candidate,
    is_valid_relationship_predicate,
    validate_node_proposal,
    validate_rel_proposal,
)
from kg.ontology.registry import ProposalStore


def test_signal_classification():
    signals = ["SPI_MISO", "FDCAN_RX", "OCTOSPI_CLK", "I_C_SDA", "USART_TX", "FMC_D1"]
    for sig in signals:
        assert classify_candidate(sig) == "SIGNAL", f"{sig} should be classified as SIGNAL"
        assert not is_valid_relationship_predicate(sig), f"{sig} must NOT be a relationship predicate"


def test_component_and_memory_classification():
    components = ["EEPROM", "FLASH", "SRAM"]
    for comp in components:
        assert classify_candidate(comp) == "COMPONENT", f"{comp} should be classified as COMPONENT"
        assert not is_valid_relationship_predicate(comp), f"{comp} must NOT be a relationship predicate"


def test_state_and_property_classification():
    states = ["DISABLED", "ENABLED", "SECURED", "PRIVILEGED"]
    for st in states:
        assert classify_candidate(st) in {"STATE", "PROPERTY"}, f"{st} should be STATE or PROPERTY"
        assert not is_valid_relationship_predicate(st), f"{st} must NOT be a relationship predicate"

    assert classify_candidate("TEMPERATURE") in {"STATE", "PROPERTY"}
    assert not is_valid_relationship_predicate("TEMPERATURE")


def test_noise_and_truncation_rejection():
    noise_items = ["And", "Correspondin", "Requireme", "Corre", "Where", "Available", "Custo"]
    for item in noise_items:
        assert classify_candidate(item) == "NOISE", f"{item} should be classified as NOISE"
        valid, reason = validate_node_proposal(item, "concept introduced by definition: 'some evidence text'", 0.7)
        assert not valid, f"{item} should be rejected by node proposal gate: {reason}"


def test_valid_relationships():
    valid_rels = ["CONNECTED_TO", "USES_INTERFACE", "REQUIRES", "SATISFIES", "IMPLEMENTS", "DEFINES"]
    for rel in valid_rels:
        assert is_valid_relationship_predicate(rel), f"{rel} should be valid relationship predicate"
        valid, _ = validate_rel_proposal(rel, "surface phrase: 'valid relation'", 0.8)
        assert valid, f"{rel} should be accepted by rel proposal gate"


def test_registry_proposal_gating(tmp_path):
    reg = OntologyRegistry()
    store = ProposalStore(tmp_path / "proposals.jsonl")
    prov = Provenance(source_document_id="doc1", source_text="test evidence text snippet")

    # Bad proposals should be rejected and return None
    assert reg.propose_node_type("Requireme", "concept introduced: req", None, prov, 0.7, store) is None
    assert reg.propose_node_type("And", "concept introduced: and", None, prov, 0.7, store) is None
    assert reg.propose_rel_type("SPI_MISO", "surface phrase: 'SPI_MISO'", None, None, prov, 0.7, store) is None
    assert reg.propose_rel_type("EEPROM", "surface phrase: 'EEPROM'", None, None, prov, 0.7, store) is None

    # Valid proposal should be created
    p = reg.propose_rel_type("MOUNTS_ONTO", "surface phrase: 'mounts onto'", None, None, prov, 0.8, store)
    assert p is not None
    assert p.proposed_name == "MOUNTS_ONTO"
