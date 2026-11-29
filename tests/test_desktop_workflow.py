import copy
import io
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from swissnc.api.app import create_app
from swissnc.api.jobs import JobStore
from swissnc.api.review import approve, approval_valid
from swissnc.orchestrator import run_job, review_check
from swissnc.pipeline import JobInputs
from swissnc.schemas import Status, RequirementsManifest, Dim
from swissnc.requirements import inches
from swissnc.agents.agents import Critique, CritiqueFinding
from swissnc.llm.local import LocalLLM
from swissnc.verify import verify_program

ROOT = Path(__file__).resolve().parents[1]
ACK = ['drawing', 'simulation', 'setup', 'evaluation_only']


@pytest.fixture
def completed(tmp_path, monkeypatch, verified_machine):
    # Approval needs a go, and a go needs a machine profile marked verified (test only).
    monkeypatch.setattr('swissnc.orchestrator.load_machine', lambda _: copy.deepcopy(verified_machine))
    result = run_job(JobInputs(tmp_path / 'job', [ROOT / 'examples/simple_step_manifest.json'],
                               options={'provider': 'manual'}), lambda _: None, lambda _: {})
    assert result.error is None
    assert result.release == Status.PASS, result.summary
    assert result.verification.verdict == 'GO'
    return result


def test_unverified_machine_ends_in_a_question_and_cannot_be_approved(tmp_path):
    result = run_job(JobInputs(tmp_path / 'job', [ROOT / 'examples/simple_step_manifest.json'],
                               options={'provider': 'manual'}), lambda _: None, lambda _: {})
    assert result.verification.verdict == 'QUESTION'
    assert result.summary.startswith('Question')
    with pytest.raises(ValueError, match='Blocking'):
        approve(result.model_dump(mode='json'), 'Machinist', result.verification.nc_sha256, ACK)


def test_playback_is_bound_to_verification_and_has_stock_removal(completed):
    playback = completed.verification.simulation
    assert len(playback['moves']) > 10
    assert len(playback['stocks']) > 2
    assert all(m['code'] in completed.nc_text for m in playback['moves'])
    assert playback['initial'] != playback['moves'][-1]['stock']
    assert not any(m['collision'] for m in playback['moves'])
    assert completed.machine_snapshot['setups']['default']['stock_diameter'] == completed.manifest.stock_diameter.value


def test_approval_invalidates_when_any_evidence_changes(completed):
    result = completed.model_dump(mode='json')
    result['approval'] = approve(result, 'Machinist', completed.verification.nc_sha256, ACK)
    assert approval_valid(result)
    for mutate in (lambda r: r.update(nc_text=r['nc_text']+'\n'),
                   lambda r: r['manifest'].update(material='different'),
                   lambda r: r['machine_snapshot'].update(spindle_max_rpm=9999),
                   lambda r: r['verification']['checks'][0].update(summary='changed')):
        changed = copy.deepcopy(result)
        mutate(changed)
        assert not approval_valid(changed)


def test_approval_cannot_override_fail_or_missing_ai(completed):
    result = completed.model_dump(mode='json')
    result['ai_required'] = True
    with pytest.raises(ValueError, match='AI review'):
        approve(result, 'Machinist', completed.verification.nc_sha256, ACK)
    result['ai_required'] = False
    result['verification']['checks'][0]['status'] = 'FAIL'
    with pytest.raises(ValueError, match='Blocking'):
        approve(result, 'Machinist', completed.verification.nc_sha256, ACK)


def test_api_blocks_unreviewed_export_and_cross_origin_write(tmp_path, completed):
    store = JobStore(tmp_path / 'jobs')
    job = store.create('', 'star_sv32jii_fanuc18itb', 'generate')
    store._finish(job, completed)
    with TestClient(create_app(store)) as client:
        assert client.get(f'/api/jobs/{job.id}/nc').status_code == 409
        response = client.post(f'/api/jobs/{job.id}/approve', json={'reviewer': 'Test', 'nc_sha256': completed.verification.nc_sha256, 'acknowledgements': ACK})
        assert response.status_code == 200, response.text
        assert client.get(f'/api/jobs/{job.id}/nc').text == completed.nc_text
        assert client.get(f'/api/jobs/{job.id}/bundle').content.startswith(b'PK')
        assert client.put('/api/settings', json={'provider': 'manual'}, headers={'Origin': 'https://evil.example'}).status_code == 403
        assert client.get('/api/config', headers={'Host': 'evil.example'}).status_code == 403
        job.result['nc_text'] += '(tampered)'
        assert client.get(f'/api/jobs/{job.id}/nc').status_code == 409


