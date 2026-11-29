# SwissNC re-architecture proposal

Date: 27 November 2026. Status: proposal for discussion. Nothing here is built, apart from a
throwaway motion-time estimate (results in section 5).

## Goal

Drawing in. Proven program, cycle time and evidence out. Minutes of human confirmation instead of
hours of programming.

"On its own" means the system runs end to end without a programmer for part families it has been
qualified on, and asks specific questions otherwise. A person still approves, sets up the machine
and measures the first part. Autonomy grows one family at a time.

| Measure | Proposed target (agree with the shop) |
| --- | --- |
| Human time per part | from about 8 h (confirm the split) to under 30 min |
| Wrong dimensions that were not flagged | 0 on the benchmark |
| Simulated vs. measured cycle time | within 10% |
| Parts in a qualified family needing no program edits | measure first, then raise |

## What limits the current design

- Drawing reading has no deterministic check. The planner and verifier both work from the extracted
  manifest, so a confidently misread number passes every deterministic check. The only guard is a
  second model review, which raised a false material mismatch in the 16 September test.
- `Dim` stores value, tolerance, source and confidence, but not where on the drawing it came from.
- `turned_profile()` fills gaps by carrying the last radius forward. Nothing solves whether the
  dimensions are complete and consistent.
- The default planner knows face, rough and finish with one OD tool. The machine holds more: 4 gang
  turning tools plus 2 optional, an 8-face turret and powered tools.
- There is no time model. Playback speed is blocks per second.
- HEAD1 only: no sub-spindle, cut-off, cross holes, threads or knurl.
- There is no benchmark and no library of proven jobs, so improvement cannot be measured.

## Target architecture

```mermaid
flowchart TD
    IN[STEP / DXF / PDF / scan] --> RD[Readers: vision model + second reader]
    RD --> SV[Geometry solver]
    SV --> CF[Confirm flagged values on the drawing]
    CF --> PM[Part model]
    LIB[(Tool library, cutting data, proven jobs)] --> PL
    PM --> PL[Planner + optimizer]
    PL --> PO[Deterministic postprocessor]
    PO --> SIM[Simulator + cycle time]
    SIM -- fails --> RP[Repair agent: typed plan edits]
    RP --> PL
    SIM -- passes --> GATE[Release gate]
    GATE --> OK[Human approval, setup, first article]
    OK -- measured size and time --> LIB
```

Kept from v0.2: AI proposes, code disposes. AI never writes G-code and never overrides a failed
check. Change: an AI finding becomes an item a person must clear against a specific value or block,
not a free-text veto.

## 1. Reading drawings

Do not take dimensions from pixels. The written dimension is the authority and drawings are often
not to scale. Pixels are also too coarse: one pixel of a 300 DPI scan is 0.0033 in on paper, wider
than a whole +/-0.001 in tolerance band at 1:1. Use drawn geometry only to catch gross misreads.

Take the best source available:

1. **STEP model.** Exact nominal geometry. For a turned part, section through the axis to get the
   profile; no AI needed. Tolerances, threads, finish and material still come from the drawing
   (I found no mature open-source reader for AP242 semantic PMI).
2. **DXF.** Dimension entities carry values and definition points; no OCR.
3. **Vector PDF.** Read text and line positions directly; OCR only where text is drawn as outlines.
4. **Scan or photo.** Deskew, render at high resolution, split into views, title block and notes,
   then read the crops. Reading a whole dense sheet in one pass localizes poorly.

Then verify:

- Two independent readers must agree on every number.
- A geometry solver attaches dimensions to profile segments and reports missing, conflicting or
  impossible ones (a chain that does not add up, a diameter larger than stock).
- The part is redrawn from the extracted values and overlaid on the drawing.
- The machinist clicks only flagged items. Every value keeps its box on the page.
- If a dimension is missing, a scaled estimate may appear inside the question. It is never used
  silently.

## 2. The part model (the spine)

Replace the flat feature list with:

- profile: ordered segments (line, arc, chamfer) in (Z, diameter), each linked to the dimensions
  that control it
- off-axis features: cross holes, flats, slots, threads, knurls, with position and angle
- tolerances, GD&T, surface finish, material and condition
- provenance per value: source, page box, which readers agreed, who confirmed

It exports to a 3D solid (build123d) for viewing and for comparison with a customer STEP file.

## 3. Planning: reuse first, then generate

- **Mine the shop's proven programs.** Run each through the interpreter and simulator to recover
  geometry, tools, operation order and time. This gives templates in the shop's own style, ground
  truth to score the drawing reader against without hand labeling, and a test of the simulator.
  It needs G41/G42 and two-channel support in the interpreter first.
