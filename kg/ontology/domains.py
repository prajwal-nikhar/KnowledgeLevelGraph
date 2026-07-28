"""Example domain packs (Layer 2).

These packs are GENERIC per domain. They intentionally contain no product,
project, or vendor vocabulary — only reusable domain concepts. They exist to
prove extensibility and to provide sensible typing cues; new packs are added
as data, never as pipeline changes.
"""
from __future__ import annotations

from .registry import DomainPack


def embedded_systems_pack() -> DomainPack:
    return DomainPack(
        name="embedded_systems",
        node_types={
            "Microcontroller": {"parent": "Component", "description": "Programmable integrated controller",
                                "cues": ["microcontroller", "mcu", "microprocessor", "cpu", "processor", "soc"]},
            "Sensor":          {"parent": "Component", "description": "Device that measures a physical quantity",
                                "cues": ["sensor", "transducer", "probe", "detector"]},
            "Actuator":        {"parent": "Component", "description": "Device that acts on a physical quantity",
                                "cues": ["actuator", "motor", "relay", "valve"]},
            "Memory":          {"parent": "Component", "description": "Data storage device",
                                "cues": ["memory", "flash", "eeprom", "ram", "rom", "storage"]},
            "Display":         {"parent": "Component", "description": "Visual output device",
                                "cues": ["display", "screen", "lcd", "oled"]},
            "CommunicationBus": {"parent": "Interface", "description": "Shared communication medium",
                                 "cues": ["bus", "can bus", "fieldbus", "backplane"]},
            "GPIO":            {"parent": "Interface", "description": "General-purpose digital I/O pin",
                                "cues": ["gpio", "digital input", "digital output", "i/o pin", "io pin"]},
            "FirmwareModule":  {"parent": "Component", "description": "Unit of embedded software",
                                "cues": ["firmware", "firmware module", "bootloader", "driver", "hal"]},
            "PowerSupply":     {"parent": "Component", "description": "Power conversion/distribution unit",
                                "cues": ["power supply", "psu", "regulator", "converter", "battery"]},
            "Connector":       {"parent": "Component", "description": "Electro-mechanical interconnect",
                                "cues": ["connector", "pin header", "terminal block", "socket"]},
        },
        rel_types={
            "DRIVES": {"inverse": "DRIVEN_BY", "description": "x drives/controls y",
                       "domain": "Component", "range": "Component"},
            "DRIVEN_BY": {"inverse": "DRIVES", "description": "x is driven/controlled by y"},
            "CONFIGURED_BY": {"inverse": "CONFIGURES", "description": "x is configured by firmware y",
                              "domain": "Component", "range": "FirmwareModule"},
            "CONFIGURES": {"inverse": "CONFIGURED_BY", "description": "x configures y"},
            "MOUNTED_ON": {"inverse": "MOUNTS", "description": "x is physically mounted on y",
                           "domain": "Component", "range": "Component"},
            "MOUNTS": {"inverse": "MOUNTED_ON", "description": "x carries mounted part y"},
        },
        type_cues={
            "microcontroller": "Microcontroller", "mcu": "Microcontroller",
            "sensor": "Sensor", "transducer": "Sensor",
            "memory": "Memory", "eeprom": "Memory", "flash": "Memory",
            "display": "Display", "bus": "CommunicationBus",
            "firmware": "FirmwareModule", "power supply": "PowerSupply",
            "foil": "Component", "flex foil": "Component",
        },
    )


def software_pack() -> DomainPack:
    return DomainPack(
        name="software",
        node_types={
            "API":      {"parent": "Interface", "description": "Application programming interface",
                         "cues": ["api", "rest api", "sdk"]},
            "Service":  {"parent": "Component", "description": "Deployable software service",
                         "cues": ["service", "microservice", "daemon"]},
            "Database": {"parent": "Component", "description": "Persistent data store",
                         "cues": ["database", "datastore", "data store", "db"]},
            "Class":    {"parent": "Component", "description": "Software class",
                         "cues": ["class"]},
            "Module":   {"parent": "Component", "description": "Software module",
                         "cues": ["module", "package", "library"]},
            "Endpoint": {"parent": "Interface", "description": "Network endpoint",
                         "cues": ["endpoint", "route", "url"]},
        },
        rel_types={
            "CALLS": {"inverse": "CALLED_BY", "description": "x invokes y",
                      "domain": "Service", "range": "Service"},
            "CALLED_BY": {"inverse": "CALLS", "description": "x is invoked by y"},
            "PERSISTS_TO": {"inverse": None, "description": "x writes data to y",
                            "domain": "Service", "range": "Database"},
            "EXPOSES": {"inverse": "EXPOSED_BY", "description": "x exposes endpoint y",
                        "domain": "Service", "range": "Endpoint"},
        },
        type_cues={
            "api": "API", "service": "Service", "microservice": "Service",
            "database": "Database", "endpoint": "Endpoint", "module": "Module",
        },
    )


def automotive_pack() -> DomainPack:
    return DomainPack(
        name="automotive",
        node_types={
            "ECU":            {"parent": "Component", "description": "Electronic control unit",
                               "cues": ["ecu", "electronic control unit", "control unit"]},
            "VehicleFunction": {"parent": "Function", "description": "Function of a vehicle",
                                "cues": ["vehicle function"]},
            "CANSignal":      {"parent": "Interface", "description": "Signal on a CAN bus",
                               "cues": ["can signal", "signal"]},
            "DiagnosticCode": {"parent": "Entity", "description": "Diagnostic trouble code",
                               "cues": ["dtc", "diagnostic trouble code", "diagnostic code"]},
        },
        rel_types={
            "BROADCASTS": {"inverse": "BROADCAST_BY", "description": "x broadcasts signal y",
                           "domain": "ECU", "range": "CANSignal"},
            "TRIGGERS": {"inverse": "TRIGGERED_BY", "description": "x triggers y",
                         "domain": "VehicleFunction", "range": "DiagnosticCode"},
        },
        type_cues={
            "ecu": "ECU", "control unit": "ECU",
            "vehicle function": "VehicleFunction", "signal": "CANSignal",
            "dtc": "DiagnosticCode",
        },
    )


# registry of built-in packs (name -> factory)
BUILTIN_PACKS = {
    "embedded_systems": embedded_systems_pack,
    "software": software_pack,
    "automotive": automotive_pack,
}
