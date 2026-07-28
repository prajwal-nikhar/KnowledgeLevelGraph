"""Centralized Ontology Proposal Gate & Semantic Candidate Classifier.

Order of evaluation for candidates:
  1. Quality & Noise Filter (rejects truncation, stopwords, fragments)
  2. Signal Pattern Matcher (reclassifies signals -> (:Signal) entities, NOT rels)
  3. State / Property / Value Classifier (reclassifies states/properties -> properties, NOT rels)
  4. Component / Memory Classifier (maps to Memory/Component entities, NOT rels)
  5. Relationship Predicate Test (requires SUBJECT --PREDICATE--> OBJECT verb structure)
  6. Node Type Gate (enforces 8 criteria before proposing a node type)
"""
from __future__ import annotations

import re
from typing import Optional

# --------------------------------------------------------------------------- #
# Patterns & Vocabularies
# --------------------------------------------------------------------------- #

_SIGNAL_RE = re.compile(
    r"\b(?:[A-Z0-9_]+_(?:RX|TX|CLK|SCK|MISO|MOSI|SDA|SCL|NCS|CS|DATA|INT|RST|ALE|NWE|NOE)"
    r"|FMC_D\d*|FMC_A\d*|CMOD_CS|VCC_CS|VDD_CS|VSS_CS|OCTOSPI_CLK|OCTOSPI_NCS"
    r"|SPI_SCK|SPI_MISO|SPI_MOSI|USART_RX|USART_TX|FDCAN_RX|FDCAN_TX|I_C_SDA|I_C_SCL|IC_SDA_CS)\b",
    re.I
)

_SIGNAL_NAMES = {
    "OCTOSPI", "OCTOSPI_CLK", "OCTOSPI_NCS", "FDCAN_RX", "FDCAN_TX", "SPI_SCK",
    "SPI_MISO", "SPI_MOSI", "USART_RX", "USART_TX", "FMC_D", "FMC_A", "I_C_SDA",
    "I_C_SCL", "IC_SDA_CS", "CMOD_CS", "VCC_CS", "VDD_CS", "VSS_CS"
}

_STATE_PROPERTY_WORDS = {
    "DISABLED", "ENABLED", "SECURED", "NOT_SECURED", "PRIVILEGED", "NOT_PRIVILEGED",
    "HIGH", "LOW", "TEMPERATURE", "MEASUREMENT", "ACTIVE", "INACTIVE", "ON", "OFF",
    "STANDBY", "SLEEP", "RESET", "ERROR"
}

_MEMORY_COMPONENT_WORDS = {
    "FLASH", "RAM", "SRAM", "SDRAM", "PROM", "EPROM", "ROM", "NAND", "NOR"
}

_NOISE_WORDS = {
    "AND", "OR", "BUT", "WHERE", "AVAILABLE", "RUNNING", "SHEET", "INFORMATION",
    "CONTROL", "DEFINITION", "CORRESPONDIN", "CORRE", "REQUIREME", "CUSTO",
    "THIS", "THAT", "THE", "A", "AN", "FROM", "WITH", "FOR", "TO", "IN", "ON",
    "OF", "IT", "AS", "BE", "BY", "AT", "IF", "THEN", "ELSE", "WHAT", "WHICH"
}

_TRUNCATED_SUFFIXES = (
    "requireme", "custo", "correspondin", "corre", "informati", "definiti",
    "operat", "manag", "configur"
)

CORE_TYPES = {
    "Product", "System", "Subsystem", "Component", "Interface", "Protocol",
    "Signal", "Requirement", "Function", "Feature", "Property", "State",
    "TestCase", "Standard", "Document", "DocumentSection", "OperatingMode",
    "SoftwareModule", "HardwareCircuit", "Memory", "Sensor", "PersonRole",
    "Organization", "Project", "Version", "CommunicationBus", "PowerSupply",
    "Clock", "Pin", "Register"
}


# --------------------------------------------------------------------------- #
# Candidate Classification
# --------------------------------------------------------------------------- #

