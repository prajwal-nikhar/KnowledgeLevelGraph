"""Extraction: generic cues, definitions, standards, requirements,
relationship direction (flip), and dynamic concept proposals."""
from __future__ import annotations

from pathlib import Path

from kg.config import PipelineConfig
from kg.extract import EntityExtractor, RelationshipExtractor, RequirementExtractor
from kg.ingest import build_structure, chunk_document, get_adapter
from kg.models import CandidateEntity, ChunkRecord, DocumentNode, Provenance, stable_id
from kg.ontology import OntologyRegistry
from kg.ontology.domains import BUILTIN_PACKS
from kg.ontology.registry import ProposalStore


def _setup(tmp_path):
    cfg = PipelineConfig()
    reg = OntologyRegistry()
    for f in BUILTIN_PACKS.values():
        reg.register_pack(f())
    props = ProposalStore(tmp_path / "p.jsonl")
    return cfg, reg, props


def _doc_and_chunks(path: Path):
    parsed = get_adapter("docx").parse(path)
    parsed.title = parsed.guess_title()
    doc = DocumentNode(id=stable_id("doc", str(path)), title=parsed.title,
                       version="1.0", path=str(path), checksum="x")
    structure = build_structure(parsed)
    _secs, chunks = chunk_document(doc.id, structure)
    return doc, chunks


def test_definitions_and_typing(tmp_path, dataset_dir):
    cfg, reg, _props = _setup(tmp_path)
    doc, chunks = _doc_and_chunks(dataset_dir / "02_HC1_HardwareDesign.docx")
    cands = EntityExtractor(reg, cfg).extract(chunks, doc)
    by_name = {c.name: c for c in cands}
    assert by_name["TMP117"].proposed_type == "Sensor"
    assert by_name["I2C"].proposed_type == "Protocol"
    assert by_name["M24C64 EEPROM"].proposed_type == "Memory"
    assert by_name["Controller Mode"].proposed_type == "Function"
    assert by_name["Remote Mode"].proposed_type == "Function"
    # acronym pair: expansion named, acronym captured as alias
    ems = by_name.get("Energy Management System")
    assert ems is not None and ems.proposed_type == "System"
    assert "EMS" in ems.aliases
    # standards reference
    std = [c for c in cands if c.proposed_type == "Standard"]
    assert any(c.name == "ISO 16750" for c in std)


def test_dynamic_concept_proposal(tmp_path, dataset_dir):
    cfg, reg, props = _setup(tmp_path)
    doc, chunks = _doc_and_chunks(dataset_dir / "02_HC1_HardwareDesign.docx")
    EntityExtractor(reg, cfg, props).extract(chunks, doc)
    pending = {p.proposed_name for p in props.pending()}
    assert "Diffractometer" in pending          # discovered, not hard-coded
    # and it is NOT in the ontology until approved
    assert not reg.has_node_type("Diffractometer")


def test_requirement_extraction(tmp_path, dataset_dir):
    cfg, reg, _ = _setup(tmp_path)
    doc, chunks = _doc_and_chunks(dataset_dir / "01_HC1_Requirements_Rev1.docx")
    doc.doc_type = "Requirements Specification"
    reqs, keys = RequirementExtractor(cfg).extract(chunks, doc)
    assert "REQ-HC-001" in keys
    r = next(r for r in reqs if r.properties["req_key"] == "REQ-HC-001")
    assert r.proposed_type == "Requirement"
    assert r.properties["modal"] == "mandatory"
    assert "temperature" in r.properties["requirement_text"].lower()
    # requirement ids excluded from generic entities
    cands = EntityExtractor(reg, cfg).extract(chunks, doc, exclude_ids=keys)
    assert not any(c.name.upper() in keys for c in cands)


def test_relationship_direction_and_flip(tmp_path, dataset_dir):
    cfg, reg, _ = _setup(tmp_path)
    doc, chunks = _doc_and_chunks(dataset_dir / "03_HC1_TestSpecification.docx")
    cands = EntityExtractor(reg, cfg).extract(chunks, doc)
    rels = RelationshipExtractor(reg, cfg).extract(chunks, doc, cands)
    triples = {(r.source_name, r.rel_type, r.target_name) for r in rels}
    # "TC45 validates ... the TMP117" → TMP117 TESTED_BY TC45
    assert ("TMP117", "TESTED_BY", "TC45") in triples


