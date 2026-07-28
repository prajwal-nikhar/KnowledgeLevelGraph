"""Regression tests for systematic extraction fixes (kg/extract/entities.py & kg/extract/relationships.py).

Verifies fixes for:
1. Context-aware entity classification (part numbers, timers, GPIO pins, section titles, BOMs).
2. Schematic-aware extraction (preventing false relationships from flattened 2D PDF text).
3. Relationship boundary control (sentence boundaries, list line boundaries, predicate verification).
"""
from __future__ import annotations

from kg.config import PipelineConfig
from kg.extract.entities import EntityExtractor
from kg.extract.relationships import RelationshipExtractor
from kg.models import CandidateEntity, ChunkRecord, DocumentNode, Provenance
from kg.ontology.registry import OntologyRegistry


def _setup_extractors():
    config = PipelineConfig()
    registry = OntologyRegistry()
    from kg.ontology.domains import embedded_systems_pack, software_pack
    registry.register_pack(embedded_systems_pack())
    registry.register_pack(software_pack())
    entity_ext = EntityExtractor(registry, config)
    rel_ext = RelationshipExtractor(registry, config)
    return registry, entity_ext, rel_ext


def _prov(doc_id: str) -> Provenance:
    return Provenance(source_document_id=doc_id)


def test_1_bom_part_number_not_classified_as_cansignal():
    """BOM part number (BC846B) is classified as Component, not CANSignal."""
    _, entity_ext, _ = _setup_extractors()
    doc = DocumentNode(id="doc1", title="BOM_4077H02V00_4079H02V02", format="xlsx", doc_type="Hardware Specification")

    ch = ChunkRecord(
        id="ch1", document_id=doc.id,
        section_path="BOM",
        text="BC846B | NPN Transistor | 1267360601 | SMD",
        kind="table_row",
        metadata={"header": ["part number", "description", "part #", "package"]}
    )

    cands = entity_ext.extract([ch], doc)
    bc_cand = next((c for c in cands if c.name == "BC846B"), None)
    assert bc_cand is not None
    assert bc_cand.proposed_type == "Component"
    assert bc_cand.proposed_type != "CANSignal"


def test_2_mcu_timer_not_classified_as_ecu():
    """MCU timer identifier (TIM16) is classified as Component/IPBlock, not ECU."""
    _, entity_ext, _ = _setup_extractors()
    doc = DocumentNode(id="doc2", title="Cr120 L562D200326", format="pdf", doc_type="Software Specification")
    ch = ChunkRecord(id="ch2", document_id=doc.id, section_path="GTZC", text="TIM16 timer peripheral is disabled")

    cands = entity_ext.extract([ch], doc)
    tim_cand = next((c for c in cands if "TIM16" in c.name), None)
    assert tim_cand is not None
    assert tim_cand.proposed_type != "ECU"


def test_3_mcu_pin_not_classified_as_function():
    """MCU pin identifier (PC14) is classified as Signal/Pin, not Function."""
    _, entity_ext, _ = _setup_extractors()
    doc = DocumentNode(id="doc3", title="Schematic 4079H02V02", format="pdf", doc_type="Hardware Specification")
    ch = ChunkRecord(id="ch3", document_id=doc.id, section_path="MCU Pinout", text="PC14-OSC32_IN pin connected to crystal")

    cands = entity_ext.extract([ch], doc)
    pc_cand = next((c for c in cands if "PC14" in c.name), None)
    assert pc_cand is not None
    assert pc_cand.proposed_type != "Function"


def test_4_section_heading_not_automatically_requirement():
    """Numbered section heading '3.1.6.2 Touch flex foil' is not automatically a Requirement."""
    _, entity_ext, _ = _setup_extractors()
    doc = DocumentNode(id="doc4", title="Quality System Template", format="docx", doc_type="Requirements Specification")
    ch = ChunkRecord(id="ch4", document_id=doc.id, section_path="Electrical Requirements", text="Touch flex foil. Similar as used in CR20RF")

    cands = entity_ext.extract([ch], doc)
    foil_cand = next((c for c in cands if "Touch flex foil" in c.name), None)
    assert foil_cand is not None
    assert foil_cand.proposed_type != "Requirement"
    assert foil_cand.proposed_type in ("Component", "Entity")


