"""Layer 1: universal core ontology.

This file contains *universal engineering concepts only*. No product,
project, platform, vendor, or document-specific vocabulary belongs here.
Domain concepts live in domain packs (kg/ontology/domains/) or are added
through the governed proposal flow.
"""
from __future__ import annotations

# --------------------------------------------------------------------------- #
# Core node types: name -> (parent, description)
# "Entity" is the generic fallback for unclassified items.
# --------------------------------------------------------------------------- #
CORE_NODE_TYPES: dict[str, tuple[str | None, str]] = {
    "Document":       (None,        "Any ingested file"),
    "DocumentSection":("Document",  "A headed section/subsection of a document"),
    "Chunk":          ("DocumentSection", "Text/table unit feeding extraction and retrieval"),
    "Entity":         (None,        "Generic fallback for unmapped concepts"),
    "Requirement":    (None,        "Atomic verifiable statement"),
    "Product":        (None,        "A deliverable/sellable product"),
    "System":         ("Product",   "An integrated whole"),
    "Subsystem":      ("System",    "Major subdivision of a system"),
    "Component":      ("Subsystem", "Physical or logical part"),
    "Interface":      (None,        "Interaction boundary"),
    "Protocol":       (None,        "Communication rules"),
    "Function":       (None,        "Behavior or capability"),
    "Feature":        (None,        "Stakeholder-visible capability"),
    "TestCase":       (None,        "Verification artifact"),
    "Standard":       (None,        "External normative document"),
    "PersonRole":     (None,        "A role (not a person instance)"),
    "Organization":   (None,        "Company or business unit"),
    "Project":        ("Organization", "Time-boxed endeavor"),
    "Version":        (None,        "A specific revision of a document or entity"),
    "Signal":         ("Interface", "An electrical, software, or logical signal"),
    "Memory":         ("Component", "Volatile or non-volatile memory device"),
    "Microcontroller":("Component", "Microcontroller unit or IC"),
    "Sensor":         ("Component", "Sensing device or IC"),
    "Property":       (None,        "Engineering property or characteristic"),
    "State":          (None,        "Operational state or condition"),
}

# --------------------------------------------------------------------------- #
# Core relationship types: name -> (inverse or None, symmetric, description)
# --------------------------------------------------------------------------- #
CORE_REL_TYPES: dict[str, tuple[str | None, bool, str]] = {
    "PART_OF":           ("HAS_PART",       False, "x is a part of y"),
    "HAS_PART":          ("PART_OF",        False, "x contains y"),
    "RELATED_TO":        ("RELATED_TO",     True,  "generic association (fallback)"),
    "DESCRIBED_IN":      ("DESCRIBES",      False, "x is documented in y"),
    "DESCRIBES":         ("DESCRIBED_IN",   False, "y documents x"),
    "DEFINED_BY":        ("DEFINES",        False, "x is specified by y"),
    "DEFINES":           ("DEFINED_BY",     False, "y specifies x"),
    "IMPLEMENTS":        ("IMPLEMENTED_BY", False, "x realizes y"),
    "IMPLEMENTED_BY":    ("IMPLEMENTS",     False, "y realizes x"),
    "SATISFIES":         ("SATISFIED_BY",   False, "x fulfills requirement y"),
    "SATISFIED_BY":      ("SATISFIES",      False, "requirement y is fulfilled by x"),
    "REQUIRES":          ("REQUIRED_BY",    False, "x needs y"),
    "REQUIRED_BY":       ("REQUIRES",       False, "y is needed by x"),
    "DEPENDS_ON":        ("DEPENDENT_OF",   False, "x depends on y"),
    "DEPENDENT_OF":      ("DEPENDS_ON",     False, "y has x depending on it"),
    "CONNECTED_TO":      ("CONNECTED_TO",   True,  "x is physically/logically connected to y"),
    "USES":              ("USED_BY",        False, "x makes use of y"),
    "USED_BY":           ("USES",           False, "y is used by x"),
    "COMMUNICATES_WITH": ("COMMUNICATES_WITH", True, "x exchanges data with y"),
    "APPLIES_TO":        ("APPLIED_TO_BY",  False, "x is applicable to y"),
    "TESTED_BY":         ("TESTS",          False, "x is verified by y"),
    "TESTS":             ("TESTED_BY",      False, "y verifies x"),
    "COMPLIES_WITH":     ("COMPLIED_WITH_BY", False, "x conforms to y"),
    "SUPERSEDES":        ("SUPERSEDED_BY",  False, "x replaces y"),
    "SUPERSEDED_BY":     ("SUPERSEDES",     False, "y is replaced by x"),
    "REFERENCES":        ("REFERENCED_BY",  False, "x cites y"),
    "HAS_SIGNAL":        ("SIGNAL_OF",      False, "x has signal y"),
    "SIGNAL_OF":         ("HAS_SIGNAL",     False, "y is signal of x"),
    "HAS_PROPERTY":      ("PROPERTY_OF",    False, "x has property y"),
    "PROPERTY_OF":       ("HAS_PROPERTY",   False, "y is property of x"),
    "HAS_STATE":         ("STATE_OF",       False, "x has state y"),
    "STATE_OF":          ("HAS_STATE",      False, "y is state of x"),
    "REFERENCED_BY":     ("REFERENCES",     False, "y is cited by x"),
    "HAS_COMPONENT":     ("PART_OF",        False, "x contains component y"),
    "HAS_REQUIREMENT":   ("HAS_REQUIREMENT", False, "x specifies requirement y"),
    "USES_INTERFACE":    ("USED_BY",        False, "x uses interface or bus y"),
    "USES_PROTOCOL":     ("USED_BY",        False, "x uses protocol y"),
    "HAS_PROPERTY":      ("HAS_PROPERTY",   False, "x has property y"),
    "HAS_VALUE":         ("HAS_VALUE",      False, "x has value y"),
    "HAS_MODE":          ("HAS_MODE",       False, "x operates in mode y"),
    "HAS_FUNCTION":      ("HAS_FUNCTION",   False, "x has function y"),
    "HAS_FEATURE":       ("HAS_FEATURE",    False, "x offers feature y"),
    "VALIDATES":         ("TESTS",          False, "x validates y"),
}

