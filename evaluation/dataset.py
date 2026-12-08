"""Versioned evaluation inputs. Freezing never turns developer data into gold."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from .core import release_eligible, validate_case


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()



def evaluator_identity():
    root = Path(__file__).resolve().parent
    files = {name: hashlib.sha256((root / name).read_bytes()).hexdigest()
             for name in ('core.py', 'judge.py', 'dataset.py', 'runner.py')}
    from .judge import SCHEMA
    return {'files': files, 'sha256': digest(files), 'judge_schema_sha256': digest(SCHEMA)}


def write_once(path, value):
    """Publish only a fully written file, atomically and without replacing an old version."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = canonical(value) + b'\n'
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.eval-', delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)

def strict_json(data):
    def unique(pairs):
        out = {}
        for key, value in pairs:
            if key in out:
                raise ValueError('Duplicate JSON key')
            out[key] = value
        return out
    def nonfinite(value):
        raise ValueError('Nonfinite JSON number: ' + value)
    return json.loads(data, object_pairs_hook=unique, parse_constant=nonfinite)


def read_json(path):
    return strict_json(Path(path).read_text(encoding='utf-8'))


def resolve_local(root, relative):
    root = Path(root).resolve()
    path = Path(relative)
    if path.is_absolute() or '..' in path.parts:
        raise ValueError('Only relative evidence paths inside the evidence root are allowed')
    resolved = (root / path).resolve()
    if not resolved.is_relative_to(root) or not resolved.is_file():
        raise ValueError('Evidence file is missing or outside the evidence root')
    return resolved


def image_bytes(case, evidence_root):
    result = {}
    for item in case['input']['evidence']:
        entry = item.get('image')
        if not entry:
            continue
        path = resolve_local(evidence_root, entry['path'])
        data = path.read_bytes()
        if len(data) > 12 * 1024 * 1024:
            raise ValueError('Evidence image exceeds 12 MiB')
        if hashlib.sha256(data).hexdigest() != entry['sha256']:
            raise ValueError('Evidence image hash mismatch: ' + item['id'])
        if data.startswith(b'\x89PNG\r\n\x1a\n'):
            mime = 'image/png'
        elif data.startswith(b'\xff\xd8\xff'):
            mime = 'image/jpeg'
        else:
            raise ValueError('Evidence must be an original PNG or JPEG')
        from PIL import Image
        import io
        with Image.open(io.BytesIO(data)) as picture:
            if picture.width <= 0 or picture.height <= 0 or picture.width * picture.height > 40000000:
                raise ValueError('Evidence image dimensions are invalid')
            picture.verify()
        result[item['id']] = (mime, data)
    return result


def evidence_fingerprints(item):
    values = []
    text = ' '.join(item.get('text', '').split())
    if text:
        values.append('text:' + digest(text))
    if item.get('image'):
        values.append('image:' + item['image']['sha256'])
    return values


def check_cases(cases, known_development=None):
    ids, group_splits, fingerprints = set(), {}, {}
    known_groups = set((known_development or {}).get('development_groups', []))
    known_evidence = set((known_development or {}).get('development_evidence', []))
    for case in cases:
        valid = validate_case(case)
        if not valid['valid']:
            raise ValueError('Invalid case ' + str(case.get('id')) + ': ' + json.dumps(valid['errors'], ensure_ascii=False))
        if case['id'] in ids:
            raise ValueError('Duplicate case id: ' + case['id'])
        ids.add(case['id'])
        split, group = case['split'], case['group_id']
        if group in group_splits and group_splits[group] != split:
            raise ValueError('Related cases cross development and holdout: ' + group)
        group_splits[group] = split
        if split == 'holdout' and group in known_groups:
            raise ValueError('Holdout group was exposed in development: ' + group)
        for item in case['input']['evidence']:
            for fingerprint in evidence_fingerprints(item):
                if fingerprint in fingerprints and fingerprints[fingerprint] != split:
                    raise ValueError('Evidence crosses development and holdout')
                fingerprints[fingerprint] = split
                if split == 'holdout' and fingerprint in known_evidence:
                    raise ValueError('Holdout evidence was exposed in development')
    return {
        'development_groups': sorted(group for group, split in group_splits.items() if split == 'development'),
        'development_evidence': sorted(key for key, split in fingerprints.items() if split == 'development'),
    }


