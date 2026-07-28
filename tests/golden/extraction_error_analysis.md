# Extraction Error Root-Cause Analysis Report

This report analyzes the **14 human-confirmed INCORRECT graph candidates** identified during the 20-case human calibration run.

---

## Executive Summary

- **Total Human Reviewed Candidates**: 20
- **Total Human-Confirmed Incorrect Candidates**: 14
- **Dominant Pipeline Stage Failures**: 
  - **RELATIONSHIP EXTRACTION**: 8 errors (57.1%)
  - **ENTITY CLASSIFICATION**: 5 errors (35.7%)
  - **ENTITY EXTRACTION**: 1 error (7.1%)
- **Dominant Document Formats**:
  - **PDF**: 6 errors (42.9%) — Schematics and configuration reports
  - **DOCX**: 5 errors (35.7%) — Software and requirements specifications
  - **XLSX**: 3 errors (21.4%) — BOMs and structured requirement tables

---

## Breakdown Tables

### Top-Level Category Distribution

| Error Category | Count | Percentage |
|---|:---:|:---:|
| `FALSE_RELATIONSHIP` | 8 | 57.1% |
| `WRONG_ENTITY_TYPE` | 5 | 35.7% |
| `FALSE_ENTITY` | 1 | 7.1% |

---

### Diagnostic Subcategory Distribution

| Diagnostic Subcategory | Count | Category | Primary Failure Mode |
|---|:---:|---|---|
| `SCHEMATIC_FLATTENING` | 3 | `FALSE_RELATIONSHIP` / `WRONG_ENTITY_TYPE` | 2D PDF spatial layout loss |
| `CROSS_SENTENCE_LINKING` | 2 | `FALSE_RELATIONSHIP` | Pattern matching across sentence boundaries |
| `COMPONENT_TYPE_MISCLASSIFICATION` | 2 | `WRONG_ENTITY_TYPE` | Over-reliance on section titles |
| `INSUFFICIENT_EVIDENCE` | 2 | `FALSE_ENTITY` / `FALSE_RELATIONSHIP` | Synthetic off-chunk provenance |
| `LIST_FLATTENING` | 1 | `FALSE_RELATIONSHIP` | Parenthetical requirement title splitting |
| `COMPONENT_SIGNAL_CONFUSION` | 1 | `WRONG_ENTITY_TYPE` | Hardware part number signal fallback |
| `IDENTIFIER_MISCLASSIFICATION` | 1 | `WRONG_ENTITY_TYPE` | Peripheral peripheral -> ECU mapping |
| `PIN_SIGNAL_CONFUSION` | 1 | `WRONG_ENTITY_TYPE` | GPIO pin -> Function mapping |
| `COOCCURRENCE_ONLY` | 1 | `FALSE_RELATIONSHIP` | List item co-occurrence |

---

### Pipeline Stage Distribution

| Pipeline Stage | Count | Key Root Cause |
|---|:---:|---|
| **RELATIONSHIP EXTRACTION** | 8 | Sentence boundary loss, 2D PDF layout flattening, list co-occurrence |
| **ENTITY CLASSIFICATION** | 5 | Naive acronym lookup, over-reliance on section titles, missing part-number rules |
| **ENTITY EXTRACTION** | 1 | Synthesizing mentions on chunks without verbatim text |

---

### Document Format & Subtype Distribution

| Source Format | Document Subtype | Count | Main Issue |
|---|---|:---:|---|
| **PDF** | Schematic | 4 | Stream text concatenation of 2D pin/net labels |
| **PDF** | Software Specification | 2 | Peripheral list line co-occurrence |
| **DOCX** | Software Specification | 3 | Cross-sentence relationship pattern matching |
| **DOCX** | Requirements / Design | 2 | Section title over-weighting & synthetic provenance |
| **XLSX** | BOM | 2 | Transistor & IC part number type fallbacks |
| **XLSX** | Requirements Specification | 1 | Parenthetical requirement title splitting |

---

## Detailed Case Studies (14 Human-Confirmed Incorrect Cases)

### Case #1: type of boiler --REQUIRES--> level

- **Candidate Type**: `RELATIONSHIP`
- **Source Document**: `Pflichtenheft` (DOCX — software specification)
- **Human Verdict**: `INCORRECT`
- **Error Category**: `FALSE_RELATIONSHIP`
- **Diagnostic Subcategory**: `CROSS_SENTENCE_LINKING`
- **Pipeline Stage**: `RELATIONSHIP EXTRACTION`
- **Primary Source Text**:
  > "level, as this information is required by NGC_LowControl part of commissioning. Similarly in gen 2 hybrid, type of boiler"
