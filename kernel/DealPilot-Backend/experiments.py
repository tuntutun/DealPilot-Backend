"""Immutable experiment inputs and evidence-based task reports (stdlib only)."""
import hashlib
import json
from pathlib import Path
import subprocess
from datetime import datetime, timezone


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(',', ':')).encode('utf-8')).hexdigest()


def source_snapshot(root, pattern='*'):
    root = Path(root)
    return {str(p.relative_to(root)): p.read_text(encoding='utf-8')
            for p in sorted(root.rglob(pattern)) if p.is_file()
            and p.suffix in {'.py', '.txt', '.json'}
            and not any(part.startswith('.') or part == '__pycache__' for part in p.relative_to(root).parts)}


def git_revision(root):
    try:
        value = subprocess.run(['git', '-C', str(root), 'rev-parse', 'HEAD'],
            capture_output=True, text=True, timeout=2)
        return value.stdout.strip() if value.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


class ExperimentPins:
    def __init__(self, store, algorithm_root, model):
        self.store = store
        self.algorithm_root = Path(algorithm_root)
        self.model = model
        self.algorithm = source_snapshot(Path(algorithm_root) / 'dealpilot_algorithm')
        self.algorithm_hash = digest(self.algorithm)
        self.revision = git_revision(algorithm_root)
        host = Path(__file__).resolve().parent
        self.host_sources = {p.name: p.read_text() for p in sorted(host.glob('*.py'))}
        self.host_hash = digest(self.host_sources)
        self.config = json.loads(self.algorithm['config.json'])
        allowed = {'minimal', 'low', 'medium', 'high', 'xhigh'}
        if self.config.get('default_effort') not in allowed or any(
                value not in allowed for value in self.config.get('role_effort', {}).values()) or any(
                value not in allowed for value in self.config.get('subtask_effort', {}).values()):
            raise ValueError('Invalid algorithm reasoning effort configuration')

    def path(self, task_id):
        # IDs originate in Store; never use an unvalidated remote path.
        import re
        if not isinstance(task_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', task_id):
            raise ValueError('Invalid task id')
        return self.store.data_dir / 'tasks' / task_id / 'experiment.json'

    def load(self, task_id):
        path = self.path(task_id)
        return json.loads(path.read_text()) if path.is_file() else None

    def pin(self, task_id):
        saved = self.load(task_id)
        if saved:
            if (saved['algorithm']['sha256'] != self.algorithm_hash
                    or saved['host_sha256'] != self.host_hash or saved['model'] != self.model):
                raise RuntimeError('This task belongs to another deployment/model; start a new task or restore its original deployment')
            if saved['snapshot_sha256'] != digest({k: v for k, v in saved.items() if k != 'snapshot_sha256'}):
                raise RuntimeError('Experiment snapshot checksum mismatch')
            return saved
        if digest(source_snapshot(Path(self.algorithm_root) / 'dealpilot_algorithm')) != self.algorithm_hash:
            raise RuntimeError('Algorithm files changed since startup; restart the test host before creating a run')
        host = Path(__file__).resolve().parent
        if digest({p.name: p.read_text() for p in sorted(host.glob('*.py'))}) != self.host_hash:
            raise RuntimeError('Host files changed since startup; restart before creating a run')
        task = self.store.get_task(task_id)
        if task is None:
            raise ValueError('Task not found')
        snapshot = {'format_version': 1, 'run_id': task_id,
            'created_at': datetime.now(timezone.utc).isoformat(), 'model': self.model,
            'algorithm': {'sha256': self.algorithm_hash, 'git_commit': self.revision},
            'host_sha256': self.host_hash, 'algorithm_sources': self.algorithm,
            'host_sources': self.host_sources, 'config': self.config,
            'experiences': self.store.list_experiences()}
        snapshot['snapshot_sha256'] = digest(snapshot)
        path = self.path(task_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        # Called under AgentEngine's lock: readers see only a complete snapshot.
        temporary = path.with_suffix('.tmp')
        temporary.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2))
        temporary.replace(path)
        self.store.update_task(task_id, {'experiment': self.summary(snapshot)})
        self.store.event(task_id, 'EXPERIMENT_PINNED', data=self.summary(snapshot))
        return snapshot

    def continue_segment(self, task_id, reason):
        """Explicit local maintenance operation; preserve the old immutable input."""
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError('A continuation reason is required')
        task = self.store.get_task(task_id)
        if task is None or task['status'] not in {'PAUSED', 'HUMAN_WAIT', 'ERROR'} or task.get('archived_at'):
            raise RuntimeError('Pause or wait at a handoff before continuing with a new deployment')
        old = self.load(task_id)
        if old is None:
            return self.pin(task_id)
        if old['snapshot_sha256'] != digest({k: v for k, v in old.items() if k != 'snapshot_sha256'}):
            raise RuntimeError('Cannot continue a corrupt experiment snapshot')
        path = self.path(task_id)
        history = path.parent / 'experiment-history'
        history.mkdir(exist_ok=True)
        preserved = history / (old['snapshot_sha256'] + '.json')
        original = path.read_bytes()
        if preserved.exists() and preserved.read_bytes() != original:
            raise RuntimeError('Existing experiment history does not match')
        if not preserved.exists():
            with preserved.open('xb') as out:
                out.write(original)
        path.unlink()
        try:
            new = self.pin(task_id)
        except Exception:
            path.write_bytes(original)
            raise
        self.store.event(task_id, 'EXPERIMENT_CONTINUED', message=reason,
                         data={'previous_snapshot_sha256': old['snapshot_sha256'],
                               'snapshot_sha256': new['snapshot_sha256'], 'previous_snapshot_path': str(preserved),
                               'phase': task.get('phase'), 'progress_preserved': True})
        return new

    @staticmethod
    def summary(snapshot):
        return {key: snapshot[key] for key in ('run_id', 'created_at', 'model', 'algorithm',
            'host_sha256', 'snapshot_sha256')}