# --------------------------------------------------------------------------- #
# Surface-phrase / duplicate-type normalization.
# Maps variant labels (upper-cased) -> (canonical, flip_direction)
# This is how semantic duplicates (USES / UTILIZES / MAKES_USE_OF / USED_BY)
# are collapsed to the canonical ontology.
# --------------------------------------------------------------------------- #
REL_ALIASES: dict[str, tuple[str, bool]] = {
    # USES family
    "USES": ("USES", False),
    "USE": ("USES", False),
    "USES_THE": ("USES", False),
    "USES_COMPONENT": ("USES", False),
    "UTILIZES": ("USES", False),
    "UTILIZES_THIS": ("USES", False),
    "MAKES_USE_OF": ("USES", False),
    "MAKE_USE_OF": ("USES", False),
    "EMPLOYS": ("USES", False),
    "LEVERAGES": ("USES", False),
    "USED_BY": ("USES", True),
    "UTILIZED_BY": ("USES", True),
    # USES_INTERFACE / USES_PROTOCOL family
    "USES_INTERFACE": ("USES_INTERFACE", False),
    "USES_THE_INTERFACE": ("USES_INTERFACE", False),
    "USES_BUS": ("USES_INTERFACE", False),
    "COMMUNICATES_VIA": ("USES_INTERFACE", False),
    "CONNECTED_VIA": ("USES_INTERFACE", False),
    "COMMUNICATES_THROUGH": ("USES_INTERFACE", False),
    "USES_PROTOCOL": ("USES_PROTOCOL", False),
    # PART_OF / HAS_PART family
    "PART_OF": ("PART_OF", False),
    "IS_PART_OF": ("PART_OF", False),
    "BELONGS_TO": ("PART_OF", False),
    "MEMBER_OF": ("PART_OF", False),
    "HAS_PART": ("HAS_PART", False),
    "HAS_COMPONENT": ("HAS_COMPONENT", False),
    "CONTAINS": ("HAS_PART", False),
    "CONSISTS_OF": ("HAS_PART", False),
    "INCLUDES": ("HAS_PART", False),
    "COMPOSED_OF": ("HAS_PART", False),
    "COMPRISES": ("HAS_PART", False),
    # implementation / satisfaction
    "IMPLEMENTS": ("IMPLEMENTS", False),
    "IMPLEMENTED_BY": ("IMPLEMENTED_BY", False),
    "REALIZES": ("IMPLEMENTS", False),
    "REALISED_BY": ("IMPLEMENTED_BY", False),
    "IMPLEMENTS_REQUIREMENT": ("IMPLEMENTS", False),
    "IMPLEMETS_REQUIREMENT": ("IMPLEMENTS", False),
    "SATISFIES": ("SATISFIES", False),
    "SATISFIED_BY": ("SATISFIED_BY", False),
    "SATISFIES_REQUIREMENT": ("SATISFIES", False),
    "FULFILLS": ("SATISFIES", False),
    "FULFILLED_BY": ("SATISFIED_BY", False),
    "MEETS": ("SATISFIES", False),
    # requirement
    "REQUIRES": ("REQUIRES", False),
    "REQUIRED_BY": ("REQUIRED_BY", False),
    "NEEDS": ("REQUIRES", False),
    "NEEDED_BY": ("REQUIRED_BY", False),
    "HAS_REQUIREMENT": ("HAS_REQUIREMENT", False),
    # dependency
    "DEPENDS_ON": ("DEPENDS_ON", False),
    "DEPENDENT_ON": ("DEPENDS_ON", False),
    "RELIES_ON": ("DEPENDS_ON", False),
    "DEPENDENT_OF": ("DEPENDENT_OF", False),
    # connectivity
    "CONNECTED_TO": ("CONNECTED_TO", False),
    "CONNECTS_TO": ("CONNECTED_TO", False),
    "CONNECTED_THROUGH": ("CONNECTED_TO", False),
    "CONNECTED_WITH": ("CONNECTED_TO", False),
    "ELECTRICALLY_CONNECTED_TO": ("CONNECTED_TO", False),
    "ELECTRICALLY_CONNECTED": ("CONNECTED_TO", False),
    "WIRED_TO": ("CONNECTED_TO", False),
    "LINKED_TO": ("CONNECTED_TO", False),
    "INTERFACES_WITH": ("COMMUNICATES_WITH", False),
    "COMMUNICATES_WITH": ("COMMUNICATES_WITH", False),
    "TALKS_TO": ("COMMUNICATES_WITH", False),
    "EXCHANGES_DATA_WITH": ("COMMUNICATES_WITH", False),
    # verification
    "TESTED_BY": ("TESTED_BY", False),
    "VERIFIED_BY": ("TESTED_BY", False),
    "VALIDATED_BY": ("TESTED_BY", False),
    "CHECKED_BY": ("TESTED_BY", False),
    "TESTS": ("TESTS", False),
    "VERIFIES": ("TESTS", False),
    "VALIDATES": ("VALIDATES", False),
    # compliance / standards
    "COMPLIES_WITH": ("COMPLIES_WITH", False),
    "CONFORMS_TO": ("COMPLIES_WITH", False),
    "ADHERES_TO": ("COMPLIES_WITH", False),
    # applicability
    "APPLIES_TO": ("APPLIES_TO", False),
    "APPLICABLE_TO": ("APPLIES_TO", False),
    # supersession
    "SUPERSEDES": ("SUPERSEDES", False),
    "REPLACES": ("SUPERSEDES", False),
    "OBSOLETES": ("SUPERSEDES", False),
    "SUPERSEDED_BY": ("SUPERSEDED_BY", False),
    "REPLACED_BY": ("SUPERSEDED_BY", False),
    # referencing
    "REFERENCES": ("REFERENCES", False),
    "CITES": ("REFERENCES", False),
    "REFERS_TO": ("REFERENCES", False),
    "SEE": ("REFERENCES", False),
    "REFERENCED_BY": ("REFERENCED_BY", False),
    # description
    "DESCRIBED_IN": ("DESCRIBED_IN", False),
    "DOCUMENTED_IN": ("DESCRIBED_IN", False),
    "DESCRIBES": ("DESCRIBES", False),
    "DEFINED_BY": ("DEFINED_BY", False),
    "SPECIFIED_BY": ("DEFINED_BY", False),
    "DEFINES": ("DEFINES", False),
    "SPECIFIES": ("DEFINES", False),
    # Property / Mode / Function / Feature
    "HAS_PROPERTY": ("HAS_PROPERTY", False),
    "HAS_VALUE": ("HAS_VALUE", False),
    "HAS_MODE": ("HAS_MODE", False),
    "HAS_FUNCTION": ("HAS_FUNCTION", False),
    "HAS_FEATURE": ("HAS_FEATURE", False),
    # generic
    "RELATED_TO": ("RELATED_TO", False),
    "ASSOCIATED_WITH": ("RELATED_TO", False),
}

# name -> inverse name, for quick lookups (derived)
REL_INVERSES: dict[str, str] = {
    name: inv for name, (inv, _sym, _d) in CORE_REL_TYPES.items() if inv
}
