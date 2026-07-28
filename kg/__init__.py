"""Document-agnostic engineering knowledge-graph pipeline.

Core principles:
  * No product/project/document-specific names in schema or extraction logic.
  * Two-layer ontology (core + domain packs) with governed extension.
  * Every fact carries provenance. Facts are never overwritten — superseded.
"""

__version__ = "0.1.0"
EXTRACTOR_VERSION = __version__
