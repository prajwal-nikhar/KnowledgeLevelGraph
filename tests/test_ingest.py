"""Format detection, adapters, classification, structure, chunking."""
from __future__ import annotations

from kg.ingest import (
    DocumentClassifier,
    build_structure,
    chunk_document,
    detect_format,
    get_adapter,
)
from kg.ingest.classify import extract_generic_metadata
from kg.models import stable_id


def test_detect_formats(dataset_dir):
    assert detect_format(dataset_dir / "01_HC1_Requirements_Rev1.docx") == "docx"
    assert detect_format(dataset_dir / "04_HC1_Requirement_Matrix.xlsx") == "xlsx"
    assert detect_format(dataset_dir / "07_notes.txt") == "text"


def test_detect_formats_by_content(tmp_path):
    pdf_like = tmp_path / "fake.txt"
    pdf_like.write_bytes(b"%PDF-1.4 nonsense")
    assert detect_format(pdf_like) == "pdf"          # magic bytes win
    weird = tmp_path / "data.zzz"
    weird.write_text("plain readable prose\n", encoding="utf-8")
    assert detect_format(weird) == "text"            # readable text still ingests
    blob = tmp_path / "blob.bin"
    blob.write_bytes(bytes(range(256)))
    assert detect_format(blob) == "binary"


def test_unsupported_format_still_ingests(tmp_path):
    blob = tmp_path / "blob.bin"
    blob.write_bytes(bytes(range(256)))
    parsed = get_adapter("binary").parse(blob)
    assert parsed.parse_status == "degraded"          # never rejected
    assert parsed.notes


def test_classifier_known_types(dataset_dir):
    clf = DocumentClassifier()
    cases = {
        "01_HC1_Requirements_Rev1.docx": "Requirements Specification",
        "02_HC1_HardwareDesign.docx": None,       # Design vs Hardware — either ok
        "03_HC1_TestSpecification.docx": "Test Specification",
        "04_HC1_Requirement_Matrix.xlsx": "Requirement Matrix",
        "07_notes.txt": "Unknown/Other",
    }
    for fname, expected in cases.items():
        fmt = detect_format(dataset_dir / fname)
        parsed = get_adapter(fmt).parse(dataset_dir / fname)
        parsed.title = parsed.guess_title()
        dtype, conf, _ = clf.classify(parsed, fname)
        if expected is None:
            assert dtype in {"Design Specification", "Hardware Specification"}
        else:
            assert dtype == expected, f"{fname}: got {dtype} ({conf:.2f})"
        assert 0.0 <= conf <= 1.0


def test_classifier_is_extensible():
    clf = DocumentClassifier()
    from kg.ingest.classify import DocTypeRule
    clf.register_rule(DocTypeRule(
        "Safety Case", title_terms=["safety case"],
        content_terms=["hazard", "asil", "safety goal"]))
    from kg.ingest.adapters import ParsedDocument, Block
    parsed = ParsedDocument(path="x.docx", format="docx",
                            title="System Safety Case",
                            blocks=[Block("paragraph", "hazard analysis and "
                                                       "safety goals with ASIL "
                                                       "classification")])
    dtype, conf, _ = clf.classify(parsed, "safety_case.docx")
    assert dtype == "Safety Case"


def test_generic_metadata_extraction(dataset_dir):
    parsed = get_adapter("docx").parse(dataset_dir / "01_HC1_Requirements_Rev1.docx")
    parsed.title = parsed.guess_title()
    meta = extract_generic_metadata(parsed, "01_HC1_Requirements_Rev1.docx")
    assert meta.get("version") == "1.0"
    assert meta.get("doc_number") == "HC-REQ-001"


def test_structure_and_chunks(dataset_dir):
    parsed = get_adapter("docx").parse(dataset_dir / "02_HC1_HardwareDesign.docx")
    structure = build_structure(parsed)
    assert structure.has_real_headings
    titles = {s.title for s in structure.sections}
    assert "Processing" in titles and "Sensing" in titles
    doc_id = stable_id("doc", "test")
    sections, chunks = chunk_document(doc_id, structure)
    assert chunks
    assert all(c.document_id == doc_id for c in chunks)
    # stable ids → re-chunking yields identical ids (idempotency)
    _s2, chunks2 = chunk_document(doc_id, structure)
    assert [c.id for c in chunks] == [c.id for c in chunks2]


def test_xlsx_table_chunks(dataset_dir):
    parsed = get_adapter("xlsx").parse(dataset_dir / "04_HC1_Requirement_Matrix.xlsx")
    structure = build_structure(parsed)
    _, chunks = chunk_document(stable_id("doc", "mx"), structure)
    table_chunks = [c for c in chunks if c.kind == "table_row"]
    assert table_chunks
    assert "Requirement ID" in table_chunks[0].metadata["header"] or \
        "requirement id" in [h.lower() for h in table_chunks[0].metadata["header"]]


def test_table_short_row_entities(tmp_path):
    from kg.extract.entities import EntityExtractor
    from kg.models import ChunkRecord, Provenance, DocumentNode
    from kg.ontology.registry import OntologyRegistry, ProposalStore
    from kg.config import PipelineConfig

    reg = OntologyRegistry()
    config = PipelineConfig()
    proposals = ProposalStore(tmp_path / "proposals.jsonl")
    ext = EntityExtractor(reg, config, proposals)

    doc = DocumentNode(id="doc1", title="Test Doc")
    prov = Provenance(source_document_id="doc1")
    # Header has 4 columns: component, type, description, notes
    # Row line only has 2 cells
    chunk = ChunkRecord(
        id="c1", document_id="doc1", kind="table_row",
        text="Component-A | Sensor",
        metadata={"header": ["component", "type", "description", "notes"]}
    )
    entities = ext._from_table(chunk, prov, doc, set())
    assert len(entities) >= 1
    assert entities[0].name == "Component-A"


def test_docx_xml_fallback(dataset_dir):
    from kg.ingest.adapters import DocxAdapter
    adapter = DocxAdapter()
    parsed = adapter._parse_xml_fallback(dataset_dir / "01_HC1_Requirements_Rev1.docx")
    assert parsed.format == "docx"
    assert parsed.blocks

