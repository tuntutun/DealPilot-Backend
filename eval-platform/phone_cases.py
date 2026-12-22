"""Turn exported phone tasks (archive/cases/phone, see phone_sync.py) into evaluation cases.

Each task becomes one case: the user's request, offer and cart/checkout screenshots as
evidence, and the original conclusion inputs/replies paired by workflow.import_logs as
「真实日志 · 未标注」 samples. Failed, cancelled and abandoned tasks are kept too, with the
status in the title, so they can be reviewed as bad cases. A draft case is refreshed when
the phone task changes; a case that has been approved is never rewritten.
"""
from __future__ import annotations
import json, os, threading
from pathlib import Path
import store as db
import cases, log_context

PLATFORMS = {'TAOBAO_FAMILY': '淘宝', 'TAOBAO': '淘宝', 'TMALL': '天猫', 'JD': '京东', 'PDD': '拼多多', 'PINDUODUO': '拼多多'}
PREFIX = {'COMPLETED': '', 'ERROR': '【失败】', 'FAILED': '【失败】', 'CANCELLED': '【已取消】', 'ABANDONED': '【未结束】'}
STOP = threading.Event()


def enabled() -> bool:
    return os.environ.get('EVAL_PHONE_SYNC', '').strip() == '1'


def root() -> Path:
    return db.ARCHIVE / 'cases' / 'phone'


def _platforms(task: dict) -> list[str]:
    ctx = task.get('context') or {}
    reports = (task.get('result') or {}).get('platform_reports') or ctx.get('platform_reports') or {}
    names = [r.get('platform') for r in reports.values() if isinstance(r, dict)] if isinstance(reports, dict) else []
    names += [ctx.get('source_platform'), ctx.get('target_platform'), task.get('platform')]
    out = []
    for n in names:
        if isinstance(n, str) and n and n.upper() not in ('AUTO', 'UNKNOWN'):
            label = PLATFORMS.get(n.upper(), n)
            if label not in out:
                out.append(label)
    return out


def _request(task: dict) -> str:
    inp = task.get('input') or {}
    parts = [str(inp.get(k) or '').strip() for k in ('text', 'url', 'requirements')]
    return '\n'.join(p for p in parts if p)


def phone_viewer(value) -> dict | None:
    """Keep only the exported viewer binding: a flag and a short name."""
    if not isinstance(value, dict):
        return None
    name = value.get('name')
    found = {'surface': value.get('surface') is True, 'name': name[:80] if isinstance(name, str) and name.strip() else None}
    return found if found['surface'] or found['name'] else None


def _evidence(folder: Path, meta: dict, date: str) -> tuple[list, list]:
    items, errors = [], []
    for i, e in enumerate(meta.get('evidence') or [], 1):
        name = Path(str(e.get('file', ''))).name
        path = (folder / 'evidence' / name).resolve()
        if e.get('stage') not in cases.STAGES or not path.is_relative_to(db.ARCHIVE) or not path.is_file():
            errors.append({'task': meta.get('task_id'), 'file': name, 'error': '截图缺失或阶段无效'})
            continue
        data = path.read_bytes()
        try:
            mime = cases.image_info(data)
        except ValueError as exc:
            errors.append({'task': meta.get('task_id'), 'file': name, 'error': str(exc)})
            continue
        items.append({'id': f"PHONE-{str(meta['task_id'])[:8]}-{i:03d}", 'path': str(path.relative_to(db.ARCHIVE)),
                      'sha256': db.sha(data), 'mime': mime, 'original_name': name, 'stage': e['stage'], 'included': True,
                      'source_id': meta.get('source', 'phone'), 'date': date, 'date_basis': 'task_created' if date != 'unknown' else 'unknown',
                      'imported_at': db.now(), 'text': e.get('subtask') or '',
                      **({'viewer': phone_viewer(e['viewer'])} if phone_viewer(e.get('viewer')) else {})})
    return items, errors


