# Drawing-reader benchmark

How well does a reader turn a drawing into the right numbers? This benchmark answers it with
generated turned-part drawings whose correct answers are known (work package C1).

## Run it

```bash
python -m swissnc.bench generate --out data/bench/v1 --count 3000
python -m swissnc.bench read --cases data/bench/v1 --answers data/bench/v1-answers --reader ollama:qwen3-vl:8b-instruct --limit 20
python -m swissnc.bench score --cases data/bench/v1 --answers data/bench/v1-answers --json report.json
```

`--reader claude:MODEL` reads with a Claude model instead. It needs the `cloud` extra and
`ANTHROPIC_API_KEY`, sends the drawings to Anthropic and costs money per drawing.

The set is not stored in the repository: case `i` is rebuilt from seed `i`, identically on a machine
with the same fonts.

## What is generated

- Turned profiles of 2 to 6 stretches: cylinders, sometimes a taper, sometimes a front chamfer.
- Inch and metric drawings.
- Lengths dimensioned from the datum, chained, or mixed; sometimes an overall length in parentheses.
- Plus/minus, one-sided, limit and title-block general tolerances.
- Datum A (the front face, Z0) at the left or the right.
- Lengths that are not to scale, break symbols, several fonts and line weights.
- About half the cases look scanned: grey, slightly rotated, blurred, noisy and lower resolution.

Each truth file is a `PartModel`: every dimension as written with its box on the page, and the
profile those dimensions define.

## Scoring

Compared in inches to 0.00005 in: units, material, condition, stock limits, overall length, and for
each stretch its start, end and diameter limits (end diameters for tapers and chamfers).

| Outcome | Meaning |
| --- | --- |
| correct | matches the drawing |
| wrong or missing, **flagged** | the reader marked it low-confidence or assumed, or asked a question, so a person sees it |
| wrong or missing, **silent** | nothing marks it; it would flow into a program |
| invented | a stretch the drawing does not have |

The target for the product is **no silent errors**. A reader that only raises its share of correct
values is not enough.

## Limits

- These are clean, regular drawings of simple turned parts. Real shop drawings are harder: section
  views, hole callouts, geometric tolerances, hand notes, revision clouds, poor scans.
- A reader tuned on generated drawings can look better than it is. Real drawings with proven answers
  are still needed before any claim about production use.
- No third-party drawings are included.

## Results

27 November 2026.

A set of 3,000 cases (seeds 1-3000) generates in about 8 minutes and takes about 570 MB. All 3,000
pass automatic checks: dimension boxes on the page, no overlapping text on unscanned drawings, every
position derivable from the written dimensions, and the truth scoring perfectly against itself.

| Reader | Drawings | Values correct | Silent errors |
| --- | --- | --- | --- |
| Pilot: a separate Claude agent (the session's default model) reading the images directly | 12 (seeds 101-112; 7 scanned, 3 metric) | 268 of 268 | 0 |
| Product pipeline with a local model | not run (Ollama is not installed on this PC) | | |
| Product pipeline with a Claude model | not run (no API key set) | | |

The pilot is not the product pipeline: the agent got the conventions and an answer format in plain
words and read each image once. Its tool-call count (24) matches one read per drawing and one write
per answer; its log was not available to check further.

**What this shows is that the drawings are too easy**, not that reading is solved. With no errors in
12 parts, the true share of parts with an error could still be about 25% (95% confidence). Before the
benchmark can separate readers it needs harder cases (vertical dimension text, smaller and denser
text, poorer scans, holes, threads, geometric tolerances, more than one view) and a run of hundreds
of drawings.