- **Retrieve** the closest past part (diameters, lengths, length/diameter ratio, features, material)
  and re-parameterize its program.
- **Otherwise compose** from operation templates with preconditions: face, single-pass Swiss turn,
  back-turn, groove, thread, cross drill, knurl, cut-off, pick-off.
- **Cutting data** comes from the shop's table, then the tool maker. Never from a language model.
  Required finish bounds feed (theoretical Ra = f^2 / (32 r)).
- **Schedule** the two channels and tool order with a constraint solver (OR-Tools CP-SAT).
- **Search** variants (single or multi pass, depth, feed). The simulator is the judge: take the
  fastest variant that passes every check.
- **Repair:** an LLM agent edits failed plans through typed tools (change tool, split a pass, add a
  groove operation), with limited retries, then asks a question.

## 4. Postprocessor

Stays deterministic. Add HEAD2, wait codes, sub-spindle pick-off and cut-off, inside the shop's
proven wrapper.

## 5. Simulation and cycle time

| Level | Content | Size of work |
| --- | --- | --- |
| 1 (exists) | 2D turning material removal, tool and holder contact | done |
| 2 | Time model: constant surface speed with RPM clamp, feed per revolution, rapids with acceleration, spindle spin-up, M-code durations, two-channel timeline with waits | small |
| 3 | 3D material removal for cross holes and milling | medium |
| 4 | Full-machine collision | large; buy it |

Level 2 is calibrated against stopwatch times from the real machine. Its output is a timeline per
channel, the bottleneck operation and parts per hour.

### First estimate from the existing interpreter

Motion only: no acceleration, spin-up, M-code actions, cut-off or pick-off. Rapid rate assumed at
24 to 35 m/min (the spec sheet lists none; the choice changes the total by under 1 s).

| O3201 phase | Time |
| --- | ---: |
| Roughing (G71) | 320 s |
| Semi-finish | 58 s |
| Finish (G70) | 58 s at 0.002 ipr; 116 s as the interpreter currently models it |
| Facing, approach, rapids | 8 s |
| **Total** | **7.4 to 8.4 min** |

- Roughing plus semi-finish is 75 to 85% of the motion time.
- A single full-depth pass would be about 1.1 min of motion. It needs 0.088 to 0.127 in radial
  depth of cut in 440C. The shop must say whether tool, finish and support allow it. Spindle power
  looks adequate (rule-of-thumb estimate about 0.5 kW against a 5.5 kW rating).
- Correction: an earlier version called the 0.001 finish feed a likely simulator bug. The FANUC
  0i-TC manual says an F word in the G71 block does not apply to G70, so the 116 s and 8.4 min
  figures are the better estimate. Confirm on this machine.
- For comparison only: the generated no-key program takes 3.2 min but leaves features unmade.

## Where AI goes

| Job | What does it | Runs | Module |
| --- | --- | --- | --- |
| Find views, title block, notes on a scan | vision model | cloud or local | `ingest/` |
| Read callouts and link them to geometry | Claude Opus 5.5 or Fable 5.2; local option Qwen3-VL 32B | cloud or local | `readers/` |
| Second reading of the numbers | OCR (PaddleOCR, eDOCr2) or Claude Sonnet 5.5 | local or cloud | `readers/` |
| Check dimensions are complete and consistent | geometry solver, no AI | local | `partmodel/` |
| Ask the machinist questions | Sonnet 5.5 | cloud or local | `review/` |
| Choose operations | rules and templates; LLM only for unusual features | local first | `plan/` |
| Find similar past parts | feature similarity; embeddings later | local | `knowledge/` |
| Speeds and feeds | shop table; regression on shop data later | local | `knowledge/` |
| Order and overlap operations | constraint solver, no AI | local | `plan/` |
| Repair failed plans, explain results | Opus 5.5 agent with typed tools | cloud or local | `plan/` |
| Second opinion on the final program | Sonnet 5.5 | cloud or local | `review/` |
| Sort incoming files | plain code, or Haiku 5.5 | | `ingest/` |
| G-code, simulation, cycle time, release | no AI | local | `post/`, `sim/`, `verify` |

**Reliability.** On MechVQA (2026), dimension and annotation questions on mechanical drawings, the
best general model scored 87.7 (Gemini 3 Pro preview), Qwen3-VL 32B 86.7, Claude Sonnet 4.5 78.7,
and a domain-tuned 4B model 90.7. These are older model generations, and I read the results from a
summary of the paper. Even so, roughly one wrong answer in eight is why every value needs a second
check, and why a tuned local reader may pay off later.

