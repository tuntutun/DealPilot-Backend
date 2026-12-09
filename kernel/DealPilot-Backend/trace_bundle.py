"""Private, portable task evidence. Never calls a model or controls a device."""
from contextlib import contextmanager, nullcontext
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import re
import tempfile
import zipfile

from task_cleanup import task_directory, safe_files, IMAGE_SUFFIXES

FORMAT = 'dealpilot-trace-v1'
PREFIX = 'trace://task/'
MAX_BYTES = 128 * 1024 * 1024
MAX_FILES = 10000


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2).encode('utf-8')


def rewrite(value, old, new):
    if isinstance(value, str):
        return value.replace(old, new)
    if isinstance(value, list):
        return [rewrite(item, old, new) for item in value]
    if isinstance(value, dict):
        return {key: rewrite(item, old, new) for key, item in value.items()}
    return value


def set_retained(store, task_id, retained):
    """Maintenance must not reset retention age or resurrect a recent-task overlay."""
    from store import _json, _now
    if type(retained) is not bool:
        raise ValueError('retained must be a boolean')
    with store._lock:
        task = store.get_task(task_id)
        if task is None:
            raise KeyError(task_id)
        task['evidence_retention'] = {'retained': retained, 'changed_at': _now()}
        task['revision'] += 1
        with store._db:
            store._db.execute('UPDATE tasks SET data_json=? WHERE id=?', (_json(task), task_id))
        return task


def require_idle(task, runtime):
    if task['status'] not in {'COMPLETED', 'CANCELLED', 'ERROR', 'PAUSED'}:
        raise ValueError('请先暂停或结束任务，再导出证据')
    context = task.get('context') or {}
    if (any(r.get('state') == 'pending' for readings in context.get('guided_readings', {}).values()
            for r in readings.values()) or any((j.get('result') or {}).get('state') == 'pending'
            for j in context.get('offer_interpretations', {}).values())):
        raise ValueError('后台读取尚未结束，请稍后导出')
    if runtime is not None:
        tid = task['id']
        if (tid in {getattr(runtime, '_active_task_id', None), getattr(runtime, '_running_task_id', None)}
                or tid in getattr(runtime, '_queue', ()) or tid in getattr(runtime, '_archiving', ())
                or any(not ids or tid in ids for ids in getattr(runtime, '_background_tasks', {}).values())
                or any(k[0] == tid for k in getattr(runtime, '_reading_jobs', ()))
                or any(k[0] == tid for k in getattr(runtime, '_interpretation_jobs', ()))):
            raise ValueError('任务仍有后台工作，请稍后导出')


def export_trace(store, task_id, runtime=None, deployment=None):
    from experiments import all_events
    from replay_role import prepare_replay, frozen_replay
    from store import _now
    # Same lock order as retention, resume and deletion. No partial snapshot.
    with (runtime._condition if runtime is not None else nullcontext()), store._lock:
        task = store.get_task(task_id)
        if task is None:
            raise KeyError(task_id)
        require_idle(task, runtime)
        directory = task_directory(store, task_id).resolve()
        documents = {'task.json': encode(rewrite(task, str(directory) + '/', PREFIX)),
                     'events.json': encode(rewrite(all_events(store, task_id), str(directory) + '/', PREFIX))}
        total = sum(map(len, documents.values()))
        requests = []
        for path in sorted(safe_files(directory)):
            if path.suffix.lower() not in IMAGE_SUFFIXES | {'.json', '.jsonl', '.txt'}:
                continue
            if total + path.stat().st_size > MAX_BYTES or len(documents) >= MAX_FILES - 1:
                raise ValueError('Trace 包过大，请减少任务证据后重试')
            data = path.read_bytes()
            if path.suffix.lower() in {'.json', '.jsonl', '.txt'}:
                # Text replacement preserves malformed model responses and prompt bytes
                # except for source-root relocation (JSON escapes handled separately).
                text = data.decode('utf-8')
                text = text.replace(json.dumps(str(directory))[1:-1] + '/', PREFIX)
                text = text.replace(str(directory) + '/', PREFIX)
                data = text.encode('utf-8')
            total += len(data)
            documents['artifacts/' + path.relative_to(directory).as_posix()] = data
            match = re.fullmatch(r'input-([a-f0-9]{32})\.json', path.name)
            if match:
                rid = match[1]
                item = {'request_id': rid}
                try:
                    frozen_replay(store, task_id, rid)
                    item['frozen_output'] = True
                except (ValueError, OSError):
                    item['frozen_output'] = False
                try:
                    payload, _ = prepare_replay(store, task_id, rid)
                    if not isinstance(payload, dict) or not {'role', 'input'} <= set(payload):
                        raise ValueError('This subtask has no compatible role replay input')
                    item['live_replay_ready'] = True
                except (ValueError, OSError, KeyError, TypeError) as error:
                    item.update(live_replay_ready=False, reason=str(error).replace(str(directory) + '/', PREFIX))
                requests.append(item)
        if total > MAX_BYTES:
            raise ValueError('Trace 包过大')
        manifest = {'format': FORMAT, 'task_id': task_id, 'exported_at': _now(),
                    'privacy': 'private-originals-not-redacted', 'requests': requests,
                    'export_deployment': deployment or {},
                    'files': {name: {'sha256': hashlib.sha256(data).hexdigest(), 'size': len(data)}
                              for name, data in documents.items()}}
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as bundle:
            bundle.writestr('manifest.json', encode(manifest))
            for name, data in documents.items():
                bundle.writestr(name, data)
        return buffer.getvalue()


