"""Optional live integration check; uses a synthetic drawing, never shop data."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from swissnc.llm.local import request
from swissnc.orchestrator import run_job
from swissnc.pipeline import JobInputs

parser = argparse.ArgumentParser()
parser.add_argument('--model', default='qwen3-vl:2b-instruct')
parser.add_argument('--pull', action='store_true')
args = parser.parse_args()
if args.pull:
    last = None
    with request('/api/pull', {'model': args.model, 'stream': True}, timeout=1800) as response:
        for line in response:
            item = json.loads(line)
            if item.get('error'):
                raise RuntimeError(item['error'])
            key = (item.get('status'), int(item.get('completed', 0) / max(item.get('total', 1), 1) * 10))
            if key != last:
                print(key, flush=True)
                last = key
directory = ROOT / 'data' / 'test-live-model'
def emit(event):
    if event.type in ('stage', 'log', 'error'):
        print(event.type, event.message, flush=True)

result = run_job(JobInputs(directory, [ROOT / 'examples/simple_step_drawing.png'],
    notes='Synthetic HEAD1 profile test only; no cut-off requirement. Material 440C annealed. Stock diameter .375 inches. '
          'Use default OD tool. Read dimensions from the drawing; do not infer unreadable values.',
    options={'provider': 'ollama', 'model': args.model, 'reviewer_model': '', 'planner': 'deterministic'}), emit, lambda qs: {})
(directory / 'live_result.json').write_text(result.model_dump_json(indent=2), encoding='utf-8')
print('LIVE RESULT', result.release.value, result.error or '', flush=True)
if result.manifest:
    print('DIMENSIONS', [(f.kind.value, f.z_start.value if f.z_start else None,
                         f.z_end.value if f.z_end else None, f.diameter.value if f.diameter else None)
                         for f in result.manifest.features], flush=True)
sys.exit(1 if result.error else 0)
