"""Copy finished phone shopping tasks into the evaluation archive (standard library only).

Runs as root from a systemd timer (deploy/dealpilot-eval-phone-export.*). Sources are
read-only: the phone server's per-device data (<devices>/<device>/mobile-data/tasks) and
old on-phone history uploaded to <history>/<label>/tasks. Each finished task becomes

  <out>/<source>/<task_id>/
    task.json          the task record (+ phone_sync metadata), read by log_context/import_logs
    phone_case.json    what the platform importer needs: status, evidence list with stages
    evidence/*.png     screenshots the app read as offer pages or cart/checkout pages
    originals/input-<request>.json, output-<request>.json   conclusion input + original reply

Only screenshots referenced by a page reading request with an offer or cart/checkout
subtask are kept; search and browsing screenshots are left out, as in the platform's own
archive rules. A task is re-exported when its revision or status changes.

Floating cart comparisons are not tasks: the DP server records each one under
<devices>/<device>/mobile-data/compare-runs/<task>/ (run.json, call-NN.json and the
product crops sent to the model). Finished or abandoned runs are copied to
<out>/../compare/<device>/<task>/ with a compare_run.json summary; compare_replay.py
checks them against the current Algorithm contract.
"""
from __future__ import annotations
import argparse, json, os, pwd, re, shutil, sqlite3, sys, tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

# 2: offer screens read by one offer_reader call are exported too
# 3: offer screens carry the viewer DP bound them to (no observed offer rows)
FORMAT = 3
TERMINAL = {'COMPLETED', 'ERROR', 'FAILED', 'CANCELLED'}
STALE_AFTER = timedelta(hours=24)  # an unfinished task untouched this long is treated as abandoned


def stage_for(subtask: str | None) -> str | None:
    s = (subtask or '').upper()
    if any(k in s for k in ('CART', 'CHECKOUT', 'ORDER', 'SETTLE', 'PAY')):
        return 'checkout'
    if 'OFFER' in s:
        return 'offer'
    return None


def parse_time(value) -> datetime | None:
    try:
        t = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def sources(devices: Path | None, history: Path | None):
    """(source label, tasks dir) pairs; live devices first so they win over old history."""
    if devices and devices.is_dir():
        for d in sorted(devices.iterdir()):
            t = d / 'mobile-data' / 'tasks'
            if (t / 'tasks.sqlite3').is_file():
                yield d.name, t
    if history and history.is_dir():
        for d in sorted(history.iterdir()):
            t = d / 'tasks'
            if (t / 'tasks.sqlite3').is_file():
                yield 'history-' + d.name, t


def read_tasks(tasks_dir: Path):
    db = tasks_dir / 'tasks.sqlite3'
    con = sqlite3.connect(db.resolve().as_uri() + '?mode=ro', uri=True)
    try:
        for tid, raw in con.execute('SELECT id, data_json FROM tasks'):
            try:
                data = json.loads(raw)
            except ValueError:
                continue
            if isinstance(data, dict):
                yield str(tid), data
    finally:
        con.close()


def finished(data: dict, now: datetime) -> str | None:
    """Export status label, or None while the task may still continue."""
    status = str(data.get('status') or '').upper()
    if status in TERMINAL:
        return status
    t = parse_time(data.get('updated_at') or (data.get('timing') or {}).get('state_since') or data.get('created_at'))
    if t and now - t > STALE_AFTER:
        return 'ABANDONED'
    return None


def viewer(native) -> dict | None:
    """The offer viewer DP's accessibility layer bound a screen to, without its observed rows."""
    if not isinstance(native, dict):
        return None
    name = native.get('viewer_name')
    found = {'surface': bool(native.get('surface')), 'name': name[:80] if isinstance(name, str) and name.strip() else None}
    return found if found['surface'] or found['name'] else None


