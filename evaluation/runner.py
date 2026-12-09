"""Offline scorecards and explicit, bounded model-judge calls. No App imports."""
from __future__ import annotations

import argparse
import base64
import json
import os
from pathlib import Path
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from .core import deterministic_score, validate_candidate
from .dataset import canonical, digest, freeze, image_bytes, load_case, read_json, verify_manifest, evaluator_identity, write_once, strict_json
from .judge import PROMPT_SHA256, make_request, validate_judgment


def write_new(path, value):
    write_once(path, value)


def attachments(case, root):
    if root is None:
        return None
    return {key: 'data:' + mime + ';base64,' + base64.b64encode(data).decode('ascii')
            for key, (mime, data) in image_bytes(case, root).items()}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError('Judge endpoint redirect rejected; no credential was forwarded')


def call_judge(request, endpoint, model, key_env, timeout=90):
    address = urllib.parse.urlsplit(endpoint)
    if (address.scheme != 'https' or not address.hostname or address.username or address.password
            or address.query or address.fragment):
        raise ValueError('Judge endpoint must be an explicit HTTPS URL without credentials/query/fragment')
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', key_env):
        raise ValueError('Invalid environment variable name')
    key = os.environ.get(key_env)
    if not key:
        raise ValueError('Judge API key environment variable is not set')
    if any(ord(c) < 33 or ord(c) > 126 for c in key):
        raise ValueError('Judge API key contains invalid characters')
    if not model or len(model) > 160:
        raise ValueError('A pinned judge model or endpoint id is required')
    payload = {'model': model, 'messages': request['messages'], 'temperature': 0,
               'response_format': {'type': 'json_schema', 'json_schema': {
                   'name': 'dealpilot_evaluation', 'strict': True, 'schema': request['schema']}}}
    req = urllib.request.Request(endpoint, data=canonical(payload), method='POST', headers={
        'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'})
    started = time.monotonic()
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=timeout) as response:
            raw = response.read(2 * 1024 * 1024 + 1)
    except urllib.error.HTTPError as error:
        # Provider bodies can contain submitted evidence. Never print them or the key.
        raise ValueError('Judge HTTP error: ' + str(error.code)) from None
    except (urllib.error.URLError, ValueError, OSError):
        raise ValueError('Judge connection failed; no automatic retry was sent') from None
    if len(raw) > 2 * 1024 * 1024:
        raise ValueError('Judge response exceeds 2 MiB')
    result = strict_json(raw)
    choice = result['choices'][0]
    if choice.get('finish_reason') != 'stop' or choice['message'].get('refusal'):
        raise ValueError('Judge response is incomplete or refused')
    content = choice['message']['content']
    if not isinstance(content, str):
        raise ValueError('Judge response content is not JSON text')
    judgment = strict_json(content)
    return judgment, {'mode': 'live', 'requested_model': model, 'returned_model': result.get('model'),
                      'response_id': result.get('id'), 'duration_ms': round((time.monotonic()-started)*1000),
                      'usage': result.get('usage'), 'endpoint_host': address.hostname}


def bind_judgment(manifest, case, candidate, request, response, provenance):
    return {'schema_version': 1, 'case_id': case['id'],
            'manifest_sha256': manifest['manifest_sha256'], 'candidate_sha256': digest(candidate),
            'request_sha256': request['request_sha256'], 'prompt_sha256': request['prompt_sha256'],
            'judge': provenance, 'response': response}


def scorecard(manifest, case, candidate, envelope=None, images=None, *, trusted_live_execution=False):
    hard = deterministic_score(case, candidate)
    request = make_request(case, candidate, images=images)
    binding_errors = []
    if envelope is not None:
        expected = {'schema_version': 1, 'case_id': case['id'], 'manifest_sha256': manifest['manifest_sha256'],
                    'candidate_sha256': digest(candidate), 'request_sha256': request['request_sha256'],
                    'prompt_sha256': request['prompt_sha256']}
        binding_errors = [name for name, value in expected.items() if envelope.get(name) != value]
    judged = None
    if envelope is not None and not binding_errors:
        judged = validate_judgment(case, candidate, envelope.get('response'), images=images)
    hard_complete = not hard['errors'] and all(
        s['status'] == 'done' or s.get('reason') == 'no_checks' for s in hard['stages'].values())
    if hard['status'] == 'fail':
        assessment = 'fail'
    elif binding_errors or judged is None:
        assessment = 'not_evaluated' if envelope is None else 'needs_review'
    elif not judged.get('valid'):
        assessment = 'needs_review'
    elif judged.get('overall_pass') and hard_complete:
        assessment = 'pass'
    else:
        stages = judged.get('stages', {}).values()
        has_fail = any(c.get('verdict') == 'fail' for s in stages for c in s.get('criteria', []))
        assessment = 'fail' if has_fail else 'needs_review'
    eligibility_reasons = []
    if manifest['purpose'] != 'release' or not hard['release_eligible']:
        eligibility_reasons.append('not_independent_approved_holdout')
    if candidate.get('run', {}).get('mode') == 'fixture':
        eligibility_reasons.append('fixture_candidate')
    if not trusted_live_execution or not envelope or envelope.get('judge', {}).get('mode') != 'live':
        eligibility_reasons.append('judge_live_execution_not_verified')
    if not judged or not judged.get('screenshot_recognition_scored'):
        eligibility_reasons.append('original_screenshots_not_fully_attached')
    if manifest.get('evaluator') != evaluator_identity():
        eligibility_reasons.append('evaluator_changed_since_freeze')
    if manifest['judge_prompt_sha256'] != PROMPT_SHA256:
        eligibility_reasons.append('rubric_changed_since_freeze')
    return {'schema_version': 1, 'dataset_version': manifest['dataset_version'],
            'manifest_sha256': manifest['manifest_sha256'], 'case_id': case['id'],
            'candidate_sha256': digest(candidate), 'candidate_run': candidate.get('run'),
            'assessment': assessment, 'release_verdict': (assessment if not eligibility_reasons else 'ineligible'),
            'release_ineligible_reasons': eligibility_reasons, 'deterministic': hard, 'model_judge': judged,
            'judge_binding_errors': binding_errors, 'judge_provenance': (envelope or {}).get('judge'),
            'note': 'Output evaluation only; not a phone workflow or latency success rate.'}


