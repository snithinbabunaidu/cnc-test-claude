"""Exercise the packaged HTTP application with isolated synthetic data."""
import json
import argparse
import socket
import shutil
import subprocess
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument('--live', action='store_true')
args = parser.parse_args()
with socket.socket() as sock:
    sock.bind(('127.0.0.1', 0))
    port = sock.getsockname()[1]
directory = ROOT / 'data' / ('test-frozen-live' if args.live else 'test-frozen-http')
directory.mkdir(parents=True, exist_ok=True)
executable = directory / 'SwissNC-Evaluation.exe'
shutil.copyfile(ROOT / 'dist/SwissNC-Evaluation.exe', executable)
process = subprocess.Popen([str(executable), '--headless', '--port', str(port),
                            '--data-dir', str(directory)], creationflags=subprocess.CREATE_NO_WINDOW)
try:
    with httpx.Client(base_url=f'http://127.0.0.1:{port}', trust_env=False, timeout=10) as client:
        deadline = time.monotonic() + 45
        while True:
            try:
                config = client.get('/api/config').raise_for_status().json()
                break
            except httpx.TransportError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(.3)
        assert config['settings']['model'].endswith('-instruct')
        assert 'instruct' in client.get('/api/help').raise_for_status().text
        assert client.get('/api/examples').json() == ['simple_step_manifest.json']
        assert client.get('/studio.js').status_code == 200
        if args.live:
            client.put('/api/settings', json={'provider': 'ollama', 'model': 'qwen3-vl:8b-instruct'}).raise_for_status()
        else:
            client.put('/api/settings', json={'provider': 'manual'}).raise_for_status()
        source = ROOT / ('examples/simple_step_drawing.png' if args.live else 'examples/simple_step_manifest.json')
        response = client.post('/api/jobs', files={'files': (source.name, source.read_bytes(),
            'image/png' if args.live else 'application/json')}, data={'notes':
            'Synthetic HEAD1 profile test only; no cut-off requirement. Material 440C annealed. Stock diameter .375 inches.'})
        job_id = response.raise_for_status().json()['job_id']
        deadline = time.monotonic() + (1800 if args.live else 45)
        last_stage = None
        while True:
            job = client.get(f'/api/jobs/{job_id}').raise_for_status().json()
            if job['stage'] != last_stage:
                print('STAGE', job['stage'], flush=True)
                last_stage = job['stage']
            if job['status'] in ('done', 'failed'):
                break
            assert time.monotonic() < deadline
            time.sleep(.3)
        result = job['result']
        if args.live:
            (ROOT / 'dist/live-model-result.json').write_text(json.dumps(result, indent=2))
        # The shipped machine profile is unverified: the run must end in a question, never an approval.
        # (A live-model run may also end in a no-go.)
        verdict = result['verification']['verdict']
        assert verdict == 'QUESTION' or (args.live and verdict == 'NO_GO'), job
        assert client.get(f'/api/jobs/{job_id}/nc').status_code == 409
        approval = client.post(f'/api/jobs/{job_id}/approve', json={'reviewer': 'Packaged synthetic QA',
            'nc_sha256': result['verification']['nc_sha256'],
            'acknowledgements': ['drawing', 'simulation', 'setup', 'evaluation_only']})
        assert approval.status_code == 409, approval.text
        assert client.get(f'/api/jobs/{job_id}/bundle').content.startswith(b'PK')
        report = {'passed': True, 'job_id': job_id, 'verdict': verdict,
                  'moves': len(result['verification']['simulation']['moves']),
                  'checks': ['packaged HTTP startup', 'help and assets', 'synthetic examples only',
                             'job submission', 'simulation', 'export blocked',
                             'approval refused while the machine is unverified', 'diagnostic bundle']}
        (ROOT / 'dist' / ('frozen-live-test.json' if args.live else 'frozen-http-test.json')).write_text(json.dumps(report, indent=2))
        print(json.dumps(report, indent=2))
finally:
    # PyInstaller one-file uses a bootloader parent and a worker child.
    subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'], capture_output=True)
