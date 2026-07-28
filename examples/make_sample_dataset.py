"""Generate a small SYNTHETIC multi-document engineering dataset.

This dataset is a validation fixture only — it exercises every pipeline
capability (multi-product, cross-doc chains, versioning/conflicts, dynamic
concept discovery, unknown docs, aliases/part-number families, matrices,
standards). Product names appear here ONLY, per policy: never in kg/.

Run:
    python -m examples.make_sample_dataset [out_dir]
"""
from __future__ import annotations

import sys
from pathlib import Path

from docx import Document
from openpyxl import Workbook


def _doc(path: Path, title: str, sections: list[tuple[str, list[str]]]) -> None:
    doc = Document()
    doc.core_properties.title = title
    for heading, paras in sections:
        doc.add_heading(heading, level=1)
        for p in paras:
            doc.add_paragraph(p)
    doc.save(str(path))


def build(out_dir: Path) -> Path:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    # -- Doc A v1: requirements spec (product HC-1), revision 1.0 ------
    _doc(
        out_dir / "01_HC1_Requirements_Rev1.docx",
        "HC-1 Requirements Specification Rev 1.0",
        [
            ("HC-1 Requirements Specification Rev 1.0", [
                "Document No: HC-REQ-001",
                "Issued by Acme Robotics.",
                "The HVAC Controller HC-1 is a thermal management product "
                "developed by Acme Robotics.",
            ]),
            ("1 Functional Requirements", [
                "REQ-HC-001: The HVAC Controller HC-1 shall measure cabin air "
                "temperature with an accuracy of +/- 0.5 C.",
                "REQ-HC-001 requires Temperature Measurement.",
                "Temperature Measurement is a core function that derives the "
                "cabin air temperature from sensor readings.",
                "The HVAC Controller HC-1 uses CX100 for temperature sensing.",
            ]),
            ("2 System Context", [
                "An STM32 MCU runs the control firmware and communicates with "
                "CX100 over a shared bus.",
            ]),
        ],
    )

    # -- Doc B: hardware design specification --------------------------
    _doc(
        out_dir / "02_HC1_HardwareDesign.docx",
        "HC-1 Hardware Design Specification Rev 1.0",
        [
            ("HC-1 Hardware Design Specification Rev 1.0", [
                "Document No: HC-DSN-002",
                "Acme Robotics is a company specializing in environmental "
                "control systems.",
            ]),
            ("1 Processing", [
                "STM32L496 is a low-power microcontroller that serves as the "
                "application processor.",
            ]),
            ("2 Sensing", [
                "The TMP117 is a digital temperature sensor that measures the "
                "cabin air temperature.",
                "TMP117 implements the Temperature Measurement function.",
                "The HVAC Controller HC-1 uses I2C to communicate with the "
                "TMP117.",
                "I2C is a two-wire serial communication protocol between "
                "integrated circuits.",
                "The TMP117 uses I2C for its register interface.",
                "The TMP117 complies with ISO 16750.",
            ]),
            ("3 Storage", [
                "The M24C64 EEPROM is a non-volatile memory for calibration "
                "data.",
            ]),
            ("4 Operating Modes", [
                "Controller Mode is an operating function where the unit "
                "regulates autonomously.",
                "Remote Mode is an operating function where setpoints arrive "
                "over the external interface.",
                "The unit works together with the EMS (Energy Management "
                "System) of the vehicle.",
            ]),
            ("5 Experimental", [
                "The Zorblax Array is a quantum-phase diffractometer.",
            ]),
        ],
    )

    # -- Doc C: test specification --------------------------------------
    _doc(
        out_dir / "03_HC1_TestSpecification.docx",
        "HC-1 Test Specification Rev 1.0",
        [
            ("HC-1 Test Specification Rev 1.0", [
                "Document No: HC-TST-003",
                "TC45 is a test case that validates the cabin temperature "
                "accuracy.",
                "TC45 validates the temperature accuracy of the TMP117.",
                "TC45 verifies REQ-HC-001.",
                "The STM32L496VGT6 is flashed with firmware during the "
                "production test.",
            ]),
        ],
    )

    # -- Doc D: requirement matrix (xlsx) --------------------------------
    wb = Workbook()
    ws = wb.active
    ws.title = "Requirements Matrix"
    ws.append(["Requirement ID", "Description", "Test Case", "Standard"])
    ws.append(["REQ-HC-001",
               "The system shall measure cabin air temperature",
               "TC45", "ISO 16750"])
    ws.append(["REQ-HC-002",
               "The system shall monitor cabin humidity",
               "TC47", ""])
    wb.save(str(out_dir / "04_HC1_Requirement_Matrix.xlsx"))

    # -- Doc E: requirements spec of a SECOND product --------------------
    _doc(
        out_dir / "05_AQM2_Requirements.docx",
        "AQM-2 Requirements Specification Rev 1.0",
        [
            ("AQM-2 Requirements Specification Rev 1.0", [
                "Document No: AQM-REQ-001",
                "The AQM-2 is an air-quality monitoring product from Acme "
                "Robotics.",
            ]),
            ("1 Requirements", [
                "REQ-AQM-001: The AQM-2 shall monitor relative humidity in "
                "the cabin.",
                "SHT45 is a humidity sensor with a polled register interface.",
                "The AQM-2 uses I2C to read the SHT45.",
            ]),
        ],
    )

    # -- Doc A v2: SAME document family, revision 2.0 (supersedes v1) ----
    _doc(
        out_dir / "06_HC1_Requirements_Rev2.docx",
        "HC-1 Requirements Specification Rev 2.0",
        [
            ("HC-1 Requirements Specification Rev 2.0", [
                "Document No: HC-REQ-001",
                "Issued by Acme Robotics.",
                "The HVAC Controller HC-1 is a thermal management product "
                "developed by Acme Robotics.",
            ]),
            ("1 Functional Requirements", [
                "REQ-HC-001: The HVAC Controller HC-1 shall measure cabin air "
                "temperature with an accuracy of +/- 0.5 C.",
                "REQ-HC-001 requires Temperature Measurement.",
                "Temperature Measurement is a core function that derives the "
                "cabin air temperature from sensor readings.",
                "The HVAC Controller HC-1 uses CY200 for temperature sensing.",
            ]),
            ("2 System Context", [
                "An STM32 MCU runs the control firmware and communicates with "
                "CY200 over a shared bus.",
            ]),
        ],
    )

    # -- Doc G: unknown/other document ------------------------------------
    (out_dir / "07_notes.txt").write_text(
        "Calibration drift at cold start needs a note for the supplier "
        "meeting.\nRemember to ask about lead times and packaging.\n",
        encoding="utf-8")

    return out_dir


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else \
        Path(__file__).parent / "sample_dataset"
    print(f"sample dataset written to {build(target)}")