**Cost.** Claude list price per million tokens, input/output: Fable 5.2 $8/$40, Opus 5.5 $4/$20,
Sonnet 5.5 $2/$10, Haiku 5.5 $0.10/$0.50 (prompts up to 100k). My estimate is $0.50 to $1.50 per
drawing with two readers. Pick models by benchmark score, not by price.

**Local only.** The project has tested only 2B and 8B models. A 32B model needs roughly 24 to 48 GB
of GPU memory and has to earn its place on the same benchmark.

The code already has a Claude adapter and an Ollama adapter that take the same `structured()` call.
Version 0.2 wires only Ollama.

## Build or buy the back end

ESPRIT EDGE, CAMWorks 2026 and Mastercam Swiss already program Swiss machines, and ESPRIT EDGE
advertises digital-twin simulation and time studies. I found no product that goes from a 2D drawing
to a verified Swiss program unattended, and no public ESPRIT EDGE automation API (ask the vendor).
CloudNC's AI CAM covers milling, not lathes.

Recommendation: build the front half (drawing to part model to plan). Keep our own post and
simulator for simple turned families. Use commercial CAM or simulation for machine-level collision
checks if the shop already owns it.

## Keep, change, add

| Current code | Verdict | Change |
| --- | --- | --- |
| `swissnc/nc/` | keep | G41/G42, HEAD2, G70 feed |
| `swissnc/sim/` | keep, extend | time model, later 3D |
| `swissnc/checks/`, `verify.py` | keep | check against the part model; sweep stock tolerance |
| `swissnc/post/` | keep, extend | two channels, cut-off, more tools |
| manifest in `schemas.py` | replace | part model with page boxes |
| `agents/`, `llm/` | keep adapters | readers behind one interface, reconciliation |
| `planner_default.py` | replace | templates, retrieval, optimizer |
| `orchestrator.py` | simplify | fixed state machine; agents only for questions and repair |
| `api/`, `frontend/` | keep shell | confirm-on-drawing screen, time chart |
| new | add | `ingest/`, `partmodel/`, `knowledge/`, `eval/` |

## Roadmap

| Phase | Deliverable | Done when |
| --- | --- | --- |
| 0 | Benchmark: synthetic drawing generator and scorer; collect shop drawings, proven programs, measured times | current and candidate readers have scores |
| 1a | Drawing reader, part model, solver, confirm screen | no unflagged wrong dimension on the benchmark; confirmation under 10 min |
| 1b | Cycle-time engine and audit of proven programs (parallel with 1a) | within 10% of stopwatch |
| 2 | One family end to end (the O3201 pin): templates, back-turn or groove, cut-off, repair loop | simulated part matches drawing; time at or below the proven program |
| 3 | Two channels, sub-spindle, live tools, 3D simulation, schedule optimizer | matches proven two-channel programs in simulation and time |
| 4 | Learn from the shop: retrieval, machine data, tuned local reader if volume justifies | less human time per part, quarter on quarter |

Phase 0 can start without the shop by extending `scripts/create_demo_drawing.py`.

## Open decisions

1. May drawings go to a cloud AI? Check customer contracts and export-control rules.
2. Which part family comes first?
3. What CAM and simulation software does the shop own?
4. Can the shop share past drawings, proven programs, setup sheets and measured cycle times?

## Sources

- [Claude pricing](https://platform.claude.com/docs/en/about-claude/pricing)
- [Claude vision limits](https://platform.claude.com/docs/en/build-with-claude/vision)
- [MechVQA benchmark](https://arxiv.org/html/2605.30794)
- [Multi-stage drawing extraction](https://arxiv.org/pdf/2510.21862v2)
- [eDOCr2 paper](https://mdpi.com/2075-1702/13/3/254)
- [OpenCASCADE forum: reading STEP GD&T](https://dev.opencascade.org/content/reading-step-gdt-information)
- [Star SV-32JII spec sheet](https://starcnc.com/wp-content/uploads/2016/08/SV-32JII-SpecSheet.pdf.pdf)
- [ESPRIT EDGE Swiss machining](https://hexagon.com/products/esprit-edge-swiss-machining)
- [CAMWorks 2026 Swiss](https://camworks.com/news-and-articles/hclsoftware-releases-swiss-machining-hcl-camworks-2026/)
- [Mastercam Swiss](https://www.camcut-group.com/en-us/softwares/mastercam/mastercam-swiss/)
- [CloudNC CAM Assist](https://www.cloudnc.com/)
