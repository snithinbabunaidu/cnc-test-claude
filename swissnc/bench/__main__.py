"""Command line for the drawing-reader benchmark. See docs/BENCHMARK.md.

  python -m swissnc.bench generate --out data/bench/v1 --count 3000
  python -m swissnc.bench read     --cases data/bench/v1 --answers data/bench/v1-answers --reader ollama:MODEL --limit 20
  python -m swissnc.bench score    --cases data/bench/v1 --answers data/bench/v1-answers
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from pathlib import Path

from .generate import generate
from .misreads import format_measurement, measure
from .score import format_report, score_run
from .screen import format_screen, measure_screen

READER_NOTES = ("Datum A is the front face of the part: it is Z0, and +Z runs from datum A into the part. "
                "X values are diameters. Dimensions in parentheses are for reference only.")


def read_cases(cases: Path, answers: Path, reader: str, limit: int | None) -> None:
    """Run today's requirements extractor on each drawing with a local (ollama:) or Claude (claude:) model."""
    from ..agents.agents import extract_requirements
    from ..verify import load_machine

    provider, _, model = reader.partition(":")
    if provider == "ollama" and model:
        from ..llm.local import LocalLLM
        llm = LocalLLM(model)
    elif provider == "claude" and model:
        from ..llm.client import LLM
        if not LLM.configured():
            sys.exit("Set ANTHROPIC_API_KEY to use a Claude reader. Drawings are sent to Anthropic.")
        llm = LLM(model=model)
    else:
        sys.exit("--reader must be ollama:MODEL or claude:MODEL")
    machine = load_machine("star_sv32jii_fanuc18itb")
    setup = machine["setups"]["default"]
    answers.mkdir(parents=True, exist_ok=True)
    index = json.loads((cases / "index.json").read_text(encoding="utf-8"))
    for number, entry in enumerate(index[:limit], start=1):
        target, error = answers / f"{entry['id']}.json", answers / f"{entry['id']}.error.txt"
        if target.exists():
            continue
        started = time.monotonic()
        try:
            manifest = extract_requirements(llm, [cases / entry["image"]], READER_NOTES, machine, setup)
        except Exception as problem:  # a failed reading is a result: record it and go on
            error.write_text(f"{type(problem).__name__}: {problem}", encoding="utf-8")
            print(f"{number}: {entry['id']} failed: {problem}", flush=True)
            continue
        error.unlink(missing_ok=True)
        target.write_text(manifest.model_dump_json(indent=1), encoding="utf-8")
        print(f"{number}: {entry['id']} read in {time.monotonic() - started:.0f} s", flush=True)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m swissnc.bench", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    g = commands.add_parser("generate", help="write drawings with known answers")
    g.add_argument("--out", type=Path, required=True)
    g.add_argument("--count", type=int, default=3000)
    g.add_argument("--seed", type=int, default=1)
    g.add_argument("--pdf", action="store_true", help="CAD-style vector PDFs with a text layer, instead of images")
    r = commands.add_parser("read", help="read the drawings with a model")
    r.add_argument("--cases", type=Path, required=True)
    r.add_argument("--answers", type=Path, required=True)
    r.add_argument("--reader", required=True, help="ollama:MODEL or claude:MODEL")
    r.add_argument("--limit", type=int)
    s = commands.add_parser("score", help="score answers against the truth")
    s.add_argument("--cases", type=Path, required=True)
    s.add_argument("--answers", type=Path, required=True)
    s.add_argument("--limit", type=int)
    s.add_argument("--json", type=Path, help="also write the full report here")
    m = commands.add_parser("misreads", help="plant reading mistakes and count what the model-free checks catch")
    m.add_argument("--count", type=int, default=500)
    m.add_argument("--seed", type=int, default=1)
    m.add_argument("--json", type=Path, help="also write the full report here")
    c = commands.add_parser("screen", help="count what a person checks on the confirm screen and what it marks")
    c.add_argument("--count", type=int, default=500)
    c.add_argument("--seed", type=int, default=1)
    args = parser.parse_args(argv)

    if args.command == "screen":
        with tempfile.TemporaryDirectory() as workdir:
            print(format_screen(measure_screen(args.count, args.seed, Path(workdir))))
    elif args.command == "misreads":
        with tempfile.TemporaryDirectory() as workdir:
            report = measure(args.count, args.seed, Path(workdir))
        print(format_measurement(report))
        if args.json:
            args.json.write_text(json.dumps(report, indent=2), encoding="utf-8")
    elif args.command == "generate":
        started = time.monotonic()
        index = generate(args.out, args.count, args.seed, progress=lambda m: print(m, flush=True), vector=args.pdf)
        print(f"{len(index)} cases in {args.out} ({time.monotonic() - started:.0f} s)")
    elif args.command == "read":
        read_cases(args.cases, args.answers, args.reader, args.limit)
    else:
        report = score_run(args.cases, args.answers, args.limit)
        print(format_report(report))
        if args.json:
            args.json.write_text(json.dumps(report, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