def collect(folder: Path, context: dict | None = None):
    """Evidence (screen ref -> stage/subtask/request) and conclusion request ids in a task folder."""
    evidence, pairs = {}, []
    if not folder.is_dir():
        return [], []

    def screen(ref) -> str | None:
        ref = str(ref)
        if '/' in ref or '..' in ref or not (folder / f'screen-{ref}.png').is_file():
            return None
        return ref

    for p in sorted(folder.glob('input-*.json'), key=lambda x: (x.stat().st_mtime, x.name)):
        rid = p.stem[len('input-'):]
        try:
            v = json.loads(p.read_text(encoding='utf-8'))
        except (ValueError, OSError):
            continue
        if not isinstance(v, dict):
            continue
        if 'sources' in v and 'baseline' in v:
            pairs.append(rid)
            continue
        inp = v.get('input') if isinstance(v.get('input'), dict) else {}
        stage = stage_for(inp.get('subtask')) if v.get('role') == 'page_info' else None
        if not stage:
            continue
        for ref in inp.get('input_refs') or []:
            ref = screen(ref)
            if not ref:
                continue
            prev = evidence.get(ref)
            if prev is None or (prev['stage'] == 'offer' and stage == 'checkout'):
                evidence[ref] = {'file': f'screen-{ref}.png', 'stage': stage, 'subtask': inp.get('subtask'), 'request_id': rid}
    # Since 0.6.0 (#100) a finished offer scan is read by one text-only offer_reader call.
    # Its saved input names frames F1..Fn, not screens, and no per-screen page_info request
    # is written. The task context still binds every saved offer screen to its reading.
    viewers = {}
    for readings in ((context or {}).get('guided_readings') or {}).values():
        for key, reading in (readings.items() if isinstance(readings, dict) else ()):
            if not isinstance(reading, dict) or (reading.get('section') or str(key).split(':', 1)[0]) != 'offers':
                continue
            ref = screen(reading.get('ref') or '')
            if not ref:
                continue
            viewers[ref] = viewer(reading.get('native'))
            if ref not in evidence:
                evidence[ref] = {'file': f'screen-{ref}.png', 'stage': 'offer', 'subtask': 'READ_OFFER_SCREENS',
                                 'request_id': None}
    # A replay reads offers from OCR text only, as DP does; whether DP had bound the
    # screen to an offer viewer is a page fact it cannot recover from the picture.
    for ref, item in evidence.items():
        if item['stage'] == 'offer' and viewers.get(ref):
            item['viewer'] = viewers[ref]
    order = {f'screen-{r}.png': (folder / f'screen-{r}.png').stat().st_mtime for r in evidence}
    return sorted(evidence.values(), key=lambda e: (order[e['file']], e['file'])), pairs


def export_task(source: str, tasks_dir: Path, tid: str, data: dict, status: str, out: Path) -> bool:
    if not tid.replace('-', '').isalnum():
        return False
    dest = out / source / tid
    # The format is part of the marker so that a format change re-exports earlier tasks.
    marker = {'format': FORMAT, 'revision': data.get('revision'), 'updated_at': data.get('updated_at'), 'status': status}
    try:
        old = json.loads((dest / 'phone_case.json').read_text(encoding='utf-8'))
        if {k: old.get(k) for k in marker} == marker:
            return False
    except (OSError, ValueError):
        pass
    folder = tasks_dir / 'tasks' / tid
    evidence, pairs = collect(folder, data.get('context') if isinstance(data.get('context'), dict) else None)
    (out / source).mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix='.tmp-' + tid[:8] + '-', dir=out / source))
    try:
        (tmp / 'evidence').mkdir(); (tmp / 'originals').mkdir()
        for e in evidence:
            shutil.copyfile(folder / e['file'], tmp / 'evidence' / e['file'])
        for rid in pairs:
            shutil.copyfile(folder / f'input-{rid}.json', tmp / 'originals' / f'input-{rid}.json')
            if (folder / f'output-{rid}.json').is_file():
                shutil.copyfile(folder / f'output-{rid}.json', tmp / 'originals' / f'output-{rid}.json')
        task = dict(data)
        task['phone_sync'] = {'source': source, 'status': status, 'exported_at': datetime.now(timezone.utc).isoformat()}
        (tmp / 'task.json').write_text(json.dumps(task, ensure_ascii=False, indent=1), encoding='utf-8')
        meta = {'source': source, 'task_id': tid, **marker, 'created_at': data.get('created_at'),
                'evidence': evidence, 'conclusion_requests': pairs}
        (tmp / 'phone_case.json').write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding='utf-8')
        if dest.exists():
            old_dir = dest.with_name('.old-' + tid)
            shutil.rmtree(old_dir, ignore_errors=True)
            dest.rename(old_dir)
            tmp.rename(dest)
            shutil.rmtree(old_dir, ignore_errors=True)
        else:
            tmp.rename(dest)
        return True
    finally:
        if tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)


COMPARE_FORMAT = 1
COMPARE_FILE = re.compile(r'run\.json|call-[0-9]{2}\.json|call-[0-9]{2}-[0-9]\.jpg')