def freeze(cases, destination, version, prompt_sha256, *, purpose='calibration', evidence_root=None, development_manifests=()):
    """Write a self-contained case snapshot exactly once. Gold requires review."""
    if purpose not in {'calibration', 'release'}:
        raise ValueError('Unknown freeze purpose')
    if not version or not isinstance(version, str):
        raise ValueError('Dataset version is required')
    known = {'development_groups': [], 'development_evidence': []}
    baseline_hashes = []
    for manifest in development_manifests:
        verified = verify_manifest(manifest)
        if not verified['development_groups'] or not verified['development_evidence']:
            raise ValueError('Known development manifest must contain exposed development cases')
        baseline_hashes.append(verified['manifest_sha256'])
        for field in known:
            known[field].extend(verified[field])
    inventory = check_cases(cases, known)
    if not cases:
        raise ValueError('An empty dataset cannot be frozen')
    if purpose == 'release':
        if not development_manifests:
            raise ValueError('Release freeze requires the known development manifests for leakage checks')
        if not all(release_eligible(case) for case in cases):
            raise ValueError('Release requires independent human-reviewed fresh holdout cases')
        if not all(any(e.get('image') for e in c['input']['evidence']) for c in cases):
            raise ValueError('Screenshot reading release cases require original image evidence')
    images = []
    for case in cases:
        if any(e.get('image') for e in case['input']['evidence']):
            if evidence_root is None:
                raise ValueError('Image evidence root is required before freeze')
            image_bytes(case, evidence_root)
            images.extend({'case_id': case['id'], 'evidence_id': e['id'], **e['image']}
                          for e in case['input']['evidence'] if e.get('image'))
    payload = {'schema_version': 1, 'dataset_version': version, 'purpose': purpose,
               'created_at': datetime.now(timezone.utc).isoformat(), 'judge_prompt_sha256': prompt_sha256,
               'development_manifests': baseline_hashes, 'evaluator': evaluator_identity(), **inventory, 'images': images,
               'cases': [{'sha256': digest(c), 'case': c} for c in sorted(cases, key=lambda v: v['id'])]}
    payload['manifest_sha256'] = digest(payload)
    write_once(destination, payload)
    return payload


def verify_manifest(value):
    value = read_json(value) if isinstance(value, (str, Path)) else value
    if not isinstance(value, dict):
        raise ValueError('Invalid manifest')
    unsigned = {k: v for k, v in value.items() if k != 'manifest_sha256'}
    if value.get('manifest_sha256') != digest(unsigned):
        raise ValueError('Frozen manifest changed')
    if value.get('schema_version') != 1 or value.get('purpose') not in {'calibration', 'release'}:
        raise ValueError('Unsupported manifest')
    cases = []
    for entry in value.get('cases', []):
        if entry.get('sha256') != digest(entry['case']):
            raise ValueError('Frozen case changed')
        cases.append(entry['case'])
    if not cases:
        raise ValueError('Empty manifest')
    inventory = check_cases(cases)
    evaluator = value.get('evaluator') or {}
    if evaluator.get('sha256') != digest(evaluator.get('files')) or not evaluator.get('judge_schema_sha256'):
        raise ValueError('Frozen evaluator identity is invalid')
    if any(value.get(k) != v for k, v in inventory.items()):
        raise ValueError('Manifest inventory differs from frozen cases')
    if value['purpose'] == 'release' and (not value.get('development_manifests')
            or not all(release_eligible(c) for c in cases)
            or not all(any(e.get('image') for e in c['input']['evidence']) for c in cases)):
        raise ValueError('Unreviewed or previously exposed data cannot be release gold')
    return value


def load_case(manifest, case_id):
    value = verify_manifest(manifest)
    return next((v['case'] for v in value['cases'] if v['case']['id'] == case_id), None)
