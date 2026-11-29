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

`generate --pdf` writes the same parts as CAD-style vector PDFs with a text layer, without scan
effects. `misreads` needs no model: it plants reading mistakes and counts what the drawing checks catch
(see below).

```bash
python -m swissnc.bench misreads --count 1000 --seed 50000 --json misreads.json
```

`screen` needs no model either: it counts how many values a person checks on the confirm screen and how
many of them the screen can mark on the drawing.

```bash
python -m swissnc.bench screen --count 1000 --seed 80000
```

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

### Planted reading mistakes

27 November 2026. Correct requirements for 1,000 PDF drawings (seeds from 50000, not used while
building the checks), then one mistake planted at a time. Caught means `drawing_text` or
`drawing_geometry` gave a failure or a question.

| Planted mistake | Caught |
| --- | --- |
| a digit of a diameter misread | 1,000 of 1,000 |
| a digit of a position misread | 998 of 1,000 |
| a diameter tolerance misread | 1,000 of 1,000 |
| a stretch merged into its neighbour | 937 of 937 |
| a stretch left out | 1,000 of 1,000 |
| the wrong material | 1,000 of 1,000 |
| a chained length read from the datum | 477 of 565 (84%) |
| two diameters swapped | 0 of 1,000 |

Correct requirements raised an objection on 0 of 1,000 drawings.

Read these numbers narrowly:

- The drawings come from the generator the checks were developed against, with clean text. Real CAD
  drawings carry more notes, tables and callouts, so expect false alarms there; none has been tried.
- A real reader's mistakes may be of other kinds, or several at once.
- Swapped numbers pass because only the text is compared, not where it sits. Catching them needs the
  dimension's position on the page, or a second reader.
- Length tolerances are not compared, so no mistake in them was planted.

### Confirm screen

29 November 2026. 1,000 PDF drawings from seed 80000, not used while building the screen. Correct
requirements, every value taken as read by a program.

| Measured | Result |
| --- | --- |
| values a person checks per drawing | median 14 (6 to 24) |
| values with a printed number the screen marks | 11,324 of 13,813 (82%) |
| printed dimensions marked where they were written | 9,074 of 9,074 |

The unmarked values are not printed as they stand, mostly positions that follow from chained lengths and
chamfer diameters that follow from the chamfer's size; a person traces those on the drawing. A mark shows
where a number is printed, not that it belongs to that feature. Time per drawing has not been measured,
and shop drawings carry far more than these.
