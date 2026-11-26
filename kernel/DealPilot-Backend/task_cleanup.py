"""User-requested removal of local task data, never following artifact links."""
import base64
import hashlib
import json
import re
import shutil
import uuid
from pathlib import Path

IMAGE_SUFFIXES = {'.png', '.jpg', '.jpeg', '.webp', '.gif'}
DERIVED_PREFIXES = ('transport-', 'crop-', 'search-term-')


def related_images(directory, images, roots, documents, task_id):
    """Follow saved provenance only; a different screenshot keeps its copies."""
    known = {path.name: path for path in images if path.parent == directory}
    edges = {}

    def filename(value):
        if not isinstance(value, str):
            return None
        if value in known:
            return value
        prefix = '/artifacts/%s/' % task_id
        if value.startswith(prefix) and value[len(prefix):] in known:
            return value[len(prefix):]
        path = Path(value)
        return path.name if path.parent == directory and path.name in known else None

    def link(source, derived):
        source, derived = filename(source), filename(derived)
        if source and derived:
            edges.setdefault(source, set()).add(derived)

    def visit(value):
        if isinstance(value, list):
            for item in value:
                visit(item)
        elif isinstance(value, dict):
            link(value.get('source_path'), value.get('derived_path'))
            if value.get('source_frame_ref') and value.get('crop_ref'):
                for prefix in ('screen-', ''):
                    link(prefix + str(value['source_frame_ref']) + '.png', 'crop-' + str(value['crop_ref']) + '.png')
            originals, sent = value.get('original_images'), value.get('sent_images')
            if isinstance(originals, list) and isinstance(sent, list) and len(originals) == len(sent):
                for source, derived in zip(originals, sent):
                    link(source, derived)
            for item in value.values():
                visit(item)

    for document in documents:
        visit(document)
    selected = {path.name for path in roots}
    queue = list(selected)
    while queue:
        for name in edges.get(queue.pop(), set()) - selected:
            selected.add(name)
            queue.append(name)
    return [path for path in images if path.parent == directory and path.name in selected]


def task_directory(store, task_id):
    from store import _identifier
    _identifier(task_id)
    parent = store.data_dir / 'tasks'
    directory = parent / task_id
    if parent.is_symlink() or directory.is_symlink():
        raise ValueError('截图目录不允许使用符号链接')
    if directory.exists() and not directory.is_dir():
        raise ValueError('任务目录不可用')
    return directory


def safe_files(directory):
    if not directory.exists():
        return []
    files = []
    for path in directory.rglob('*'):
        if path.is_symlink():
            raise ValueError('任务目录含有链接，无法安全删除')
        if path.is_file():
            files.append(path)
    return files


def screenshots(store, task_id):
    with store._lock:
        task = store.get_task(task_id)
        if task is None:
            raise KeyError(task_id)
        directory = task_directory(store, task_id)
        files = safe_files(directory)
        images = [path for path in files if path.suffix.lower() in IMAGE_SUFFIXES]
        originals = [path for path in images if not path.name.startswith(DERIVED_PREFIXES)]
        associated = set(related_images(directory, images, originals,
                                        image_documents(store, task_id, task, files), task_id)) - set(originals)
        return {'task_id': task_id, 'screenshots': [
            {'name': path.name, 'url': '/artifacts/%s/%s' % (task_id, path.name),
             'size_bytes': path.stat().st_size}
            for path in sorted(files) if path.parent == directory
            and path.suffix.lower() in IMAGE_SUFFIXES and path not in associated],
            'deleted_count': len((task.get('evidence_deleted') or {}).get('names', []))}


def image_documents(store, task_id, task, files):
    documents = [task] + [event.get('data') for event in store.events(task_id)]
    for path in files:
        if path.suffix.lower() == '.json':
            try:
                documents.append(json.loads(path.read_text(encoding='utf-8')))
            except (ValueError, UnicodeDecodeError):
                pass
    return documents


