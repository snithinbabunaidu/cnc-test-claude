"""Human review is bound to exact result bytes; exports never imply machine release."""
import hashlib
import json
from datetime import datetime, timezone

from ..schemas import RequirementsManifest, VerificationReport, Status
from ..verify import decide_release, sha256_text


def fingerprint(result):
    body = {k: v for k, v in result.items() if k != 'approval'}
    return sha256_text(json.dumps(body, sort_keys=True, separators=(',', ':'), ensure_ascii=True))


def approval_valid(result):
    approval = result.get('approval') or {}
    return bool(approval.get('fingerprint') == fingerprint(result))


def approve(result, reviewer, nc_hash, acknowledgements):
    report = VerificationReport.model_validate(result.get('verification') or {})
    if result.get('release') != 'PASS' or decide_release(report.checks)[0] != Status.PASS:
        raise ValueError('Blocking checks must pass before review approval: fix the failures or answer the open '
                         'questions. You can still export a diagnostic bundle.')
    actual = sha256_text(result.get('nc_text') or '')
    if actual != nc_hash or actual != report.nc_sha256:
        raise ValueError('Program changed since verification. Run verification again.')
    manifest = RequirementsManifest.model_validate(result.get('manifest') or {})
    if sha256_text(manifest.model_dump_json()) != report.manifest_sha256:
        raise ValueError('Requirements changed since verification.')
    machine = result.get('machine_snapshot')
    if not machine or sha256_text(json.dumps(machine, sort_keys=True)) != report.machine_sha256:
        raise ValueError('Machine/setup evidence is missing or changed. Run this job again.')
    if result.get('ai_required'):
        check = report.by_id('ai_review')
        if check is None or check.status != Status.PASS:
            raise ValueError('Required AI review has not passed.')
    if not report.simulation or not report.simulation.get('moves'):
        raise ValueError('Simulation playback is missing. Run this job again.')
    if set(acknowledgements) != {'drawing', 'simulation', 'setup', 'evaluation_only'}:
        raise ValueError('Confirm all four review items first.')
    if not reviewer.strip():
        raise ValueError('Enter the reviewer name.')
    return {'reviewer': reviewer.strip(), 'at': datetime.now(timezone.utc).isoformat(),
            'fingerprint': fingerprint(result), 'nc_sha256': actual,
            'scope': 'Human reviewed HEAD1 engineering evaluation. Not authorization for unattended production.',
            'acknowledgements': acknowledgements}
