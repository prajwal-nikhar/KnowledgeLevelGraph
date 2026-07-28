"""Command line interface.

  python -m kg.cli ingest data/incoming [--force]
  python -m kg.cli stats
  python -m kg.cli query "temperature sensor" [--depth 2]
  python -m kg.cli path "A" "B"
  python -m kg.cli latest ENTITY REL | history ENTITY REL
  python -m kg.cli diff DOC_ID_OLD DOC_ID_NEW
  python -m kg.cli context "how is temperature measured?"
  python -m kg.cli proposals [--approve N] | suggestions
  python -m kg.cli audit
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import PipelineConfig
from .pipeline import IngestionPipeline


def _print(obj) -> None:
    print(json.dumps(obj, indent=2, default=str))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="kg", description=__doc__)
    ap.add_argument("--graph", default=str(PipelineConfig.graph_path),
                    help="graph JSON path")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("ingest", help="ingest a file or directory")
    p.add_argument("path")
    p.add_argument("--force", action="store_true",
                   help="re-ingest even unchanged files")

    sub.add_parser("stats")
    q = sub.add_parser("query")
    q.add_argument("text")
    q.add_argument("--depth", type=int, default=2)

    pth = sub.add_parser("path")
    pth.add_argument("a")
    pth.add_argument("b")

    for name in ("latest", "history"):
        sp = sub.add_parser(name)
        sp.add_argument("entity")
        sp.add_argument("rel")

    d = sub.add_parser("diff")
    d.add_argument("doc_old")
    d.add_argument("doc_new")

    c = sub.add_parser("context")
    c.add_argument("query")
    c.add_argument("--k", type=int, default=8)

    pr = sub.add_parser("proposals")
    pr.add_argument("--approve", type=int, default=None,
                    help="approve pending proposal #N (1-based)")

    sub.add_parser("suggestions")
    sub.add_parser("audit")
    sub.add_parser("documents")

    ev = sub.add_parser("evaluate", help="evaluate graph against golden dataset")
    ev.add_argument("golden_dir", nargs="?", default="tests/golden",
                    help="path to golden dataset directory")

    gs = sub.add_parser("golden-sample", help="export candidate sample for annotation")
    gs.add_argument("--count", type=int, default=50)
    gs.add_argument("--output", default="tests/golden/candidates.json")

    es = sub.add_parser("evaluation-sample", help="export stratified sample for human review")
    es.add_argument("--entities", type=int, default=50, help="number of entity candidates")
    es.add_argument("--relationships", type=int, default=100, help="number of relationship candidates")
    es.add_argument("--output", default="tests/golden/evaluation_sample.json")

    ej = sub.add_parser("evaluation-judge", help="perform AI evidence triage on evaluation sample")
    ej.add_argument("sample_file", nargs="?", default="tests/golden/evaluation_sample.json",
                    help="path to evaluation sample JSON file")

    er = sub.add_parser("evaluation-review", help="export candidates requiring human review")
    er.add_argument("sample_file", nargs="?", default="tests/golden/evaluation_sample.json",
                    help="path to judged evaluation sample JSON file")
    er.add_argument("--output", default="tests/golden/human_review_queue.json",
                    help="output path for human review queue")

    ecs = sub.add_parser("evaluation-calibration-sample", help="generate human calibration sample")
    ecs.add_argument("sample_file", nargs="?", default="tests/golden/evaluation_sample.json",
                     help="path to judged evaluation sample JSON file")
    ecs.add_argument("--output", default="tests/golden/calibration_sample.json",
                     help="output path for calibration sample JSON file")
    ecs.add_argument("--count", type=int, default=20, help="target sample size")
    ecs.add_argument("--seed", type=int, default=42, help="random seed for sampling")

    ec = sub.add_parser("evaluation-calibrate", help="analyze human calibration sample verdicts")
    ec.add_argument("sample_file", nargs="?", default="tests/golden/calibration_sample.json",
                    help="path to human-labeled calibration sample JSON file")

    rv = sub.add_parser("retrieve-vector", help="retrieve most relevant chunks via vector index")
    rv.add_argument("query")
    rv.add_argument("--top-k", type=int, default=5)

    rg = sub.add_parser("retrieve-graph", help="retrieve relevant entities, relationships, and provenance via graph")
    rg.add_argument("query")
    rg.add_argument("--depth", type=int, default=2)
    rg.add_argument("--top-k", type=int, default=5)

    rh = sub.add_parser("retrieve-hybrid", help="retrieve relevant evidence using vector + graph hybrid search")
    rh.add_argument("query")
    rh.add_argument("--top-k", type=int, default=5)
    rh.add_argument("--depth", type=int, default=2)

    er_cmd = sub.add_parser("evaluate-retrieval", help="evaluate vector, graph, and hybrid retrieval against golden dataset")
    er_cmd.add_argument("queries_file", nargs="?", default="tests/golden/retrieval_queries.json")
    er_cmd.add_argument("--top-k", type=int, default=5)

    args = ap.parse_args(argv)
    cfg = PipelineConfig(graph_path=Path(args.graph))
    pipe = IngestionPipeline(cfg)

    if args.cmd == "ingest":
        result = pipe.ingest_path(args.path, force=args.force)
        _print(result)
        return 0

    if args.cmd == "stats":
        _print(pipe.summary())
        return 0

    from .retrieve.graph_query import GraphQuery
    gq = GraphQuery(pipe.store, pipe.registry)

    if args.cmd == "query":
        ents = gq.find_entities(args.text)
        if not ents:
            print("no entity match")
            return 1
        out = []
        for e in ents[:3]:
            sub = gq.subgraph(e.id, depth=args.depth)
            out.append({
                "entity": e.canonical_name, "type": e.entity_type,
                "neighbors": len(sub["nodes"]),
                "edges": [
                    {"s": _name(pipe, r.source_id), "rel": r.rel_type,
                     "t": _name(pipe, r.target_id), "status": r.status}
                    for r in sub["edges"][:40]]})
        _print(out)
        return 0

    if args.cmd == "path":
        a = gq.find_entities(args.a)
        b = gq.find_entities(args.b)
        if not a or not b:
            print("entity not found")
            return 1
        paths = gq.paths_between(a[0].id, b[0].id)
        _print([[_name(pipe, n) for n in p] for p in paths])
        return 0

    if args.cmd in {"latest", "history"}:
        ents = gq.find_entities(args.entity)
        if not ents:
            print("entity not found")
            return 1
        fn = gq.latest if args.cmd == "latest" else gq.history
        rels = fn(ents[0].id, args.rel)
        _print([{"rel": r.rel_type, "target": _name(pipe, r.target_id),
                 "status": r.status, "valid_from": r.valid_from,
                 "superseded_by": r.superseded_by,
                 "evidence": (r.provenance[-1].source_text[:200]
                              if r.provenance else None)}
                for r in rels])
        return 0

    if args.cmd == "diff":
        _print(gq.what_changed(args.doc_old, args.doc_new))
        return 0

    if args.cmd == "context":
        from .retrieve.hybrid import HybridRetriever
        hr = HybridRetriever(pipe.store, pipe.registry, pipe.vector, cfg)
        ctx = hr.build_context(args.query, top_k=args.k)
        print(hr.format_for_llm(ctx))
        return 0

    if args.cmd == "proposals":
        pending = pipe.proposals.pending()
        if args.approve is None:
            _print([{"#": i + 1, "kind": p.kind, "name": p.proposed_name,
                     "meaning": p.meaning, "occurrences": p.occurrences}
                    for i, p in enumerate(pending)])
            return 0
        if 1 <= args.approve <= len(pending):
            p = pending[args.approve - 1]
            pipe.registry.approve(p)
            pipe.proposals.put(p)
            print(f"approved '{p.proposed_name}' → ontology extended")
            return 0
        print("invalid index")
        return 1

    if args.cmd == "suggestions":
        _print([{"a": _name(pipe, s.entity_a_id), "b": _name(pipe, s.entity_b_id),
                 "similarity": s.similarity, "reason": s.reason}
                for s in pipe.store.merge_suggestions()])
        return 0

    if args.cmd == "audit":
        rep = pipe.validator.validate_graph(pipe.store)
        _print({"ok": rep.ok,
                "issues": [i.model_dump() for i in rep.issues[:100]]})
        return 0 if rep.ok else 1

    if args.cmd == "documents":
        _print([{"id": d.id, "title": d.title, "type": d.doc_type,
                 "version": d.version, "format": d.format,
                 "status": d.status, "parse": d.parse_status}
                for d in pipe.store.iter_documents()])
        return 0

    if args.cmd == "evaluate":
        from .eval import GoldenDataset, GoldenEvaluator
        golden = GoldenDataset.load(args.golden_dir)
        evaluator = GoldenEvaluator(golden)
        results = evaluator.evaluate(pipe.store)
        _print(results)
        return 0

    if args.cmd == "retrieve-vector":
        res = pipe.vector.retrieve_vector(args.query, top_k=args.top_k, store=pipe.store)
        _print(res.model_dump())
        return 0

    if args.cmd == "retrieve-graph":
        res = gq.retrieve_graph(args.query, depth=args.depth, top_k=args.top_k)
        _print(res.model_dump())
        return 0

    if args.cmd == "retrieve-hybrid":
        from .retrieve.hybrid import HybridRetriever
        hr = HybridRetriever(pipe.store, pipe.registry, pipe.vector, cfg)
        res = hr.retrieve_hybrid(args.query, top_k=args.top_k, depth=args.depth)
        _print(res.model_dump())
        return 0

    if args.cmd == "evaluate-retrieval":
        from .eval import RetrievalEvaluator
        evaluator = RetrievalEvaluator(pipe)
        results = evaluator.evaluate_queries(args.queries_file, top_k=args.top_k)
        _print(results)
        return 0

    if args.cmd == "golden-sample":
        from .eval import GoldenSampler
        sampled = GoldenSampler.sample(pipe.store, count=args.count)
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(sampled, f, indent=2)
        print(f"Exported {len(sampled.get('unverified_candidate_entities', []))} candidate entities & {len(sampled.get('unverified_candidate_relationships', []))} candidate relationships to {out_path}")
        return 0

    if args.cmd == "evaluation-sample":
        from .eval import GoldenSampler
        result = GoldenSampler.evaluation_sample(
            pipe.store,
            entity_count=args.entities,
            relationship_count=args.relationships,
        )
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=2)
        ent_diag = result["entity_diagnostics"]
        rel_diag = result["relationship_diagnostics"]
        print(f"Entity candidates: requested={ent_diag['requested']}, "
              f"eligible={ent_diag['eligible']}, exported={ent_diag['exported']}")
        print(f"Relationship candidates: requested={rel_diag['requested']}, "
              f"eligible={rel_diag['eligible']}, exported={rel_diag['exported']}")
        if ent_diag["reason_if_less_than_requested"]:
            print(f"  Entity note: {ent_diag['reason_if_less_than_requested']}")
        if rel_diag["reason_if_less_than_requested"]:
            print(f"  Relationship note: {rel_diag['reason_if_less_than_requested']}")
        print(f"Exported to {out_path}")
        return 0

    if args.cmd == "evaluation-judge":
        from .eval import EvidenceJudge, JudgeAudit, summarize_judgements
        sample_path = Path(args.sample_file)
        if not sample_path.exists():
            print(f"Sample file not found: {sample_path}")
            return 1

        with open(sample_path, encoding="utf-8") as f:
            sample_data = json.load(f)

        judge = EvidenceJudge()
        judged = judge.judge_sample(sample_data)

        with open(sample_path, "w", encoding="utf-8") as f:
            json.dump(judged, f, indent=2)

        summary = summarize_judgements(judged)
        audit = JudgeAudit.compare(judged)

        tot = summary["total"]
        ent = summary["entities"]
        rel = summary["relationships"]

        print(f"Total candidates: {tot['total']}")
        print(f"  AI_CORRECT: {tot['AI_CORRECT']}")
        print(f"  AI_INCORRECT: {tot['AI_INCORRECT']}")
        print(f"  AI_UNCERTAIN: {tot['AI_UNCERTAIN']}")
        print(f"  High confidence: {tot['high_confidence']}")
        print()
        print("EVIDENCE SUPPORT BREAKDOWN:")
        for k, v in tot['evidence_support'].items():
            print(f"  {k}: {v}")
        print()
        print("UNCERTAINTY REASONS BREAKDOWN:")
        if tot['uncertainty_reasons']:
            for k, v in tot['uncertainty_reasons'].items():
                print(f"  {k}: {v}")
        else:
            print("  (None)")
        print()
        print(f"ENTITY results:")
        print(f"  Total: {ent['total']}")
        print(f"  AI_CORRECT: {ent['AI_CORRECT']}")
        print(f"  AI_INCORRECT: {ent['AI_INCORRECT']}")
        print(f"  AI_UNCERTAIN: {ent['AI_UNCERTAIN']}")
        print(f"  High confidence: {ent['high_confidence']}")
        print()
        print(f"RELATIONSHIP results:")
        print(f"  Total: {rel['total']}")
        print(f"  AI_CORRECT: {rel['AI_CORRECT']}")
        print(f"  AI_INCORRECT: {rel['AI_INCORRECT']}")
        print(f"  AI_UNCERTAIN: {rel['AI_UNCERTAIN']}")
        print(f"  High confidence: {rel['high_confidence']}")

        if audit["total_reviewed"] > 0:
            print()
            print(f"AUDIT OF AI JUDGE (against {audit['total_reviewed']} human-reviewed items):")
            print(f"  AI agreement rate: {audit['agreement_rate']}")
            print(f"  AI false-positive judgement rate: {audit['ai_false_positive_rate']}")
            print(f"  AI false-negative judgement rate: {audit['ai_false_negative_rate']}")
            print(f"  AI-estimated precision: {audit['ai_estimated_precision']}")
            print(f"  Human-validated precision: {audit['human_validated_precision']}")

        print(f"\nUpdated {sample_path} with AI verdicts.")
        return 0

    if args.cmd == "evaluation-review":
        from .eval import ReviewQueue
        sample_path = Path(args.sample_file)
        if not sample_path.exists():
            print(f"Sample file not found: {sample_path}")
            return 1

        with open(sample_path, encoding="utf-8") as f:
            sample_data = json.load(f)

        rq = ReviewQueue()
        queue = rq.build(sample_data)

        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(queue, f, indent=2)

        e_diag = queue["entity_review_diagnostics"]
        r_diag = queue["relationship_review_diagnostics"]
        total_req = e_diag["total_requiring_review"] + r_diag["total_requiring_review"]

        print(f"Human Review Queue generated:")
        print(f"  Entity candidates requiring review: {e_diag['total_requiring_review']} (out of {e_diag['total_candidates']})")
        print(f"  Relationship candidates requiring review: {r_diag['total_requiring_review']} (out of {r_diag['total_candidates']})")
        print(f"  Total items requiring human review: {total_req}")
        print(f"Exported queue to {out_path}")
        return 0

    if args.cmd == "evaluation-calibration-sample":
        from .eval import CalibrationSampler
        sample_path = Path(args.sample_file)
        if not sample_path.exists():
            print(f"Sample file not found: {sample_path}")
            return 1

        with open(sample_path, encoding="utf-8") as f:
            sample_data = json.load(f)

        cal_result = CalibrationSampler.sample(
            sample_data,
            target_count=args.count,
            seed=args.seed,
        )

        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(cal_result, f, indent=2)

        diag = cal_result["diagnostics"]
        print(f"Human Calibration Sample generated:")
        print(f"  Total candidates sampled: {diag['total_sampled']} (target: {args.count}, seed: {args.seed})")
        print(f"  Verdict breakdown: {diag['verdict_counts']}")
        print(f"  Type breakdown: {diag['type_counts']}")
        print(f"  Uncertainty reasons included: {', '.join(diag['uncertainty_reasons_sampled'])}")
        print(f"Exported calibration sample to {out_path}")
        return 0

    if args.cmd == "evaluation-calibrate":
        from .eval import CalibrationEvaluator
        sample_path = Path(args.sample_file)
        if not sample_path.exists():
            print(f"Calibration sample file not found: {sample_path}")
            return 1

        with open(sample_path, encoding="utf-8") as f:
            sample_data = json.load(f)

        report = CalibrationEvaluator.evaluate(sample_data)

        if report.get("total_human_reviewed", 0) == 0:
            print(f"No human verdicts found in {sample_path}.")
            print("Please edit the file and set 'human_verdict' to CORRECT, INCORRECT, or UNCERTAIN.")
            return 0

        tot = report["overall"]
        ent = report["entities"]
        rel = report["relationships"]

        print(f"CALIBRATION REPORT ({report['total_human_reviewed']} / {report['total_sample_size']} items human-reviewed)")
        print(f"==================================================")
        print(f"TOTAL HUMAN REVIEWED: {report['total_human_reviewed']}")
        print(f"AI/HUMAN AGREEMENT: {tot['agreement_rate']} ({tot['agreements']}/{tot['total_reviewed']})")
        print(f"  AI_CORRECT agreement: {tot['ai_correct_agreements']}")
        print(f"  AI_INCORRECT agreement: {tot['ai_incorrect_agreements']}")
        print(f"  AI false-positive judgement count: {tot['ai_false_positives']}")
        print(f"  AI false-negative judgement count: {tot['ai_false_negatives']}")
        print(f"  human UNCERTAIN count: {tot['human_uncertain_count']}")

        print(f"\nAI_UNCERTAIN BREAKDOWN:")
        if tot["ai_uncertain_breakdown"]:
            for reason, stats in tot["ai_uncertain_breakdown"].items():
                print(f"  {reason} (total={stats['total']}): "
                      f"human_CORRECT={stats['human_CORRECT']}, "
                      f"human_INCORRECT={stats['human_INCORRECT']}, "
                      f"human_UNCERTAIN={stats['human_UNCERTAIN']}")
        else:
            print("  (None)")

        print(f"\nENTITY AGREEMENT:")
        print(f"  Reviewed: {ent['total_reviewed']}")
        print(f"  Agreement rate: {ent['agreement_rate']}")
        print(f"  AI false-positives: {ent['ai_false_positives']}")
        print(f"  AI false-negatives: {ent['ai_false_negatives']}")

        print(f"\nRELATIONSHIP AGREEMENT:")
        print(f"  Reviewed: {rel['total_reviewed']}")
        print(f"  Agreement rate: {rel['agreement_rate']}")
        print(f"  AI false-positives: {rel['ai_false_positives']}")
        print(f"  AI false-negatives: {rel['ai_false_negatives']}")

        if tot["error_categories"]:
            print(f"\nHUMAN EXTRACTION ERROR CATEGORIES (Human-labeled INCORRECT):")
            for cat, count in sorted(tot["error_categories"].items(), key=lambda x: x[1], reverse=True):
                print(f"  {cat}: {count}")

        if tot.get("diagnostic_error_categories"):
            print(f"\nDIAGNOSTIC EXTRACTION ERROR CATEGORIES (Inferred Root-Causes):")
            for cat, count in sorted(tot["diagnostic_error_categories"].items(), key=lambda x: x[1], reverse=True):
                print(f"  {cat}: {count}")

        if tot.get("diagnostic_subcategories"):
            print(f"\nDIAGNOSTIC SUBCATEGORIES:")
            for sub, count in sorted(tot["diagnostic_subcategories"].items(), key=lambda x: x[1], reverse=True):
                print(f"  {sub}: {count}")

        if report.get("dominant_diagnostic_failure_mode"):
            print(f"\nDOMINANT DIAGNOSTIC FAILURE MODE: {report['dominant_diagnostic_failure_mode']}")
        elif report.get("dominant_extraction_failure_mode"):
            print(f"\nDOMINANT EXTRACTION FAILURE MODE: {report['dominant_extraction_failure_mode']}")

        print(f"\nNote: This is a 20-case calibration sample to validate the AI judge & identify failure modes.")
        print(f"It is NOT a graph-wide precision benchmark.")
        return 0

    return 0


def _name(pipe: IngestionPipeline, node_id: str) -> str:
    e = pipe.store.get_entity(node_id)
    if e is not None:
        return e.canonical_name
    d = pipe.store.get_document(node_id)
    return d.title if d is not None else node_id[:12]


if __name__ == "__main__":
    sys.exit(main())
