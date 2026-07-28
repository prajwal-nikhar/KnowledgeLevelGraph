from .formats import detect_format
from .adapters import get_adapter, ParsedDocument, Block
from .classify import DocumentClassifier, extract_generic_metadata, DEFAULT_RULES
from .structure import build_structure, StructuredSection
from .chunking import chunk_document

__all__ = [
    "detect_format", "get_adapter", "ParsedDocument", "Block",
    "DocumentClassifier", "extract_generic_metadata", "DEFAULT_RULES",
    "build_structure", "StructuredSection", "chunk_document",
]