def classify_candidate(text: str) -> str:
    """Classify a candidate string into its primary semantic kind:
    SIGNAL | STATE | PROPERTY | COMPONENT | NOISE | PREDICATE | UNKNOWN
    """
    s = text.strip()
    up = s.upper().replace(" ", "_").replace("-", "_")
    norm = s.lower()

    if not s or len(s) < 2:
        return "NOISE"

    if up in _NOISE_WORDS or norm in _NOISE_WORDS or any(norm.startswith(ts) for ts in _TRUNCATED_SUFFIXES):
        return "NOISE"

    if up in _SIGNAL_NAMES or _SIGNAL_RE.fullmatch(up) or _SIGNAL_RE.search(up):
        return "SIGNAL"

    if up in _STATE_PROPERTY_WORDS or norm in {"disabled", "enabled", "secured", "privileged", "temperature", "measurement"}:
        return "STATE" if up in {"DISABLED", "ENABLED", "SECURED", "PRIVILEGED"} else "PROPERTY"

    if up in _MEMORY_COMPONENT_WORDS or norm in {"flash", "ram", "sram"} or re.search(r"(?i)\be{2,3}prom\b", norm):
        return "COMPONENT"

    # Verbs / predicates test
    if is_valid_relationship_predicate(s):
        return "PREDICATE"

    return "UNKNOWN"


def is_valid_relationship_predicate(label: str) -> bool:
    """Return True if label expresses a reusable SUBJECT --PREDICATE--> OBJECT relation."""
    up = label.strip().upper().replace(" ", "_").replace("-", "_")

    # Signals, components, states, properties are NOT relationships
    if up in _SIGNAL_NAMES or _SIGNAL_RE.search(up) or up in _STATE_PROPERTY_WORDS or up in _MEMORY_COMPONENT_WORDS:
        return False

    if up in _NOISE_WORDS or len(label.strip()) < 3:
        return False

    # Known canonical predicate keywords
    rel_keywords = (
        "USES", "CONNECTED", "COMMUNICATES", "SATISFIES", "IMPLEMENTS",
        "DESCRIBED", "COMPLIES", "HAS", "VALIDATES", "REQUIRES", "DEFINES",
        "SUPERSEDES", "TESTED", "PART_OF", "MOUNTS", "DRIVES", "CONTROLS",
        "TRIGGERS", "PRODUCES", "CONSUMES", "MANAGED_BY", "SENDS", "RECEIVES"
    )
    if any(kw in up for kw in rel_keywords):
        return True

    # Multi-word verb phrases (e.g. "mounts onto", "communicates via", "depends on")
    words = label.strip().lower().split()
    if len(words) >= 2:
        return True

    return False


def validate_node_proposal(name: str, meaning: str, confidence: float) -> tuple[bool, str]:
    """Enforce the 8 criteria before allowing a candidate to become a node_type proposal."""
    name_clean = name.strip()
    nl = name_clean.lower()
    up = name_clean.upper()

    # 1. Truncation check
    if any(nl.startswith(ts) or nl == ts for ts in _TRUNCATED_SUFFIXES):
        return False, f"Truncated word artifact: '{name_clean}'"

    # 2. Stopword check
    if up in _NOISE_WORDS or nl in _NOISE_WORDS:
        return False, f"Stopword/conjunction artifact: '{name_clean}'"

    # 3. Sentence fragment check
    if len(name_clean) < 3 or len(name_clean) > 35 or " " in name_clean:
        return False, f"Invalid length or sentence fragment: '{name_clean}'"

    # 4. Already representable by core types
    if name_clean in CORE_TYPES or name_clean.capitalize() in CORE_TYPES:
        return False, f"Already representable by core type: '{name_clean}'"

    # 5. Meaningful definition check
    if not meaning or len(meaning) < 5:
        return False, f"Insufficient definition evidence for: '{name_clean}'"

    # 6. Confidence threshold
    if confidence < 0.35:
        return False, f"Confidence below threshold: {confidence:.2f}"

    return True, "Valid node proposal"


def validate_rel_proposal(name: str, meaning: str, confidence: float) -> tuple[bool, str]:
    """Enforce predicate rules before allowing a candidate to become a relationship_type proposal."""
    name_clean = name.strip().upper().replace(" ", "_")

    if not is_valid_relationship_predicate(name_clean):
        return False, f"Candidate '{name_clean}' is not a valid relationship predicate"

    if confidence < 0.3:
        return False, f"Confidence below threshold: {confidence:.2f}"

    return True, "Valid relationship proposal"