def test_table_requirement_rows(tmp_path, dataset_dir):
    cfg, reg, _ = _setup(tmp_path)
    parsed = get_adapter("xlsx").parse(dataset_dir / "04_HC1_Requirement_Matrix.xlsx")
    parsed.title = parsed.guess_title()
    doc = DocumentNode(id=stable_id("doc", "matrix"), title=parsed.title,
                       doc_type="Requirement Matrix")
    _secs, chunks = chunk_document(doc.id, build_structure(parsed))
    reqs, keys = RequirementExtractor(cfg).extract(chunks, doc)
    assert {"REQ-HC-001", "REQ-HC-002"} <= keys
    cands = EntityExtractor(reg, cfg).extract(chunks, doc, exclude_ids=keys)
    types = {c.name: c.proposed_type for c in cands if c.proposed_type}
    assert types.get("TC45") == "TestCase"
    assert types.get("TC47") == "TestCase"
    assert types.get("ISO 16750") == "Standard"
    rels = RelationshipExtractor(reg, cfg).extract(chunks, doc, cands + reqs)
    triples = {(r.source_name, r.rel_type, r.target_name) for r in rels}
    assert ("REQ-HC-001", "TESTED_BY", "TC45") in triples
    assert ("REQ-HC-001", "COMPLIES_WITH", "ISO 16750") in triples


def test_relationship_normalization(tmp_path):
    cfg, reg, _ = _setup(tmp_path)
    ext = RelationshipExtractor(reg, cfg)
    doc = DocumentNode(id="doc1", title="Spec")
    prov = Provenance(source_document_id="doc1")

    # 1. uses -> USES
    assert reg.normalize_rel("uses")[0] == "USES"
    # 2. utilizes -> USES
    assert reg.normalize_rel("utilizes")[0] == "USES"
    # 3. connected to -> CONNECTED_TO
    assert reg.normalize_rel("connected to")[0] == "CONNECTED_TO"
    # 4. described in -> DESCRIBED_IN
    assert reg.normalize_rel("described in")[0] == "DESCRIBED_IN"
    # 5. complies with -> COMPLIES_WITH
    assert reg.normalize_rel("complies with")[0] == "COMPLIES_WITH"
    # 6. implements requirement -> IMPLEMENTS / SATISFIES
    assert reg.normalize_rel("implements requirement")[0] in {"IMPLEMENTS", "SATISFIES"}

    # 7. communicates via I2C -> USES_INTERFACE
    text = "The EEPROM communicates via I2C with MCU."
    cands = [CandidateEntity(name="EEPROM", provenance=prov), CandidateEntity(name="I2C", provenance=prov)]
    chunk = ChunkRecord(id="c1", document_id="doc1", text=text, kind="paragraph")
    rels = ext.extract([chunk], doc, cands)
    assert any(r.rel_type == "USES_INTERFACE" and r.source_name == "EEPROM" and r.target_name == "I2C" for r in rels)


def test_invalid_relationship_filtering(tmp_path):
    cfg, reg, props = _setup(tmp_path)
    ext = RelationshipExtractor(reg, cfg, proposals=props)
    doc = DocumentNode(id="doc1", title="Spec")
    prov = Provenance(source_document_id="doc1")

    bad_phrases = [
        "where",
        "available",
        "msec but",
        "longkeypressduration lc",
        "continuous touch button press from",
        "qr code way labelling through",
    ]

    for phrase in bad_phrases:
        text = f"EntityA {phrase} EntityB"
        mentions = [(0, 7, "EntityA"), (len(text) - 7, len(text), "EntityB")]
        rels = ext._discover(text, mentions, prov)
        # Should not create any proposal with the bad phrase
        pending_names = [p.proposed_name for p in props.pending()]
        for name in pending_names:
            assert phrase.upper().replace(" ", "_") not in name
            assert name not in {"WHERE", "AVAILABLE", "MSEC_BUT", "LONGKEYPRESSDURATION_LC",
                                "CONTINUOUS_TOUCH_BUTTON_PRESS_FROM", "QR_CODE_WAY_LABELLING_THROUGH"}
        # Edge emitted must be fallback RELATED_TO
        assert all(r.rel_type in {"RELATED_TO", "USES", "CONNECTED_TO", "USES_INTERFACE"} for r in rels)


def test_unknown_legitimate_relationship_becomes_pending_proposal(tmp_path):
    cfg, reg, props = _setup(tmp_path)
    ext = RelationshipExtractor(reg, cfg, proposals=props)
    doc = DocumentNode(id="doc1", title="Spec")
    prov = Provenance(source_document_id="doc1")

    text = "SensorA mounts onto SensorB"
    mentions = [(0, 7, "SensorA"), (20, 27, "SensorB")]
    rels = ext._discover(text, mentions, prov)

    # Must be pending proposal
    pending = [p.proposed_name for p in props.pending()]
    assert "MOUNTS_ONTO" in pending
    # And NOT automatically in the ontology registry until approved
    assert not reg.normalize_rel("MOUNTS_ONTO")[0]