def all_events(store, task_id):
    result, after = [], 0
    while True:
        batch = store.events(task_id, after)
        if not batch:
            return result
        result.extend(batch)
        after = batch[-1]['id']


def report(task, events):
    roles, usage, sent, verified, waits, errors = {}, {}, set(), set(), 0, []
    for event in events:
        data = event.get('data') or {}
        kind = event['kind']
        if kind == 'ROLE_END':
            entry = roles.setdefault(event['role'], {'calls': 0, 'failed': 0, 'duration_ms': 0})
            entry['calls'] += 1
            entry['failed'] += event.get('status') == 'FAILED'
            entry['duration_ms'] += event.get('duration_ms') or 0
        if kind == 'ROLE_USAGE':
            for key, value in data.get('usage', {}).items():
                if type(value) in (int, float):
                    usage[key] = usage.get(key, 0) + value
        if kind == 'ACTION_SENT' and data.get('request_id'):
            sent.add(data['request_id'])
        if kind == 'ACTION_RESULT' and data.get('effect_verified') is True and data.get('request_id'):
            verified.add(data['request_id'])
        waits += kind == 'HUMAN_WAIT'
        if kind == 'ERROR':
            errors.append({'event_id': event['id'], 'message': event.get('message')})
    result = task.get('result') or {}
    return {'run_id': task['id'], 'status': task['status'], 'phase': task.get('phase'), 'mode': task.get('mode', 'LIVE_WORKFLOW'),
        'experiment': task.get('experiment'), 'roles': roles, 'usage': usage or None,
        'actions_sent': len(sent), 'actions_verified': len(verified), 'human_waits': waits,
        'errors': errors, 'manual_request': task.get('manual_request'),
        'comparison_supported': all(result.get(k) is True for k in
            ('configuration_match', 'quantity_match', 'price_basis_match')) if 'source' in result or 'target' in result else None,
        'missing_fields': result.get('missing_fields', []), 'result': result or None,
        'measurement_note': 'COMPLETED is a runtime outcome, not an independently graded success. Screenshot/event evidence requires review.'}