- **Relevant Local Context**: `Previous chunk: This requirement must be executed at least once after power-on / SW reset.`
- **Root Cause**: Relationship extractor linked terms across sentence/clause boundaries because both words appeared in the same chunk.
- **Recommended Fix**: Enforce sentence/clause boundary constraints in relationship extraction unless explicit cross-sentence coreference exists.

---

### Case #2: Combi --CONNECTED_TO--> level

- **Candidate Type**: `RELATIONSHIP`
- **Source Document**: `Pflichtenheft` (DOCX — software specification)
- **Human Verdict**: `INCORRECT`
- **Error Category**: `FALSE_RELATIONSHIP`
- **Diagnostic Subcategory**: `CROSS_SENTENCE_LINKING`
- **Pipeline Stage**: `RELATIONSHIP EXTRACTION`
- **Primary Source Text**:
  > "level (Comfort, Eco/Reduced, Off) like in the tank systems.
Therefore, the software needs to know whether it is connected to a “Combi"
- **Relevant Local Context**: `Next chunk: REQ 31 <HMI_NGC_Low_Controller.DHW1.Combi.Sync.1>`
- **Root Cause**: Relationship extractor matched predicate phrase connected to across a period (.) sentence boundary.
- **Recommended Fix**: Restrict relationship pattern matching to single sentence spans.

---

### Case #3: Touch flex foil (type: Requirement)

- **Candidate Type**: `ENTITY`
- **Source Document**: `Quality System Template` (DOCX — requirements specification)
- **Human Verdict**: `INCORRECT`
- **Error Category**: `WRONG_ENTITY_TYPE`
- **Diagnostic Subcategory**: `COMPONENT_TYPE_MISCLASSIFICATION`
- **Pipeline Stage**: `ENTITY CLASSIFICATION`
- **Primary Source Text**:
  > "3.1.6.2 | Touch flex foil | Similar as used in CR20RF"
- **Relevant Local Context**: `Section: Electrical Requirements / Electrical Requirements / General requirements / Compatibility`
- **Root Cause**: Entity classifier over-relied on top-level section heading (Electrical Requirements) instead of inspecting item noun phrase.
- **Recommended Fix**: Weight entity noun-phrase features (e.g. foil, sensor, IC) above ambient section titles.

---

### Case #4: NGCLOWRF-489 - Error storing handling (Functional behaviour) --DEFINES--> Functional behaviour

- **Candidate Type**: `RELATIONSHIP`
- **Source Document**: `Sheet1` (XLSX — requirements specification)
- **Human Verdict**: `INCORRECT`
- **Error Category**: `FALSE_RELATIONSHIP`
- **Diagnostic Subcategory**: `LIST_FLATTENING`
- **Pipeline Stage**: `RELATIONSHIP EXTRACTION`
- **Primary Source Text**:
  > "NGCLOWRF-489 | Accepted | Error storing handling (Functional behaviour) | NGC-Low | Features | Functional Requirements | Error notification"
- **Relevant Local Context**: `Row entry in XLSX table`
- **Root Cause**: Extractor split requirement title on parenthetical tag (Functional behaviour) and asserted DEFINES relationship to its own tag.
- **Recommended Fix**: Do not treat parenthetical metadata in requirement titles as separate entity objects for relationship extraction.

---

### Case #5: BC846B (type: CANSignal)

- **Candidate Type**: `ENTITY`
- **Source Document**: `BOM_4077H02V00_4079H02V02` (XLSX — BOM)
- **Human Verdict**: `INCORRECT`
- **Error Category**: `WRONG_ENTITY_TYPE`
- **Diagnostic Subcategory**: `COMPONENT_SIGNAL_CONFUSION`
- **Pipeline Stage**: `ENTITY CLASSIFICATION`
- **Primary Source Text**:
  > "LolP | RT800 | | R6306 | 1267360601 | SMD, Resistor, Chip 0402, Sammelnummer | 10"
- **Relevant Local Context**: `BOM component table row`
- **Root Cause**: BOM transistor part number misclassified as CANSignal due to generic signal pattern fallback.
- **Recommended Fix**: Use BOM column context and part number regex (e.g. BC*, 2N*) to classify hardware components correctly.

---

### Case #6: DB14 (type: Database)

- **Candidate Type**: `ENTITY`
- **Source Document**: `8638904079 H02V02 Sch 4079H02V02` (PDF — schematic)
- **Human Verdict**: `INCORRECT`
- **Error Category**: `WRONG_ENTITY_TYPE`
- **Diagnostic Subcategory**: `SCHEMATIC_FLATTENING`
- **Pipeline Stage**: `ENTITY CLASSIFICATION`
- **Primary Source Text**:
  > "FH28-40S-0.5SH V201 V200 TPSMA33A TPSMA33A V3 3V 3V 3V 3V 3V 3V 15V_EMS 3V"