def test_5_hardware_ic_not_automatically_powersupply():
    """Hardware reference IC (TL431AQDBZRRB) is classified as Component, not PowerSupply."""
    _, entity_ext, _ = _setup_extractors()
    doc = DocumentNode(id="doc5", title="BOM_4077H02V00_4079H02V02", format="xlsx", doc_type="Hardware Specification")
    ch = ChunkRecord(
        id="ch5", document_id=doc.id,
        section_path="BOM",
        text="TL431AQDBZRRB | Precision Adjustable Shunt Regulator | 1",
        kind="table_row",
        metadata={"header": ["manufacturer part number", "description", "quantity"]}
    )

    cands = entity_ext.extract([ch], doc)
    tl_cand = next((c for c in cands if "TL431" in c.name), None)
    assert tl_cand is not None
    assert tl_cand.proposed_type == "Component"
    assert tl_cand.proposed_type != "PowerSupply"


def test_6_schematic_token_adjacency_does_not_create_has_signal():
    """Flattened schematic token adjacency (CS315 3CS0/PS0 CS9/GPO4/14 4CS1/PS1 CS2/GUARD13) does not create HAS_SIGNAL."""
    _, _, rel_ext = _setup_extractors()
    doc = DocumentNode(id="doc6", title="8638904079 Sch 4079H02V02", format="pdf", doc_type="Hardware Specification")
    ch = ChunkRecord(id="ch6", document_id=doc.id, section_path="01 01", text="CS315 3CS0/PS0 CS9/GPO4/14 4CS1/PS1 CS2/GUARD13 GPO312")

    entities = [
        CandidateEntity(name="CS315", proposed_type="Component", provenance=_prov(doc.id)),
        CandidateEntity(name="GUARD13", proposed_type="Component", provenance=_prov(doc.id)),
        CandidateEntity(name="GPO312", proposed_type="Component", provenance=_prov(doc.id)),
    ]

    rels = rel_ext.extract([ch], doc, entities)
    has_sig = [r for r in rels if r.rel_type == "HAS_SIGNAL"]
    assert len(has_sig) == 0


def test_7_hardware_context_db_token_not_automatically_database():
    """Hardware schematic token DB14 is not classified as Database."""
    _, entity_ext, _ = _setup_extractors()
    doc = DocumentNode(id="doc7", title="8638904079 Sch 4079H02V02", format="pdf", doc_type="Hardware Specification")
    ch = ChunkRecord(id="ch7", document_id=doc.id, section_path="1 X1200", text="DB14 diode bridge V201 V200 TPSMA33A 3V 15V_EMS")

    cands = entity_ext.extract([ch], doc)
    db_cand = next((c for c in cands if "DB14" in c.name), None)
    if db_cand is not None:
        assert db_cand.proposed_type != "Database"


def test_8_adjacent_sentences_do_not_create_relationship():
    """Entities in adjacent sentences (Combi / level) do not create cross-sentence relationships."""
    _, _, rel_ext = _setup_extractors()
    doc = DocumentNode(id="doc8", title="Pflichtenheft", format="docx", doc_type="Software Specification")
    ch = ChunkRecord(
        id="ch8", document_id=doc.id,
        section_path="Combi Boilers",
        text="level (Comfort, Eco/Reduced, Off) like in the tank systems. Therefore, the software needs to know whether it is connected to a Combi boiler."
    )

    entities = [
        CandidateEntity(name="level", proposed_type="Entity", provenance=_prov(doc.id)),
        CandidateEntity(name="Combi", proposed_type="Entity", provenance=_prov(doc.id)),
    ]

    rels = rel_ext.extract([ch], doc, entities)
    combi_level = [r for r in rels if (r.source_name == "Combi" and r.target_name == "level") or (r.source_name == "level" and r.target_name == "Combi")]
    assert len(combi_level) == 0


