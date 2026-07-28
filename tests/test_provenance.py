"""Tests for Provenance Repair and Source Traceability (Correction #4)."""
from __future__ import annotations

from kg.config import PipelineConfig
from kg.graph.networkx_store import NetworkXStore
from kg.models import CandidateEntity, Provenance
from kg.ontology import OntologyRegistry
from kg.ontology.domains import BUILTIN_PACKS
from kg.resolve import EntityResolver
from kg.validate import Validator
from kg.versioning import RelationshipManager


def _setup(tmp_path):
    cfg = PipelineConfig()
    reg = OntologyRegistry()
    for f in BUILTIN_PACKS.values():
        reg.register_pack(f())
    store = NetworkXStore(tmp_path / "g.json")
    relmgr = RelationshipManager(store, reg, cfg)
    resolver = EntityResolver(store, reg, cfg)
    validator = Validator(reg, cfg)
    return store, relmgr, resolver, validator


def _cand(name, tname="Component", doc_id="doc1", chunk_id="c1", text="evidence text"):
    prov = Provenance(
        source_document_id=doc_id,
        chunk_id=chunk_id,
        source_text=text,
        extraction_method="test"
    )
    return CandidateEntity(name=name, proposed_type=tname, confidence=0.8, provenance=prov)


def test_1_relationship_provenance(tmp_path):
    store, relmgr, resolver, _ = _setup(tmp_path)
    e1 = resolver.resolve(_cand("EEPROM", "Memory", doc_id="docA", chunk_id="c10", text="EEPROM uses I2C interface.")).entity
    e2 = resolver.resolve(_cand("I2C", "Interface", doc_id="docA", chunk_id="c10", text="EEPROM uses I2C interface.")).entity

    prov = Provenance(
        source_document_id="docA",
        document_version="1.0",
        page=24,
        section_path="4 Hardware / 4.1 Bus",
        chunk_id="c10",
        source_text="EEPROM uses I2C interface.",
        extraction_method="rule:cue-phrase"
    )
    rel = relmgr.assert_relationship(e1.id, e2.id, "USES_INTERFACE", prov=prov, confidence=0.9)
    assert rel is not None
    assert len(rel.provenance) >= 1
    assert rel.provenance[0].source_text == "EEPROM uses I2C interface."
    assert rel.provenance[0].source_document_id == "docA"
    assert rel.provenance[0].chunk_id == "c10"
    assert rel.provenance[0].page == 24


def test_2_missing_evidence_audit(tmp_path):
    store, relmgr, resolver, validator = _setup(tmp_path)
    e1 = resolver.resolve(_cand("CompA", doc_id="doc1", text="")).entity
    e2 = resolver.resolve(_cand("CompB", doc_id="doc1", text="")).entity

    empty_prov = Provenance(source_document_id="doc1", source_text="", extraction_method="test")
    relmgr.assert_relationship(e1.id, e2.id, "CONNECTED_TO", prov=empty_prov)

    report = validator.validate_graph(store)
    warnings = [i for i in report.issues if i.reason == "all provenance lacks source_text"]
    assert len(warnings) >= 1, "Audit must detect relationships missing source_text"


def test_3_multiple_evidence_preservation(tmp_path):
    store, relmgr, resolver, _ = _setup(tmp_path)
    e1 = resolver.resolve(_cand("EEPROM", "Memory")).entity
    e2 = resolver.resolve(_cand("I2C", "Interface")).entity

    prov1 = Provenance(source_document_id="doc1", document_title="HW Spec", page=24, chunk_id="c1", source_text="EEPROM uses I2C bus.")
    prov2 = Provenance(source_document_id="doc2", document_title="Schematic", page=7, chunk_id="c99", source_text="EEPROM connected via I2C line.")

    relmgr.assert_relationship(e1.id, e2.id, "USES_INTERFACE", prov=prov1)
    rel = relmgr.assert_relationship(e1.id, e2.id, "USES_INTERFACE", prov=prov2)

    assert rel is not None
    assert len(rel.provenance) == 2, "Multiple evidence sources must be preserved"
    doc_ids = {p.source_document_id for p in rel.provenance}
    assert doc_ids == {"doc1", "doc2"}