- **Relevant Local Context**: `Schematic component designator DB14 (Diode Bridge)`
- **Root Cause**: Naively mapped prefix DB to Database without checking PDF schematic context.
- **Recommended Fix**: Disable software acronym mappings (DB -> Database) when parsing PDF schematic documents.

---

### Case #7: ILI9488 (type: Display)

- **Candidate Type**: `ENTITY`
- **Source Document**: `CR120` (DOCX — design specification)
- **Human Verdict**: `INCORRECT`
- **Error Category**: `FALSE_ENTITY`
- **Diagnostic Subcategory**: `INSUFFICIENT_EVIDENCE`
- **Pipeline Stage**: `ENTITY EXTRACTION`
- **Primary Source Text**:
  > "Figure 34: Display Specification The Display is a- Si type TFT with Backlight. Resolution is 320 x 240 pixels (See Figure 33) in RGB Colours."
- **Relevant Local Context**: `Text mentions Display Specification but not ILI9488 in primary span`
- **Root Cause**: Entity extractor asserted entity in chunk where it does not appear in local text.
- **Recommended Fix**: Require entity mentions to be verbatim present in chunk text before attaching provenance.

---

### Case #8: TIM16 (type: ECU)

- **Candidate Type**: `ENTITY`
- **Source Document**: `Cr120 L562D200326` (PDF — software specification)
- **Human Verdict**: `INCORRECT`
- **Error Category**: `WRONG_ENTITY_TYPE`
- **Diagnostic Subcategory**: `IDENTIFIER_MISCLASSIFICATION`
- **Pipeline Stage**: `ENTITY CLASSIFICATION`
- **Primary Source Text**:
  > "CR120_Newuc26032020 Project Configuration Report LPTIM2 not secured LPTIM3 not secured LPUART1 not secured OCTOSPI1 secured * OPAMP1|2 not secured"
- **Relevant Local Context**: `MCU timer peripheral listing`
- **Root Cause**: Timer peripheral TIM16 misclassified as ECU instead of Timer/IPBlock.
- **Recommended Fix**: Add timer/peripheral pattern rules (TIM*, LPTIM*, SPI*) mapping to IPBlock/Timer.

---

### Case #9: PC14 (type: Function)

- **Candidate Type**: `ENTITY`
- **Source Document**: `8638904079 H02V02 Sch 4079H02V02` (PDF — schematic)
- **Human Verdict**: `INCORRECT`
- **Error Category**: `WRONG_ENTITY_TYPE`
- **Diagnostic Subcategory**: `PIN_SIGNAL_CONFUSION`
- **Pipeline Stage**: `ENTITY CLASSIFICATION`
- **Primary Source Text**:
  > "0055V 027TAB 402V 027TAB BAT720 V6002 V5909 BAT720 302V 027TAB 502V 027TAB 027TAB 0194V 202V 027TAB zHM8 0005Z 1 PE2 2 PE3 3 PE4 4 PE5 5 PE6 6 VBAT 7"
- **Relevant Local Context**: `MCU pinout listing in schematic`
- **Root Cause**: Schematic GPIO pin PC14 misclassified as software Function.
- **Recommended Fix**: Map GPIO pin patterns (P[A-K][0-9]+) in schematics to Pin/Signal.

---

### Case #10: TIM16 --HAS_STATE--> TIM17

- **Candidate Type**: `RELATIONSHIP`
- **Source Document**: `Cr120 L562D200326` (PDF — software specification)
- **Human Verdict**: `INCORRECT`
- **Error Category**: `FALSE_RELATIONSHIP`
- **Diagnostic Subcategory**: `COOCCURRENCE_ONLY`
- **Pipeline Stage**: `RELATIONSHIP EXTRACTION`
- **Primary Source Text**:
  > "TIM16 disabled
TIM17"
- **Relevant Local Context**: `Config report table of peripherals`
- **Root Cause**: Extractor linked adjacent timer list lines as HAS_STATE relationship based on co-occurrence.
- **Recommended Fix**: Require explicit predicate verb/preposition between items in list configurations.

---

### Case #11: TL431AQDBZRRB (type: PowerSupply)

- **Candidate Type**: `ENTITY`
- **Source Document**: `BOM_4077H02V00_4079H02V02` (XLSX — BOM)
- **Human Verdict**: `INCORRECT`
- **Error Category**: `WRONG_ENTITY_TYPE`
- **Diagnostic Subcategory**: `COMPONENT_TYPE_MISCLASSIFICATION`
- **Pipeline Stage**: `ENTITY CLASSIFICATION`
- **Primary Source Text**:
  > "[table header] Date: | 2021-08-05..."