def import_phone() -> dict:
    summary = {'created': [], 'updated': [], 'unchanged': 0, 'kept_approved': 0, 'errors': []}
    if not root().is_dir():
        return {**summary, 'samples': 0}
    touched = []
    for meta_path in sorted(root().glob('*/*/phone_case.json')):
        folder = meta_path.parent
        try:
            meta = json.loads(meta_path.read_text(encoding='utf-8'))
            task = json.loads((folder / 'task.json').read_text(encoding='utf-8'))
            tid = str(meta['task_id'])
            if task.get('id') != tid:
                raise ValueError('task.json 与 phone_case.json 的任务编号不一致')
        except (OSError, ValueError, KeyError) as exc:
            summary['errors'].append({'file': str(meta_path.relative_to(db.ARCHIVE)), 'error': str(exc)})
            continue
        stamp = {k: meta.get(k) for k in ('revision', 'updated_at', 'status')}
        existing = db.one('SELECT * FROM cases WHERE task_id=?', (tid,))
        if existing and (json.loads(existing['historical'] or '{}').get('phone_task') or {}).get('stamp') == stamp:
            summary['unchanged'] += 1
            continue
        if existing and existing['status'] == 'approved':
            summary['kept_approved'] += 1
            continue
        date = str(meta.get('created_at') or '')[:10] or 'unknown'
        evidence, errors = _evidence(folder, meta, date)
        summary['errors'] += errors
        platforms = _platforms(task)
        request = _request(task)
        title = (PREFIX.get(meta.get('status'), '') + (request.split('\n')[0][:40] or '真机任务 ' + tid[:8]))[:90]
        exp = task.get('experiment') or {}
        historical = {'platform_reports': (task.get('result') or {}).get('platform_reports') or (task.get('context') or {}).get('platform_reports') or {},
                      'phone_task': {'stamp': stamp, 'source': meta.get('source'), 'status': meta.get('status'), 'phase': task.get('phase'),
                                     'error': task.get('error'), 'model': exp.get('model'),
                                     'algorithm_commit': (exp.get('algorithm') or {}).get('git_commit'),
                                     'path': str(folder.relative_to(db.ARCHIVE))}}
        platform = ' / '.join(platforms) or '待确认'
        source = '真机 · ' + str(meta.get('source'))
        if existing:
            db.execute('UPDATE cases SET title=?,platform=?,source=?,captured_at=?,date_basis=?,user_request=?,evidence=?,historical=?,revision=revision+1,updated_at=? WHERE id=?',
                       (title, platform, source, date, 'task_created', request, db.dumps(evidence), db.dumps(historical), db.now(), existing['id']))
            db.audit('case.phone_refresh', existing['id'], {'task_id': tid, 'images': len(evidence), 'status': meta.get('status')})
            summary['updated'].append(existing['id']); touched.append(existing['id'])
        else:
            cid, _ = cases.insert_case(tid, title, platform, source, date, 'task_created', evidence, historical=historical, request=request)
            summary['created'].append(cid); touched.append(cid)
    if touched:
        ctx = log_context.backfill(touched)
        summary['errors'] += [{'context': e} for e in ctx.get('errors', [])]
    summary['samples'] = 0
    if touched:
        import workflow
        logs = workflow.import_logs()
        summary['samples'] = logs['samples']
        summary['errors'] += logs['errors']
        db.audit('phone.import', 'phone', {'created': len(summary['created']), 'updated': len(summary['updated'])})
    return summary


def start(interval: int = 300) -> threading.Thread:
    """Background import every `interval` seconds while the app runs (EVAL_PHONE_SYNC=1)."""
    def loop():
        while not STOP.is_set():
            try:
                import_phone()
            except Exception as exc:  # keep the app running; the next round retries
                print('phone import failed:', type(exc).__name__, exc, flush=True)
            STOP.wait(interval)
    t = threading.Thread(target=loop, name='phone-import', daemon=True)
    t.start()
    return t
