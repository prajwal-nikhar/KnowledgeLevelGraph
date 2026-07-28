"""Pipeline configuration. Pure values, no product-specific content."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class PipelineConfig:
    """Tunables for ingestion / extraction / resolution.

    All thresholds are global. Domain knowledge lives in domain packs,
    not here.
    """

    # --- workspace locations -------------------------------------------------
    data_dir: Path = Path("data/incoming")
    graph_path: Path = Path("data/graph.json")
    proposals_path: Path = Path("data/ontology_proposals.jsonl")
    report_path: Path = Path("data/ingestion_report.json")

    # --- chunking ------------------------------------------------------------
    chunk_max_chars: int = 1800
    chunk_overlap_paragraphs: int = 0  # keep chunk boundaries clean by default

    # --- classification ------------------------------------------------------
    doctype_min_confidence: float = 0.30  # below -> "Unknown/Other"

    # --- extraction ----------------------------------------------------------
    min_entity_confidence: float = 0.35
    min_relationship_confidence: float = 0.35
    evidence_snippet_chars: int = 320     # truncation for provenance source_text

    # --- entity resolution ----------------------------------------------------
    sim_high: float = 0.86   # embedding sim needed *with* corroboration to merge
    sim_low: float = 0.70    # below -> not even a suggestion
    part_number_merge_confidence: float = 0.85
    alias_merge_confidence: float = 0.95
    normalized_merge_confidence: float = 0.95

    # --- ontology proposals ---------------------------------------------------
    proposal_min_occurrences: int = 1    # record a proposal the first time seen

    # --- versioning -----------------------------------------------------------
    # predicates treated as single-valued per subject: re-assertion by a newer
    # document version supersedes the previous one (history preserved).
    single_valued_rels: list[str] = field(default_factory=lambda: ["USES"])

    # --- retrieval ------------------------------------------------------------
    vector_top_k: int = 8
    graph_expand_depth: int = 2
    retrieval_vector_top_k: int = 5
    retrieval_graph_depth: int = 2
    retrieval_hybrid_weights: dict[str, float] = field(default_factory=lambda: {
        "vector": 0.4, "entity": 0.2, "graph": 0.2, "provenance": 0.2,
    })
    retrieval_active_version_boost: float = 1.15

    # --- domain packs to activate (names registered in ontology.domains) -----
    domain_packs: list[str] = field(default_factory=lambda: [
        "embedded_systems", "software", "automotive",
    ])