- **Relevant Local Context**: `Voltage regulator component entry in BOM`
- **Root Cause**: Shunt regulator IC misclassified as full PowerSupply unit.
- **Recommended Fix**: Classify IC components (TL431*, TPS*) as Component/IC rather than PowerSupply.

---

### Case #12: GUARD13 --HAS_SIGNAL--> GPO312

- **Candidate Type**: `RELATIONSHIP`
- **Source Document**: `8638904079 H02V02 Sch 4079H02V02` (PDF — schematic)
- **Human Verdict**: `INCORRECT`
- **Error Category**: `FALSE_RELATIONSHIP`
- **Diagnostic Subcategory**: `SCHEMATIC_FLATTENING`
- **Pipeline Stage**: `RELATIONSHIP EXTRACTION`
- **Primary Source Text**:
  > "GUARD13 5CMOD CS8/GPO312"
- **Relevant Local Context**: `Adjacent schematic net/pin labels`
- **Root Cause**: PDF schematic stream text flattening concatenated adjacent pin/net labels into false relationship.
- **Recommended Fix**: Preserve 2D spatial layout and cell boundaries during PDF schematic text parsing.

---

### Case #13: Real Time Clock --DEFINED_BY--> CR120 board

- **Candidate Type**: `RELATIONSHIP`
- **Source Document**: `Pflichtenheft` (DOCX — software specification)
- **Human Verdict**: `INCORRECT`
- **Error Category**: `FALSE_RELATIONSHIP`
- **Diagnostic Subcategory**: `INSUFFICIENT_EVIDENCE`
- **Pipeline Stage**: `RELATIONSHIP EXTRACTION`
- **Primary Source Text**:
  > "RTC.Day>
Holiday start date is defined by <Ext_HCn.Holiday.StartYear_P>..."
- **Relevant Local Context**: `Holiday mode requirement text`
- **Root Cause**: Synthesized relationship between acronym RTC and document title CR120 board across distant text.
- **Recommended Fix**: Require direct evidence within sentence span for DEFINED_BY assertions.

---

### Case #14: CS315 --HAS_SIGNAL--> GUARD13

- **Candidate Type**: `RELATIONSHIP`
- **Source Document**: `8638904079 H02V02 Sch 4079H02V02` (PDF — schematic)
- **Human Verdict**: `INCORRECT`
- **Error Category**: `FALSE_RELATIONSHIP`
- **Diagnostic Subcategory**: `SCHEMATIC_FLATTENING`
- **Pipeline Stage**: `RELATIONSHIP EXTRACTION`
- **Primary Source Text**:
  > "CS315 3CS0/PS0 CS9/GPO4/14 4CS1/PS1 CS2/GUARD13"
- **Relevant Local Context**: `Pinout table in schematic PDF`
- **Root Cause**: Linearized PDF schematic pinout table linked separate parallel pin definitions.
- **Recommended Fix**: Do not extract HAS_SIGNAL across parallel pin definitions in schematic pinout tables.

---

## Prioritized Recommendations (P0 / P1 / P2)

| Priority | Rank | Root Cause & Issue | Frequency | Stage | Severity | Recommended General Fix |
|:---:|:---:|---|:---:|---|:---:|---|
| **P0** | 1 | **Cross-Sentence & Co-occurrence Linking** | 3 | RELATIONSHIP EXTRACTION | HIGH | Enforce single-sentence scoping for relationship pattern matching unless explicit coreference exists. |
| **P0** | 2 | **PDF Schematic Layout Loss** | 4 | RELATIONSHIP EXTRACTION / ENTITY CLASSIFICATION | HIGH | Preserve 2D spatial layout and cell coordinates during PDF schematic parsing; disable software acronym lookups (`DB` -> `Database`). |
| **P0** | 3 | **Hardware Part Number & Component Misclassification** | 5 | ENTITY CLASSIFICATION | HIGH | Incorporate hardware part number regexes (BC*, 2N*, TIM*, PC*) and BOM table header context into classifier. |
| **P1** | 4 | **Parenthetical Requirement Title Splitting** | 1 | RELATIONSHIP EXTRACTION | MEDIUM | Strip parenthetical category metadata from requirement titles prior to relationship extraction. |
| **P2** | 5 | **Off-Chunk Synthetic Provenance** | 2 | ENTITY / RELATIONSHIP EXTRACTION | LOW | Mandate verbatim string matching within chunk text before attaching provenance. |

