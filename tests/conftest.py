"""Shared fixtures: build the synthetic dataset once, ingest into a temp
graph, and hand out ready pipeline objects."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from examples.make_sample_dataset import build  # noqa: E402
from kg.config import PipelineConfig  # noqa: E402
from kg.pipeline import IngestionPipeline  # noqa: E402


@pytest.fixture(scope="session")
def dataset_dir(tmp_path_factory) -> Path:
    return build(tmp_path_factory.mktemp("dataset"))


@pytest.fixture(scope="session")
def pipeline(dataset_dir, tmp_path_factory) -> IngestionPipeline:
    data = tmp_path_factory.mktemp("run")
    cfg = PipelineConfig(
        graph_path=data / "graph.json",
        proposals_path=data / "proposals.jsonl",
        report_path=data / "report.json",
    )
    pipe = IngestionPipeline(cfg)
    pipe.ingest_path(dataset_dir)
    return pipe


def rels_by_names(store, src=None, rel=None, tgt=None):
    """Find engineering relationships by endpoint names / type."""
    out = []
    for r in store.iter_relationships():
        s_ent = store.get_entity(r.source_id)
        s_doc = store.get_document(r.source_id) if not s_ent else None
        s_names = ({s_ent.canonical_name} | set(s_ent.aliases)) if s_ent else {r.source_id}
        s_name = src if (src and src in s_names) else (s_ent.canonical_name if s_ent else (s_doc.title if s_doc else r.source_id))

        t_ent = store.get_entity(r.target_id)
        t_doc = store.get_document(r.target_id) if not t_ent else None
        t_names = ({t_ent.canonical_name} | set(t_ent.aliases)) if t_ent else {r.target_id}
        t_name = tgt if (tgt and tgt in t_names) else (t_ent.canonical_name if t_ent else (t_doc.title if t_doc else r.target_id))

        if src and src not in s_names:
            continue
        if tgt and tgt not in t_names:
            continue
        if rel and r.rel_type != rel:
            continue
        out.append((s_name, r.rel_type, t_name, r))
    return out