def test_9_adjacent_list_entries_do_not_become_relationships():
    """Adjacent list entries (TIM16 disabled \\n TIM17) do not create a relationship between each other."""
    _, _, rel_ext = _setup_extractors()
    doc = DocumentNode(id="doc9", title="Cr120 L562D200326", format="pdf", doc_type="Software Specification")
    ch = ChunkRecord(id="ch9", document_id=doc.id, section_path="GTZC", text="TIM16 disabled\nTIM17 disabled")

    entities = [
        CandidateEntity(name="TIM16", proposed_type="Component", provenance=_prov(doc.id)),
        CandidateEntity(name="TIM17", proposed_type="Component", provenance=_prov(doc.id)),
    ]

    rels = rel_ext.extract([ch], doc, entities)
    tim_rel = [r for r in rels if (r.source_name == "TIM16" and r.target_name == "TIM17") or (r.source_name == "TIM17" and r.target_name == "TIM16")]
    assert len(tim_rel) == 0


def test_10_explicit_same_sentence_relationship_extracts_correctly():
    """Explicit same-sentence relationship (TIM15 uses I2C bus) extracts correctly."""
    _, _, rel_ext = _setup_extractors()
    doc = DocumentNode(id="doc10", title="CR120", format="docx", doc_type="Software Specification")
    ch = ChunkRecord(id="ch10", document_id=doc.id, section_path="Architecture", text="TIM15 uses the I2C bus for communication.")

    entities = [
        CandidateEntity(name="TIM15", proposed_type="Component", provenance=_prov(doc.id)),
        CandidateEntity(name="I2C bus", proposed_type="Interface", provenance=_prov(doc.id)),
    ]

    rels = rel_ext.extract([ch], doc, entities)
    use_rel = [r for r in rels if r.rel_type in ("USES", "USES_INTERFACE")]
    assert len(use_rel) >= 1
    assert use_rel[0].source_name == "TIM15"
    assert use_rel[0].target_name == "I2C bus"


def test_11_explicit_structured_table_relationship_extracts_correctly():
    """Explicit structured table relationship extracts correctly."""
    _, _, rel_ext = _setup_extractors()
    doc = DocumentNode(id="doc11", title="ReqMatrix", format="xlsx", doc_type="Requirement Matrix")
    ch = ChunkRecord(
        id="ch11", document_id=doc.id,
        section_path="Matrix",
        text="REQ-201 | TC-501 | ComponentA",
        kind="table_row",
        metadata={"header": ["requirement id", "test case", "allocated to"]}
    )

    rels = rel_ext.extract([ch], doc, [])
    assert len(rels) >= 1
    assert any(r.rel_type == "TESTED_BY" for r in rels)


def test_12_existing_requirement_relationships_still_work():
    """Existing requirement relationships (REQ-101 satisfies REQ-100) still work."""
    _, _, rel_ext = _setup_extractors()
    doc = DocumentNode(id="doc12", title="SRS", format="docx", doc_type="Requirements Specification")
    ch = ChunkRecord(id="ch12", document_id=doc.id, section_path="SRS", text="REQ-101 satisfies REQ-100.")

    entities = [
        CandidateEntity(name="REQ-101", proposed_type="Requirement", provenance=_prov(doc.id)),
        CandidateEntity(name="REQ-100", proposed_type="Requirement", provenance=_prov(doc.id)),
    ]

    rels = rel_ext.extract([ch], doc, entities)
    sat = [r for r in rels if r.rel_type == "SATISFIES"]
    assert len(sat) >= 1
    assert sat[0].source_name == "REQ-101"
    assert sat[0].target_name == "REQ-100"