def test_local_model_json_contract_and_no_cloud(monkeypatch):
    captured = {}
    def fake_request(path, payload=None, timeout=5):
        captured.update(path=path, payload=payload)
        return io.BytesIO(json.dumps({'message': {'content': '{"value": 0.25}'}, 'done_reason': 'stop'}).encode())
    monkeypatch.setattr('swissnc.llm.local.request', fake_request)
    model = LocalLLM('test-vision')
    dim = model.structured('test', Dim, 'Extract', [{'type': 'text', 'text': 'Drawing dimensions'}])
    assert dim.value == .25
    assert captured['path'] == '/api/chat'
    assert captured['payload']['format']['type'] == 'object'
    assert 'think' not in captured['payload']  # preserve the vision model's native response template
    assert 'JSON object matching this schema' in captured['payload']['messages'][-1]['content']
    assert model.usage.calls == 1


def test_failed_ai_review_is_blocking():
    assert review_check('ai', 'AI', None, 'offline').status == Status.UNKNOWN
    critique = Critique(ready_for_human_simulation_review=True, findings=[CritiqueFinding(severity='error', message='Wrong diameter')])
    assert review_check('ai', 'AI', critique).status == Status.FAIL


def test_local_model_rejects_truncated_json_and_remote_delegation(monkeypatch):
    def truncated(path, payload=None, timeout=5):
        result = {} if path == '/api/show' else {'done_reason': 'length', 'message': {'content': '{"value": 1}'}}
        return io.BytesIO(json.dumps(result).encode())
    monkeypatch.setattr('swissnc.llm.local.request', truncated)
    with pytest.raises(RuntimeError, match='output budget'):
        LocalLLM('test-vision').structured('test', Dim, 'Extract', [])
    def remote(path, payload=None, timeout=5):
        assert path == '/api/show'
        return io.BytesIO(b'{"remote_host":"https://remote.example"}')
    monkeypatch.setattr('swissnc.llm.local.request', remote)
    with pytest.raises(ValueError, match='remote service'):
        LocalLLM('test-vision').structured('test', Dim, 'Extract', [])


def test_metric_dimensions_convert_without_changing_original():
    manifest = RequirementsManifest(unit='mm', stock_diameter=Dim(value=25.4, unit='mm'),
                                    overall_length=Dim(value=50.8, plus=.254, unit='mm'))
    converted = inches(manifest)
    assert converted.stock_diameter.value == 1
    assert converted.overall_length.plus == .01
    assert converted.unit == 'in'
    assert manifest.unit == 'mm' and manifest.stock_diameter.value == 25.4


def test_metric_nc_and_unknown_tools_do_not_pass(completed, verified_machine):
    for nc in (completed.nc_text.replace('G20', 'G21'), completed.nc_text.replace('T100', 'T900').replace('T01;', 'T09;')):
        report = verify_program(nc, completed.manifest, assume_start_at_reference=True, machine_override=verified_machine)
        assert report.release != Status.PASS
        assert report.by_id('model_scope').status == Status.UNSUPPORTED


def test_pdf_pages_render_locally():
    import base64
    import pypdfium2 as pdfium
    from swissnc.llm.local import pdf_images
    doc = pdfium.PdfDocument.new()
    page = doc.new_page(200, 100)
    buf = io.BytesIO()
    doc.save(buf)
    page.close()
    doc.close()
    images = pdf_images(base64.b64encode(buf.getvalue()).decode())
    assert len(images) == 1
    assert base64.b64decode(images[0]).startswith(b'\x89PNG')


def test_nan_dimensions_rejected():
    with pytest.raises(ValueError):
        Dim(value=float('nan'))


def test_face_without_axial_position_is_incomplete():
    from swissnc.checks.core import check_requirements_quality
    manifest = RequirementsManifest(features=[{'id': 'face', 'kind': 'face', 'description': 'Front face'}])
    result = check_requirements_quality(manifest)
    assert result.status == Status.FAIL
    assert any('axial position is missing' in f.message for f in result.findings)


def test_cloud_models_are_rejected():
    from swissnc.settings import Settings
    with pytest.raises(ValueError, match='local model'):
        Settings(provider='ollama', model='qwen3-vl:235b-cloud')


def test_approval_survives_job_store_restart(tmp_path, completed):
    store = JobStore(tmp_path)
    job = store.create('', 'star_sv32jii_fanuc18itb', 'generate')
    store._finish(job, completed)
    job.result['approval'] = approve(job.result, 'Test', completed.verification.nc_sha256, ACK)
    store._persist(job)
    restored = JobStore(tmp_path).get(job.id)
    assert approval_valid(restored.result)


def test_uploaded_stock_size_used_by_postprocessor(tmp_path):
    manifest = RequirementsManifest.model_validate_json((ROOT / 'examples/simple_step_manifest.json').read_text())
    manifest.stock_diameter.value = .5
    path = tmp_path / 'manifest.json'
    path.write_text(manifest.model_dump_json())
    result = run_job(JobInputs(tmp_path, [path], options={'provider': 'manual'}), lambda _: None, lambda _: {})
    assert result.error is None
    assert 'STOCK DIA 0.5000' in result.nc_text
    assert result.verification.simulation['bounds'][2] == .25
