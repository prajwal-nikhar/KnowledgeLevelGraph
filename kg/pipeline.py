"""Ingestion pipeline orchestrator.

Wires together: format detection → parsing → classification → structure →
chunking → extraction (entities + requirements + relationships) → validation
→ entity resolution → relationship assertion (with versioning) → graph +
vector index → report.

Idempotent (stable ids + checksums) and incremental (only the new document
is processed; resolution runs against the existing graph).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Optional

from . import EXTRACTOR_VERSION
from .config import PipelineConfig
from .extract.base import LLMProvider
from .extract.entities import EntityExtractor
from .extract.relationships import RelationshipExtractor
from .extract.requirements import RequirementExtractor
from .graph.networkx_store import NetworkXStore
from .graph.store import STRUCT_MENTIONS, GraphStore
from .ingest.adapters import get_adapter
from .ingest.classify import DocumentClassifier, extract_generic_metadata
from .ingest.chunking import chunk_document
from .ingest.formats import detect_format
from .ingest.structure import build_structure
from .models import DocumentNode, Provenance, stable_id
from .ontology.domains import BUILTIN_PACKS
from .ontology.registry import OntologyRegistry, ProposalStore
from .resolve.normalize import normalize_name, part_numbers
from .resolve.resolution import EntityResolver
from .retrieve.vector import VectorIndex
from .validate import Validator
from .versioning import RelationshipManager


class IngestionPipeline:
    def __init__(self, config: Optional[PipelineConfig] = None,
                 store: Optional[GraphStore] = None,
                 llm: Optional[LLMProvider] = None):
        self.config = config or PipelineConfig()
        self.registry = OntologyRegistry()
        for pack_name in self.config.domain_packs:
            factory = BUILTIN_PACKS.get(pack_name)
            if factory is not None:
                self.registry.register_pack(factory())
        self.store: GraphStore = store or NetworkXStore(self.config.graph_path)
        self.store.load()
        self.proposals = ProposalStore(self.config.proposals_path)
        self.classifier = DocumentClassifier(
            min_confidence=self.config.doctype_min_confidence)
        self.validator = Validator(self.registry, self.config)
        self.req_extractor = RequirementExtractor(self.config)
        self.ent_extractor = EntityExtractor(self.registry, self.config,
                                             self.proposals)
        self.rel_extractor = RelationshipExtractor(self.registry, self.config,
                                                   self.proposals)
        self.resolver = EntityResolver(self.store, self.registry, self.config,
                                       llm=llm)
        self.relmgr = RelationshipManager(self.store, self.registry, self.config)
        self.vector = VectorIndex()
        self.vector.rebuild_from(self.store.iter_chunks())
        self.report: dict = {"documents": [], "quarantined": [],
                             "errors": []}

    # ------------------------------------------------------------------ #
    def ingest_path(self, path: str | Path, force: bool = False) -> dict:
        p = Path(path)
        files = sorted(p.rglob("*")) if p.is_dir() else [p]
        files = [f for f in files if f.is_file() and not f.name.startswith(".")]
        for f in files:
            try:
                self.ingest_file(f, force=force)
            except Exception as exc:  # a bad file must not kill the batch
                self.report["errors"].append({"file": str(f), "error": str(exc)})
        self.store.save()
        self._write_report()
        return self.summary()

    # ------------------------------------------------------------------ #
    def ingest_file(self, path: Path, force: bool = False) -> dict:
        path = Path(path)
        checksum = hashlib.sha256(path.read_bytes()).hexdigest()
        fmt = detect_format(path)

        # idempotency: same file already ingested?
        doc_id = stable_id("doc", str(path.resolve()))
        existing = self.store.get_document(doc_id)
        if existing and existing.checksum == checksum and not force:
            return {"file": str(path), "status": "skipped (unchanged)",
                    "doc_id": doc_id}

        # parse -----------------------------------------------------------
        parsed = get_adapter(fmt).parse(path)
        parsed.title = parsed.guess_title()

        # classify --------------------------------------------------------
        doc_type, type_conf, _scores = self.classifier.classify(
            parsed, path.name)
        generic_meta = extract_generic_metadata(parsed, path.name)
        version = generic_meta.get("version")

        doc = DocumentNode(
            id=doc_id, title=parsed.title, doc_type=doc_type,
            doc_type_confidence=type_conf, format=fmt,
            version=version, path=str(path), checksum=checksum,
            metadata={**parsed.metadata, **{
                k: v for k, v in generic_meta.items() if k != "version"}},
            parse_status=parsed.parse_status)

        # structure + chunking --------------------------------------------
        structure = build_structure(parsed)
        sections, chunks = chunk_document(
            doc_id, structure, max_chars=self.config.chunk_max_chars)
        doc.metadata["section_count"] = len(sections)
        doc.metadata["chunk_count"] = len(chunks)
        doc.metadata["parse_notes"] = parsed.notes
        self.store.upsert_document(doc)
        for s in sections:
            self.store.upsert_section(s)
        for c in chunks:
            self.store.upsert_chunk(c)
        self.vector.add_chunks(chunks)

        # extraction --------------------------------------------------------
        req_entities, req_keys = self.req_extractor.extract(chunks, doc)
        candidates = self.ent_extractor.extract(
            chunks, doc, exclude_ids=req_keys)
        all_candidates = self._dedupe_candidates(req_entities + candidates)

        # mention universe = doc candidates + existing graph surface forms
        # (enables relationships to entities defined in earlier documents)
        graph_mentions: dict[str, str] = {}
        for e in self.store.iter_entities():
            for form in [e.canonical_name, *e.aliases]:
                if len(form) >= 3:
                    graph_mentions.setdefault(normalize_name(form), form)
        relationships = self.rel_extractor.extract(
            chunks, doc, all_candidates, graph_mentions=graph_mentions)

        # validation gate -----------------------------------------------------
        ok_entities, ok_rels, quarantined = self.validator.gate_candidates(
            all_candidates, relationships)
        for q in quarantined:
            q["file"] = str(path)
        self.report["quarantined"].extend(quarantined)

        # entity resolution (against the EXISTING graph) ---------------------
        resolved: dict[str, str] = {}    # surface name -> entity id
        stats = {"new": 0, "merged": 0}
        for cand in sorted(ok_entities, key=lambda c: -c.confidence):
            decision = self.resolver.resolve(cand)
            ent = decision.entity
            resolved[cand.name] = ent.id
            for a in cand.aliases:
                resolved.setdefault(a, ent.id)
            if decision.stage == "new":
                stats["new"] += 1
            else:
                stats["merged"] += 1
            # mention edge: chunk -> entity (provenance backbone)
            if cand.provenance.chunk_id:
                self.store.link_structural(
                    cand.provenance.chunk_id, ent.id, STRUCT_MENTIONS)

        # P/N *family* relations: same stem, different full P/N → RELATED_TO
        for cand in ok_entities:
            eid = resolved.get(cand.name)
            if not eid:
                continue
            pns = part_numbers(cand.name) | {
                cand.properties.get("part_number", "")} - {""}
            for pn in pns:
                for other_id in self.resolver.family_candidates(pn):
                    if other_id != eid:
                        self.relmgr.assert_relationship(
                            eid, other_id, "RELATED_TO",
                            prov=cand.provenance.model_copy(update={
                                "extraction_method": "rule:pn-family"}),
                            properties={"relation_kind": "part_family",
                                        "stem_match": True},
                            confidence=0.7)

        # relationship assertion (with versioning) ----------------------------
        rel_stats = {"new": 0, "dup": 0, "unresolved": 0}
        for r in ok_rels:
            sid = self._resolve_endpoint(r.source_name, resolved)
            tid = self._resolve_endpoint(r.target_name, resolved)
            if not sid or not tid:
                rel_stats["unresolved"] += 1
                continue
            before = {x.id for x in self.store.iter_relationships()}
            rel = self.relmgr.assert_relationship(
                sid, tid, r.rel_type, r.provenance, r.properties, r.confidence)
            after = {x.id for x in self.store.iter_relationships()}
            if rel and (after - before):
                rel_stats["new"] += 1
            else:
                rel_stats["dup"] += 1

        # document-level wiring ------------------------------------------------
        self._wire_document(doc, resolved, ok_entities)

        # refresh resolver view & persist ---------------------------------------
        self.resolver.rebuild_index()
        doc_record = {
            "file": str(path), "doc_id": doc_id, "title": doc.title,
            "format": fmt, "doc_type": doc_type,
            "doc_type_confidence": type_conf, "version": version,
            "parse_status": parsed.parse_status,
            "sections": len(sections), "chunks": len(chunks),
            "entities": stats, "relationships": rel_stats,
            "quarantined": len(quarantined),
        }
        self.report["documents"].append(doc_record)
        return doc_record

    # ------------------------------------------------------------------ #
    @staticmethod
    def _dedupe_candidates(candidates):
        from .extract.entities import dedupe_candidates
        return dedupe_candidates(candidates)

    def _resolve_endpoint(self, name: str,
                          resolved: dict[str, str]) -> Optional[str]:
        if name in resolved:
            return resolved[name]
        key = normalize_name(name)
        for e in self.store.iter_entities():
            if normalize_name(e.canonical_name) == key or \
                    key in {normalize_name(a) for a in e.aliases}:
                return e.id
        return None

    def _wire_document(self, doc: DocumentNode, resolved: dict[str, str],
                       candidates) -> None:
        """Doc→entity DESCRIBED_IN edges, supersession chains, product refs."""
        entity_ids = {eid for eid in resolved.values()}
        typed: dict[str, list[str]] = {"Product": [], "System": [], "Project": []}
        for eid in entity_ids:
            ent = self.store.get_entity(eid)
            if ent is None:
                continue
            if ent.entity_type in typed:
                typed[ent.entity_type].append(eid)
            prov = next((p for p in ent.provenance[-3:]
                         if p.source_document_id == doc.id), None)
            if prov is None:
                prov = Provenance(source_document_id=doc.id,
                                  document_version=doc.version,
                                  extraction_method="pipeline:doc-link")
            rels = self.store.relationships_between(ent.id, doc.id,
                                                    rel_type="DESCRIBED_IN")
            if rels:
                r = rels[0]
                if all(p.source_document_id != doc.id for p in r.provenance):
                    r.provenance.append(prov)
                    self.store.put_relationship(r)
            else:
                self.relmgr.assert_relationship(
                    ent.id, doc.id, "DESCRIBED_IN", prov=prov,
                    confidence=0.9)
        doc.product_refs = sorted(set(typed["Product"]))
        doc.system_refs = sorted(set(typed["System"]))
        doc.project_refs = sorted(set(typed["Project"]))

        # Wire Requirement entities to the Function/Component concepts they specify
        req_ents = [self.store.get_entity(eid) for eid in entity_ids if self.store.get_entity(eid) and self.store.get_entity(eid).entity_type == "Requirement"]
        other_ents = [self.store.get_entity(eid) for eid in entity_ids if self.store.get_entity(eid) and self.store.get_entity(eid).entity_type in {"Function", "Component", "Feature"}]
        for r_ent in req_ents:
            if not r_ent:
                continue
            r_desc = (r_ent.description or "") + " " + r_ent.canonical_name
            r_prov = r_ent.provenance[-1] if r_ent.provenance else Provenance(
                source_document_id=doc.id, document_version=doc.version,
                source_text=r_desc[:320], extraction_method="pipeline:req-link")
            for o_ent in other_ents:
                if not o_ent or r_ent.id == o_ent.id:
                    continue
                o_name = o_ent.canonical_name.lower()
                if len(o_name) >= 5 and o_name not in {"system", "component", "interface", "function", "feature", "module"} and o_name in r_desc.lower():
                    rel_kind = "DEFINES" if o_ent.entity_type == "Function" else "REQUIRES"
                    prov = r_prov.model_copy(update={
                        "extraction_method": f"pipeline:req-{rel_kind.lower()}",
                        "source_text": r_prov.source_text or r_desc[:320]
                    })
                    self.relmgr.assert_relationship(r_ent.id, o_ent.id, rel_kind, prov=prov, confidence=0.85)

        # supersession between document revisions (same family, diff version)
        fam = doc.metadata.get("doc_number") or normalize_name(doc.title)
        for other in self.store.iter_documents():
            if other.id == doc.id:
                continue
            other_fam = other.metadata.get("doc_number") or \
                normalize_name(other.title)
            if other_fam == fam and other.version != doc.version:
                prov = Provenance(
                    source_document_id=doc.id,
                    document_version=doc.version,
                    source_text=f"Document '{doc.title}' (version {doc.version or 'latest'}) supersedes revision '{other.title}' (version {other.version or 'previous'}).",
                    extraction_method="pipeline:supersession"
                )
                self.relmgr.assert_relationship(
                    doc.id, other.id, "SUPERSEDES", prov=prov, confidence=0.9)
                other.status = "superseded"
                self.store.upsert_document(other)
        self.store.upsert_document(doc)

    # ------------------------------------------------------------------ #
    def summary(self) -> dict:
        return {
            "graph": self.store.stats(),
            "documents": len(self.report["documents"]),
            "quarantined": len(self.report["quarantined"]),
            "errors": len(self.report["errors"]),
            "pending_proposals": len(self.proposals.pending()),
            "vector_chunks": len(self.vector),
        }

    def _write_report(self) -> None:
        path = Path(self.config.report_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "extractor_version": EXTRACTOR_VERSION,
            "summary": self.summary(),
            "documents": self.report["documents"],
            "quarantined": self.report["quarantined"],
            "errors": self.report["errors"],
            "pending_proposals": [
                {"kind": p.kind, "name": p.proposed_name, "meaning": p.meaning,
                 "occurrences": p.occurrences,
                 "evidence_docs": sorted({e.source_document_id
                                           for e in p.evidence})}
                for p in self.proposals.pending()],
            "pending_merge_suggestions": [
                {"a": s.entity_a_id, "b": s.entity_b_id,
                 "similarity": s.similarity, "reason": s.reason}
                for s in self.store.merge_suggestions()],
        }
        path.write_text(json.dumps(payload, indent=1), encoding="utf-8")