def test_4_reingestion_deduplication(tmp_path):
    store, relmgr, resolver, _ = _setup(tmp_path)
    e1 = resolver.resolve(_cand("EEPROM", "Memory")).entity
    e2 = resolver.resolve(_cand("I2C", "Interface")).entity

    prov = Provenance(source_document_id="doc1", chunk_id="c1", source_text="EEPROM uses I2C.")

    relmgr.assert_relationship(e1.id, e2.id, "USES_INTERFACE", prov=prov)
    rel = relmgr.assert_relationship(e1.id, e2.id, "USES_INTERFACE", prov=prov)

    assert len(rel.provenance) == 1, "Re-ingesting unchanged document must not duplicate identical provenance"


def test_5_entity_canonicalization_mentions(tmp_path):
    _, _, resolver, _ = _setup(tmp_path)
    c1 = _cand("STM32 MCU", "Microcontroller", doc_id="docA", chunk_id="cA1")
    c2 = _cand("STM32L496VGT6", "Microcontroller", doc_id="docB", chunk_id="cB2")

    d1 = resolver.resolve(c1)
    d2 = resolver.resolve(c2)

    ent = d2.entity
    assert ent is not None
    mentions = getattr(ent, "source_mentions", [])
    assert len(mentions) >= 1
    assert any(m.original_text == "STM32L496VGT6" for m in mentions)


def test_6_spreadsheet_provenance(tmp_path):
    store, relmgr, resolver, _ = _setup(tmp_path)
    prov = Provenance(
        source_document_id="bom.xlsx",
        document_title="BOM Workbook",
        sheet_name="Sheet1",
        row_number=42,
        column_name="Part Number",
        source_text="Row 42: CR120 | STM32L496VGT6 | Microcontroller",
        extraction_method="table:row"
    )
    e1 = resolver.resolve(_cand("CR120", "Product")).entity
    e2 = resolver.resolve(_cand("STM32L496VGT6", "Component")).entity

    rel = relmgr.assert_relationship(e1.id, e2.id, "HAS_COMPONENT", prov=prov)
    assert rel is not None
    p = rel.provenance[0]
    assert p.sheet_name == "Sheet1"
    assert p.row_number == 42
    assert p.column_name == "Part Number"


def test_7_pdf_provenance(tmp_path):
    store, relmgr, resolver, _ = _setup(tmp_path)
    prov = Provenance(
        source_document_id="manual.pdf",
        page=5,
        chunk_id="pdf_chunk_5",
        source_text="The MCU communicates with the sensor over I2C on page 5.",
        parser_name="pypdf",
        extraction_method="PDF_TEXT"
    )
    e1 = resolver.resolve(_cand("MCU", "Component")).entity
    e2 = resolver.resolve(_cand("Sensor", "Component")).entity

    rel = relmgr.assert_relationship(e1.id, e2.id, "COMMUNICATES_WITH", prov=prov)
    assert rel is not None
    p = rel.provenance[0]
    assert p.page == 5
    assert p.extraction_method == "PDF_TEXT"
    assert p.source_text != ""


def test_8_version_history_provenance(tmp_path):
    store, relmgr, resolver, _ = _setup(tmp_path)
    e1 = resolver.resolve(_cand("SystemA", "System")).entity
    e2 = resolver.resolve(_cand("ModuleB", "Component")).entity

    prov_v1 = Provenance(source_document_id="doc1", document_version="1.0", chunk_id="c1", source_text="v1 spec fact.")
    prov_v2 = Provenance(source_document_id="doc1", document_version="2.0", chunk_id="c1_v2", source_text="v2 spec updated fact.")

    relmgr.assert_relationship(e1.id, e2.id, "HAS_COMPONENT", prov=prov_v1)
    rel = relmgr.assert_relationship(e1.id, e2.id, "HAS_COMPONENT", prov=prov_v2)

    assert rel is not None
    assert len(rel.provenance) == 2
    versions = {p.document_version for p in rel.provenance}
    assert versions == {"1.0", "2.0"}
