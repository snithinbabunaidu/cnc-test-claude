# Architecture

## The loop

```
upload (drawing pdf/png, notes, optional reference NC)
   |
   v
[requirements agent]  drawing -> RequirementsManifest (typed, sourced, with questions)
   |
   v
[clarify]             questions -> user answers -> manifest revised (max 2 rounds)
   |
   v
[confirm]             values a program read -> a person confirms or corrects them beside the drawing
   |
   v
+-> [planner agent]   manifest + machine + setup (+ previous findings) -> OperationPlan
|      |
|      v
|   [postprocessor]   OperationPlan -> FANUC program text          (deterministic)
|      |
|      v
|   [verifier]        program + manifest + machine -> VerificationReport   (deterministic)
|      |
|      v
|   [critic agent]    manifest + final NC + report -> Critique (advisory, never gates)
|      |
+------+  loop while release != PASS and iterations remain and the blockers are fixable
   |
   v
[gate]                deterministic; FAIL / UNKNOWN / UNSUPPORTED block
   |
   v
report: NC, backplot, checks with block numbers, assumptions, hashes, unfulfilled features
```

## Why the agents are shaped this way

The user's original idea was designer, coder, tester, verifier, watchdog, policeman. That maps onto this
system as follows, with one deliberate change: the "coder" is not a model.

| Original role | Here | Why |
| --- | --- | --- |
| Designer | requirements agent | Reads the drawing into typed features with sources and confidence. Asks instead of guessing. |
| Coder | planner agent + deterministic postprocessor | The model decides *what* (ops, tool, cutting data). Code decides *where* (coordinates, nose radius compensation, approach and retract). A model writing coordinates is the failure mode every public "AI CNC" project shares. |
| Tester | interpreter + simulator + checks | Runs on the emitted text, expands G70/G71, sweeps real insert and holder shapes through the stock. |
| Verifier | profile and coverage checks + critic agent | The deterministic part compares the simulated surface with the manifest. The critic is a second, independent reader that sees the drawing and the NC but not the planner's reasoning. |
| Watchdog | hashes on NC and manifest in every report; per-iteration artifacts on disk | A report is only valid for the exact bytes it names. |
| Policeman | `decide_release` | Deterministic. No agent output is an input to it. |

Independence matters more than the number of agents. The planner and the verifier never share a
computed value: the planner builds the profile from the manifest; the verifier samples the simulated
surface and compares it to the manifest again. If both were wrong in the same way, it would be because
the manifest is wrong, which is why the manifest carries sources and questions.

## Data contracts

All stage boundaries are Pydantic models in `swissnc/schemas.py`:

- `RequirementsManifest` (features, dims with source/confidence, questions, a person's confirmation)
- `OperationPlan` (operations with tool ids, profiles as (z, x_dia) points, cutting data, unfulfilled features)
- `VerificationReport` (checks with PASS/FAIL/WARN/UNKNOWN/UNSUPPORTED, findings with block labels, assumptions, hashes)

Model calls use structured outputs (JSON schema constrained), so a stage either gets a valid object or an error.
No prose parsing anywhere.

## Model adapter

`swissnc/llm/client.py` is the only file that knows about the Anthropic SDK. Key from `ANTHROPIC_API_KEY`,
model from `SWISSNC_MODEL`. Refusal fallbacks are on by default so a classifier decline does not kill a job.
Usage (tokens, seconds, model actually used) is logged per call and returned with the job.

## Web layer

FastAPI serves the API under `/api` and the static page from `frontend/`. Jobs run in worker threads, stream
events over SSE, block on user answers and confirmations with threading events, and persist to `data/jobs/<id>/`. Every
iteration's manifest, plan, program and report are written to `data/jobs/<id>/artifacts/`.

## What is deliberately not here yet

- Second path (HEAD2): sub-spindle pick-off, cut-off, waits. The generator emits the HEAD1 machining section;
  the shop's proven wrapper (`templates/star_head1_wrapper.nc`) supplies the rest.
- Live tools, cross holes, knurl, threads: the manifest records them, the planner marks them unfulfilled.
- STEP/CAD ingestion (build123d is the intended route).
- Tool nose radius compensation via G41/G42 in the interpreter: programs are emitted in G40 with compensated
  coordinates, and foreign programs using G41/G42 are reported with the comp state but not offset in simulation.