def delete_screenshots(store, task_id, names=None, all_images=False):
    from store import _now, _json
    with store._lock:
        task = store.get_task(task_id)
        if task is None:
            raise KeyError(task_id)
        directory = task_directory(store, task_id)
        files = safe_files(directory)
        images = [p for p in files if p.suffix.lower() in IMAGE_SUFFIXES]
        if not all_images:
            if (not isinstance(names, list) or not names or len(names) > 1000
                    or any(not isinstance(n, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,255}', n)
                           or Path(n).suffix.lower() not in IMAGE_SUFFIXES for n in names)):
                raise ValueError('请选择本任务的截图文件名')
            existing = {p.name for p in images if p.parent == directory}
            removed_before = set((task.get('evidence_deleted') or {}).get('names', []))
            if set(names) - existing - removed_before:
                raise ValueError('所选截图不属于本任务或已不存在')
        documents = image_documents(store, task_id, task, files)
        selected = images if all_images else related_images(directory, images,
            [p for p in images if p.parent == directory and p.name in names], documents, task_id)
        previous_deletion = task.get('evidence_deleted') or {}
        pending = previous_deletion.get('pending', [])
        retried = [entry for entry in pending if all_images or set(entry['selection']).issubset(set(names or []))]
        retry_names = {name for entry in retried for name in entry['files']}
        selected = sorted(set(selected) | {p for p in images if p.name in retry_names})
        removed, failed, failure = [], [], None
        image_hashes = dict(previous_deletion.get('sha256') or {})
        for path in selected:
            try:
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                path.unlink()
                removed.append(path.name)
                image_hashes[path.name] = digest
            except OSError as error:
                failure = failure or error
                failed.append(path.name)
        previous = previous_deletion.get('names', [])
        image_names = set(previous + removed)
        timestamp = _now()
        epoch = uuid.uuid4().hex
        replacements = {}
        for name in image_names:
            path = directory / name
            replacements[str(path)] = '[截图已删除]'
            replacements['/artifacts/%s/%s' % (task_id, path.relative_to(directory).as_posix())] = '[截图已删除]'
        removed_hashes = set(image_hashes.values())

        def clean_inline(match):
            value = match.group(0)
            if all_images and not failed:
                return '[截图已删除]'
            try:
                content = base64.b64decode(value.split(',', 1)[1], validate=True)
                if hashlib.sha256(content).hexdigest() in removed_hashes:
                    return '[截图已删除]'
            except (ValueError, IndexError):
                pass
            return value

        def clean(value):
            if isinstance(value, str):
                value = re.sub(r'data:image/[A-Za-z0-9.+-]+;base64,[A-Za-z0-9+/=]+', clean_inline, value)
                if value in image_names:
                    return '[截图已删除]'
                for old, new in replacements.items():
                    value = value.replace(old, new)
                return value
            if isinstance(value, list):
                return [clean(item) for item in value]
            if isinstance(value, dict):
                result = {key: clean(item) for key, item in value.items()}
                if any(result.get(key) == '[截图已删除]' for key in
                       ('url', 'path', 'screenshot_url', 'screenshot_path', 'source_path', 'derived_path')):
                    result.update(evidence_deleted=True, evidence_deleted_at=timestamp)
                    for key in ('url', 'path', 'screenshot_url', 'screenshot_path', 'source_path', 'derived_path'):
                        if result.get(key) == '[截图已删除]':
                            result[key] = None
                return result
            return value

        # These jobs are drained by Runtime before this operation. Rewrite both
        # durable task snapshots and model request copies; never leave a live
        # image path in an export or attempt to reopen it on a later resume.
        cleaned = clean(task)
        remaining = [{'selection': entry['selection'], 'files': [name for name in entry['files'] if name not in image_names]}
                     for entry in pending if entry not in retried]
        remaining = [entry for entry in remaining if entry['files']]
        if failed:
            remaining.append({'selection': ['*'] if all_images else sorted(set(names)), 'files': failed})
        cleaned['evidence_deleted'] = {'at': timestamp, 'epoch': epoch, 'names': sorted(image_names),
                                       'sha256': image_hashes, 'pending': remaining}
        guide = (cleaned.get('context') or {}).get('guided')
        if isinstance(guide, dict):
            guide['reading_epoch'] = epoch
        for readings in (cleaned.get('context') or {}).get('guided_readings', {}).values():
            for reading in readings.values():
                if (all_images and not failed) or 'screen-' + str(reading.get('ref')) + '.png' in image_names:
                    reading.update(evidence_deleted=True)
                    if reading.get('state') == 'pending':
                        reading.update(state='unreadable', note='截图已删除，保留已读取的结果')
        # Persist each successful removal before any remaining disk cleanup can
        # fail. The same user selection remains retryable after partial failure.
        updated = store.update_task(task_id, cleaned)
        for path in files:
            if path.suffix.lower() not in {'.json', '.jsonl', '.txt'}:
                continue
            try:
                content = path.read_text(encoding='utf-8')
                try:
                    original = json.loads(content)
                    result = clean(original)
                    text = _json(result) if result != original else content
                except ValueError:
                    text = clean(content)
                if text != content:
                    path.write_text(text, encoding='utf-8')
            except OSError as error:
                failure = failure or error
        with store._db:
            rows = store._db.execute('SELECT id,message,data_json FROM events WHERE task_id=?', (task_id,)).fetchall()
            for row in rows:
                store._db.execute('UPDATE events SET message=?,data_json=? WHERE id=?',
                                  (clean(row['message']), _json(clean(json.loads(row['data_json'])))
                                   if row['data_json'] else None, row['id']))
        store.event(task_id, 'SCREENSHOTS_DELETED',
                    message='部分截图清理未完成，请重试' if failure else '截图已删除，金额和优惠记录保留',
                    data={'names': removed, 'failed_names': failed})
        if failure:
            raise failure
        return {'task': updated, 'deleted_names': removed}


def delete_task(store, task_id):
    with store._lock:
        if store.get_task(task_id) is None:
            raise KeyError(task_id)
        directory = task_directory(store, task_id)
        safe_files(directory)
        # A tiny identifier-only tombstone rejects late telemetry writes after
        # deletion; it stores none of the task's content or images.
        if directory.exists():
            shutil.rmtree(directory)
        with store._db:
            store._db.execute('INSERT OR IGNORE INTO deleted_tasks(id) VALUES (?)', (task_id,))
            store._db.execute('DELETE FROM events WHERE task_id=?', (task_id,))
            store._db.execute('DELETE FROM tasks WHERE id=?', (task_id,))
        store._db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        return {'deleted_task_id': task_id}
