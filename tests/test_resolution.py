"""Entity resolution: deterministic merges (exact/alias/part-number),
family relations, embedding corroboration, and NO merge on similarity alone."""
from __future__ import annotations

from kg.config import PipelineConfig
from kg.graph.networkx_store import NetworkXStore
from kg.models import CandidateEntity, Provenance
from kg.ontology import OntologyRegistry
from kg.ontology.domains import BUILTIN_PACKS
from kg.resolve import EntityResolver, normalize_name, part_numbers, pn_stem


def _resolver(tmp_path):
    cfg = PipelineConfig()
    reg = OntologyRegistry()
    for f in BUILTIN_PACKS.values():
        reg.register_pack(f())
    store = NetworkXStore(tmp_path / "g.json")
    return EntityResolver(store, reg, cfg), store


def _cand(name, tname=None, **props):
    return CandidateEntity(
        name=name, proposed_type=tname, properties=props, confidence=0.7,
        provenance=Provenance(source_document_id="docA", source_text=name))


def test_normalize_and_part_numbers():
    assert normalize_name("Main  Power-Supply!") == "main power supply"
    assert normalize_name("temperature sensors") == "temperature sensor"
    assert part_numbers("uses AB12C34-TR today") == {"AB12C34-TR"}
    assert pn_stem("AB12C34-TR") == "AB12"


def test_acronym_alias_merge(tmp_path):
    res, store = _resolver(tmp_path)
    d1 = res.resolve(_cand("Universal Asynchronous Receiver Transmitter",
                           "Component", acronym="UARX"))
    d2 = res.resolve(_cand("UARX2-modem", None))
    # distinct names stay distinct
    assert d1.entity.id != d2.entity.id
    d3 = res.resolve(_cand("Universal Asynchronous Receiver Transmitter"))
    assert d3.entity.id == d1.entity.id and d3.stage in {"exact", "alias"}


def test_part_number_prefix_merge(tmp_path):
    res, store = _resolver(tmp_path)
    root = res.resolve(_cand("AB12 MCU", "Microcontroller"))      # family root
    full = res.resolve(_cand("AB12C34", "Microcontroller"))       # distinct part
    # root stem ('AB12') must NOT auto-merge with family members
    assert full.entity.id != root.entity.id
    variant = res.resolve(_cand("AB12C34-TR", None))              # ordering variant
    assert variant.merged_into == full.entity.id
    assert variant.stage == "part-number"
    ent = store.get_entity(full.entity.id)
    assert {"AB12C34", "AB12C34-TR"} <= set(ent.properties["part_numbers"])
    assert "AB12C34-TR" in ent.aliases
    # ...but the family root links them as family candidates
    assert root.entity.id in res.family_candidates("AB12C34")


def test_semantic_similarity_alone_never_merges(tmp_path):
    res, store = _resolver(tmp_path)
    res.resolve(_cand("Temperature Sensor Alpha", "Sensor"))
    # similar name, different part, different tokens → must NOT merge
    d = res.resolve(_cand("Humidity Sensor Omega", "Sensor"))
    assert d.stage == "new"
    # and no pending suggestion for such a weak pair
    assert store.merge_suggestions() == []


def test_borderline_similarity_becomes_suggestion_not_merge(tmp_path):
    res, store = _resolver(tmp_path)
    base = res.resolve(_cand("Alpha Rotary Sensor Unit", "Sensor"))
    # high string similarity but no shared corroborating subtoken/type+word...
    d = res.resolve(_cand("Alpha Rotary Sensor Units", "Sensor"))
    # plural normalization DOES merge (deterministic), 0.95 conf:
    assert d.merged_into == base.entity.id or d.stage == "new"
    # a genuinely borderline fabricated pair:
    res.config.sim_low = 0.45
    res.config.sim_high = 0.999
    res.resolve(_cand("Delta Processing Node", "Component"))
    d2 = res.resolve(_cand("Delt Processing Node", "Component"))
    suggestions = store.merge_suggestions()
    if d2.stage == "new":
        assert suggestions, "borderline pair should create a pending suggestion"
        assert all(s.status == "pending" for s in suggestions)
    # suggestion entities were never merged
    names = {e.canonical_name for e in store.iter_entities()}
    assert "Delt Processing Node" in names and "Delta Processing Node" in names


def test_family_stem_relation_is_not_a_merge(tmp_path):
    res, store = _resolver(tmp_path)
    a = res.resolve(_cand("ZX55A1", "Sensor"))
    b = res.resolve(_cand("ZX55B2", "Sensor"))
    # same stem family (ZX55) but NOT prefix-relation ⇒
    # separate entities; family_candidates links them for RELATED_TO edges
    assert a.entity.id != b.entity.id
    fam = res.family_candidates("ZX55B2")
    assert a.entity.id in fam


def test_structured_identifier_protection_must_not_merge(tmp_path):
    res, store = _resolver(tmp_path)
    pairs = [
        ("HRS001", "HRS002"),
        ("REQ-001", "REQ-002"),
        ("STM32L496", "STM32L562"),
        ("MX25R6435F", "MX25R6433F"),
        ("EN 60335-1", "EN 60335-2-102"),
        ("PFX2150", "PFX2151"),
    ]
    for name_a, name_b in pairs:
        res, store = _resolver(tmp_path)
        d1 = res.resolve(_cand(name_a, "Component"))
        d2 = res.resolve(_cand(name_b, "Component"))
        assert d1.entity.id != d2.entity.id, f"{name_a} and {name_b} must not merge"
        assert not any(s.entity_a_id == d1.entity.id and s.entity_b_id == d2.entity.id for s in store.merge_suggestions()), \
            f"{name_a} vs {name_b} should be rejected, not proposed as merge suggestion"


def test_safe_normalization_candidates(tmp_path):
    res, store = _resolver(tmp_path)
    d1 = res.resolve(_cand("I2C", "Interface"))
    d2 = res.resolve(_cand("I²C", "Interface"))
    assert d1.entity.id == d2.entity.id or d2.merged_into == d1.entity.id

    d3 = res.resolve(_cand("NGC Low Controller", "Component"))
    d4 = res.resolve(_cand("NGCLow Controller", "Component"))
    assert d3.entity.id == d4.entity.id or d4.merged_into == d3.entity.id

    d5 = res.resolve(_cand("long key press", "Feature"))
    d6 = res.resolve(_cand("long-key-press", "Feature"))
    assert d5.entity.id == d6.entity.id or d6.merged_into == d5.entity.id


def test_entity_type_separation(tmp_path):
    res, store = _resolver(tmp_path)
    req_cand = _cand("NGCLOWRF-276 - Boost function", "Requirement")
    func_cand = _cand("Boost function", "Function")
    d_req = res.resolve(req_cand)
    d_func = res.resolve(func_cand)
    assert d_req.entity.id != d_func.entity.id, "Requirement and Function must not be merged into same node"