def gate_exit_code(report):
    """Only a verified release pass exits successfully; always keep the report."""
    if report.get('assessment') == 'fail':
        return 2
    if report.get('assessment') == 'pass' and report.get('release_verdict') == 'pass':
        return 0
    return 3


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('freeze')
    p.add_argument('--cases', required=True, type=Path)
    p.add_argument('--output', required=True, type=Path)
    p.add_argument('--version', required=True)
    p.add_argument('--purpose', choices=['calibration', 'release'], default='calibration')
    p.add_argument('--evidence-root', type=Path)
    p.add_argument('--development-manifest', action='append', default=[])
    p = sub.add_parser('verify')
    p.add_argument('--manifest', required=True, type=Path)
    for name in ['export-input', 'prepare-judge', 'judge', 'score']:
        p = sub.add_parser(name)
        p.add_argument('--manifest', required=True, type=Path)
        p.add_argument('--case', required=True)
        p.add_argument('--output', required=True, type=Path)
        if name != 'export-input':
            p.add_argument('--candidate', required=True, type=Path)
            p.add_argument('--evidence-root', type=Path)
        if name == 'judge':
            p.add_argument('--endpoint', required=True)
            p.add_argument('--model', required=True)
            p.add_argument('--key-env', default='ARK_API_KEY')
            p.add_argument('--timeout', type=int, default=90)
        if name == 'score':
            p.add_argument('--judgment', type=Path)
    args = parser.parse_args(argv)
    if args.command == 'freeze':
        value = freeze([read_json(p) for p in sorted(args.cases.glob('*.json'))], args.output,
                       args.version, PROMPT_SHA256, purpose=args.purpose,
                       evidence_root=args.evidence_root, development_manifests=args.development_manifest)
        print(json.dumps({'frozen': True, 'purpose': value['purpose'], 'cases': len(value['cases']),
                          'manifest_sha256': value['manifest_sha256']}))
        return 0
    manifest = verify_manifest(args.manifest)
    if args.command == 'verify':
        print(json.dumps({'verified': True, 'cases': len(manifest['cases']), 'purpose': manifest['purpose']}))
        return 0
    if args.output.exists():
        raise ValueError('Output already exists; refusing overwrite or duplicate paid request')
    case = load_case(manifest, args.case)
    if case is None:
        raise ValueError('Case does not exist in the frozen manifest')
    if args.command == 'export-input':
        # Gold/reference/review/split/model identity are never sent to a candidate.
        write_new(args.output, {'case_id': case['id'], 'input': case['input']})
        return 0
    candidate = read_json(args.candidate)
    checked = validate_candidate(case, candidate)
    if not checked['valid']:
        raise ValueError('Invalid candidate: ' + json.dumps(checked['errors'], ensure_ascii=False))
    images = attachments(case, args.evidence_root)
    request = make_request(case, candidate, images=images)
    if manifest.get('evaluator') != evaluator_identity():
        raise ValueError('Evaluator code/schema differs from frozen version; create a new version')
    if manifest['judge_prompt_sha256'] != PROMPT_SHA256:
        raise ValueError('Rubric differs from the frozen dataset; create a new dataset version')
    if args.command == 'prepare-judge':
        write_new(args.output, request)
    elif args.command == 'judge':
        response, provenance = call_judge(request, args.endpoint, args.model, args.key_env, args.timeout)
        envelope = bind_judgment(manifest, case, candidate, request, response, provenance)
        envelope['scorecard'] = scorecard(manifest, case, candidate, envelope, images, trusted_live_execution=True)
        write_new(args.output, envelope)
        print(json.dumps({'case_id': case['id'], 'assessment': envelope['scorecard']['assessment'],
                          'release_verdict': envelope['scorecard']['release_verdict']}))
        return gate_exit_code(envelope['scorecard'])
    elif args.command == 'score':
        envelope = read_json(args.judgment) if args.judgment else None
        result = scorecard(manifest, case, candidate, envelope, images)
        write_new(args.output, result)
        print(json.dumps({'case_id': case['id'], 'assessment': result['assessment'],
                          'release_verdict': result['release_verdict']}))
        return gate_exit_code(result)
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (ValueError, KeyError, TypeError, OSError, json.JSONDecodeError) as error:
        raise SystemExit('Evaluation stopped: ' + str(error)) from None