def export_compare_run(source: str, folder: Path, run: dict, out: Path) -> bool:
    """Copy one floating-comparison run recorded by the DP server (compare-runs)."""
    tid = folder.name
    dest = out / source / tid
    marker = {'format': COMPARE_FORMAT, 'updated_at': run.get('updated_at'), 'ended_at': run.get('ended_at')}
    try:
        old = json.loads((dest / 'compare_run.json').read_text(encoding='utf-8'))
        if {k: old.get(k) for k in marker} == marker:
            return False
    except (OSError, ValueError):
        pass
    (out / source).mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix='.tmp-' + tid[:8] + '-', dir=out / source))
    try:
        names = sorted(p.name for p in folder.iterdir() if p.is_file() and COMPARE_FILE.fullmatch(p.name))
        for name in names:
            shutil.copyfile(folder / name, tmp / name)
        meta = {'source': source, 'task_id': tid, **marker, 'mode': run.get('mode'), 'stores': [run.get('source'), run.get('target')],
                'calls': len(run.get('calls') or []), 'end': run.get('end'), 'files': names}
        (tmp / 'compare_run.json').write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding='utf-8')
        if dest.exists():
            old_dir = dest.with_name('.old-' + tid)
            shutil.rmtree(old_dir, ignore_errors=True)
            dest.rename(old_dir)
            tmp.rename(dest)
            shutil.rmtree(old_dir, ignore_errors=True)
        else:
            tmp.rename(dest)
        return True
    finally:
        if tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)


def export_compare_runs(devices: Path | None, out: Path, now: datetime) -> dict:
    """Finished (or abandoned) floating comparisons of every device, for offline regression."""
    summary = {'exported': 0, 'unchanged': 0, 'running': 0, 'errors': []}
    if not devices or not devices.is_dir():
        return summary
    for device in sorted(devices.iterdir()):
        root = device / 'mobile-data' / 'compare-runs'
        if not root.is_dir():
            continue
        for folder in sorted(root.iterdir()):
            try:
                run = json.loads((folder / 'run.json').read_text(encoding='utf-8'))
            except (OSError, ValueError):
                continue
            if not re.fullmatch('[0-9a-f]{32}', folder.name) or not isinstance(run, dict) or run.get('task') != folder.name:
                continue
            if not run.get('ended_at'):
                updated = parse_time(run.get('updated_at'))
                if updated is None or now - updated < STALE_AFTER:
                    summary['running'] += 1
                    continue
            try:
                summary['exported' if export_compare_run(device.name, folder, run, out) else 'unchanged'] += 1
            except OSError as e:
                summary['errors'].append(f'{device.name}/{folder.name}: {e}')
    return summary


def chown_tree(path: Path, owner: str):
    u = pwd.getpwnam(owner)
    for root, dirs, files in os.walk(path):
        os.chown(root, u.pw_uid, u.pw_gid)
        for name in dirs + files:
            os.chown(os.path.join(root, name), u.pw_uid, u.pw_gid, follow_symlinks=False)


def export(devices: Path | None, history: Path | None, out: Path, owner: str | None = None, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    out.mkdir(parents=True, exist_ok=True)
    seen, summary = set(), {'exported': 0, 'unchanged': 0, 'running': 0, 'duplicate': 0, 'errors': []}
    for source, tasks_dir in sources(devices, history):
        try:
            rows = list(read_tasks(tasks_dir))
        except sqlite3.Error as e:
            summary['errors'].append(f'{source}: {e}')
            continue
        for tid, data in rows:
            if tid in seen:
                summary['duplicate'] += 1
                continue
            seen.add(tid)
            status = finished(data, now)
            if not status:
                summary['running'] += 1
                continue
            try:
                summary['exported' if export_task(source, tasks_dir, tid, data, status, out) else 'unchanged'] += 1
            except OSError as e:
                summary['errors'].append(f'{source}/{tid}: {e}')
    compare = out.parent / 'compare'
    summary['compare'] = export_compare_runs(devices, compare, now)
    if owner:
        chown_tree(out, owner)
        if compare.is_dir():
            chown_tree(compare, owner)
    return summary


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--devices', type=Path, default=Path('/var/lib/dealpilot/devices'))
    ap.add_argument('--history', type=Path, default=Path('/var/lib/dealpilot-eval/phone-history'))
    ap.add_argument('--out', type=Path, default=Path('/var/lib/dealpilot-eval/archive/cases/phone'))
    ap.add_argument('--owner', default='dealeval')
    a = ap.parse_args(argv)
    s = export(a.devices, a.history, a.out, a.owner)
    print(json.dumps(s, ensure_ascii=False))
    return 1 if s['errors'] else 0


if __name__ == '__main__':
    sys.exit(main())
