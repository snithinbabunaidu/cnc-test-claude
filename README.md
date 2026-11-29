# swissnc: drawing to verified FANUC program for a Star SV-32JII Swiss lathe

## Windows evaluation 0.2

The current desktop workflow uses **local Ollama vision models**, independent drawing/NC review,
deterministic posting and checks, interactive 3D playback of the 2D turning stock, and hash-bound human
review before NC export. Run `python run_desktop.py` or use the portable `SwissNC-Evaluation.exe`.
See [Windows quickstart](docs/WINDOWS_QUICKSTART.md) for setup, build instructions and exact limitations.
Model weights and Ollama are a separate first-time installation; manual mode works without them.

The older architecture notes below describe the original cloud prototype. The Windows UI now uses
saved local-model settings, and required AI errors/missing reviews block review approval.
This build does not include a full-machine 3D collision engine or production qualification.

Every run ends in a verdict: **Go** (for a supervised first part), **No-go** or **Question**. The
shipped machine profile is unverified, so no program gets a Go until the shop confirms it; see
[the verification model](docs/VERIFICATION_MODEL.md). Values a program read stay open until a
person confirms them beside the drawing, and when the drawing is a PDF with text the numbers are
also compared with it. A previously built `.exe` does not include this until it is rebuilt.

A web tool where a machinist drops an engineering drawing, answers a few concrete
questions, and gets back a FANUC 18i-TB program **plus the evidence** that the program
does what the drawing asks, within a stated model of the machine. It also audits an
existing program (yours or the CTO's) against the same evidence.

The model (Claude, configurable) reads drawings, plans operations and critiques the
result. It never writes G-code and it never decides release. A deterministic
postprocessor emits the program; a deterministic verifier simulates it and gates it.

## What is in the box

| Layer | Path | Model involved? |
| --- | --- | --- |
| Requirements extraction from drawings (vision, structured JSON) | `swissnc/agents/` | yes |
| Clarifying questions to the user (only for real unknowns) | `swissnc/orchestrator.py` | yes |
| Operation planning (which ops, which tool, which cutting data) | `swissnc/agents/` | yes |
| Postprocessor: plan -> FANUC 18i-TB system A program, nose radius compensated | `swissnc/post/fanuc18itb.py` | **no** |
| Parser + modal interpreter (G-code system A, G70/G71 expansion, Star M codes) | `swissnc/nc/` | **no** |
| 2D axisymmetric turning simulator (stock, insert + holder envelopes, collisions) | `swissnc/sim/` | **no** |
| Checks: dialect, units, positions, spindle/feed, collisions, guide-bushing support, profile vs drawing, shoulder locations, coverage | `swissnc/checks/` | **no** |
| Release gate: FAIL / UNKNOWN / UNSUPPORTED all block; nothing can waive it | `swissnc/verify.py` | **no** |
| Independent critic (reads the final NC and the drawing, not the planner) | `swissnc/agents/` | yes (advisory) |
| Web UI + job API with live progress | `swissnc/api/`, `frontend/` | no |
| Machine profile with provenance and `verified: false` flags | `machines/` | no |

## Run it

```bash
python -m venv .venv
.venv/Scripts/activate            # Windows; use source .venv/bin/activate elsewhere
pip install -e ".[dev]"
set ANTHROPIC_API_KEY=sk-ant-...  # the model key; swap it for the shop's own key later
python run_server.py              # http://127.0.0.1:8765
```

**No key? It still works.** Without `ANTHROPIC_API_KEY` the drawing reader and the critic are off;
you type the requirements into the form (or upload a `manifest.json`), a deterministic planner builds
the operations, and the same postprocessor and verifier run locally. `docs/HOW_TO_USE.md` walks
through it.

Model selection: `SWISSNC_MODEL` (default `claude-fable-5-1`). The CTO can point it at any
Claude model id, or at their own key, without touching code.

Audit an existing program from the command line (no key needed):

```bash
python -m swissnc.verify examples/o3201_friend.nc examples/o3201_manifest.json
```

Tests:

```bash
python -m pytest -q
```

## The rules the system lives by

1. A number without a source is not a requirement. Every dimension carries where it
   came from and how confident the reader was. Unknowns stay unknown and become questions.
2. Agents propose, code emits, code verifies. The verifier only ever sees the final NC text,
   the requirements manifest and the machine profile. It never sees the planner's story.
3. Release needs evidence. A check that could not run (UNKNOWN) or met something it does
   not model (UNSUPPORTED) blocks release exactly like a FAIL.
4. The machine profile is a model, not the machine. Fields marked `verified: false` must be
   confirmed on the shop floor before the gate is trusted for production.

## What it proves and what it does not

Within the model it proves: the program parses, every code is understood, positions are known,
no rapid or holder move touches modeled stock, feed moves with the spindle stopped do not
exist, the simulated finished profile matches the drawing within tolerance, every drawing
feature has an operation, and the cutting data is inside the qualified envelope.

It does not prove: tool offsets were measured correctly, the insert is the one in the setup
record, chatter, deflection of a 5.4 in long 0.199 in shaft, chip control, surface finish,
or anything about the second path (sub-spindle, pick-off, cut-off). Those need setup
confirmation and a first-article measurement. See `docs/VERIFICATION_MODEL.md`.

## Documents

- `docs/HOW_TO_USE.md` - for the machinist: install, generate, audit, read the report.
- `docs/ARCHITECTURE.md` - how the pieces fit and why.
- `docs/VERIFICATION_MODEL.md` - exactly what the simulator models, its assumptions, and the mutation tests.
- `docs/BENCHMARK.md` - the drawing-reader benchmark: how to run it and the results so far.
- `docs/O3201_REVIEW.md` - the verifier's verdict on the supplied program, block by block.
- `docs/QUESTIONS_FOR_THE_SHOP.md` - what we need from the friend and the CTO to make this real.
- `docs/MACHINE_PROFILE_SOURCES.md` - where every machine fact came from and its confidence.
- `docs/ORIGINAL_BLUEPRINT_2026-09-08.md` - the assessment that started this.