class TraceSource:
    """Read-only Store subset for the existing replay_role preparation path."""
    def __init__(self, data_dir, manifest, task, events):
        self.data_dir, self.manifest, self.task, self._events = data_dir, manifest, task, events

    def get_task(self, task_id):
        return self.task if task_id == self.task['id'] else None

    def events(self, task_id, after=0):
        if task_id != self.task['id']:
            return []
        return [e for e in self._events if e['id'] > after][:1000]


@contextmanager
def open_trace(path):
    """Verify the entire bundle before writing into a new temporary directory."""
    with zipfile.ZipFile(path) as bundle:
        infos = bundle.infolist()
        names = [info.filename for info in infos]
        if (len(names) != len(set(names)) or len(names) > MAX_FILES
                or sum(i.file_size for i in infos) > MAX_BYTES + 4 * 1024 * 1024):
            raise ValueError('Invalid trace size or duplicate entries')
        for name in names:
            pure = PurePosixPath(name)
            if (pure.is_absolute() or '..' in pure.parts or '\\' in name
                    or str(pure) != name or not name):
                raise ValueError('Unsafe trace path')
        if 'manifest.json' not in names or bundle.getinfo('manifest.json').file_size > 4 * 1024 * 1024:
            raise ValueError('Missing or oversized trace manifest')
        manifest = json.loads(bundle.read('manifest.json'))
        if manifest.get('format') != FORMAT or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', manifest.get('task_id', '')):
            raise ValueError('Unsupported trace format or task ID')
        files = manifest['files']
        if set(names) != set(files) | {'manifest.json'} or not {'task.json', 'events.json'} <= set(files):
            raise ValueError('Trace file inventory mismatch')
        data = {}
        for name, metadata in files.items():
            if name not in {'task.json', 'events.json'} and not name.startswith('artifacts/'):
                raise ValueError('Unexpected trace file')
            content = bundle.read(name)
            if len(content) != metadata['size'] or hashlib.sha256(content).hexdigest() != metadata['sha256']:
                raise ValueError('Trace checksum mismatch: ' + name)
            data[name] = content
    with tempfile.TemporaryDirectory(prefix='dealpilot-trace-') as temporary:
        root = Path(temporary)
        directory = root / 'tasks' / manifest['task_id']
        directory.mkdir(parents=True)
        for name, content in data.items():
            if not name.startswith('artifacts/'):
                continue
            target = directory / name[len('artifacts/'):]
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.suffix.lower() in {'.json', '.jsonl', '.txt'}:
                content = content.decode('utf-8').replace(PREFIX, str(directory) + '/').encode('utf-8')
            target.write_bytes(content)
        task = rewrite(json.loads(data['task.json']), PREFIX, str(directory) + '/')
        events = rewrite(json.loads(data['events.json']), PREFIX, str(directory) + '/')
        if task['id'] != manifest['task_id'] or any(e['task_id'] != task['id'] for e in events):
            raise ValueError('Trace task identity mismatch')
        ids = [e['id'] for e in events]
        if ids != sorted(set(ids)) or any(type(i) is not int or i <= 0 for i in ids):
            raise ValueError('Invalid trace event ordering')
        yield TraceSource(root, manifest, task, events)
