"""Phone task export (phone_sync) and import as evaluation cases (phone_cases)."""
import io, json, sqlite3, sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pytest
from PIL import Image
import store as db, jobs, phone_sync, phone_cases, workflow

NOW = datetime(2026, 12, 11, 10, 0, tzinfo=timezone.utc)


def png(color):
    out = io.BytesIO(); Image.new('RGB', (12, 20), color).save(out, format='PNG'); return out.getvalue()


def make_device(root: Path, name: str, tasks: list[dict], files: dict[str, dict[str, bytes]]):
    t = root / name / 'mobile-data' / 'tasks'
    (t / 'tasks').mkdir(parents=True)
    con = sqlite3.connect(t / 'tasks.sqlite3')
    con.execute('CREATE TABLE tasks(id TEXT PRIMARY KEY, created_at TEXT, data_json TEXT)')
    for task in tasks:
        con.execute('INSERT INTO tasks VALUES(?,?,?)', (task['id'], task['created_at'], json.dumps(task, ensure_ascii=False)))
    con.commit(); con.close()
    for tid, fs in files.items():
        d = t / 'tasks' / tid; d.mkdir()
        for n, b in fs.items():
            (d / n).write_bytes(b)
    return t


def page_info(subtask, ref):
    return json.dumps({'role': 'page_info', 'request_id': 'x', 'input': {'subtask': subtask, 'input_refs': [ref]}}).encode()


CONCLUSION = json.dumps({'sources': [{'id': 's1'}], 'baseline': {'price_minor': 9900}}).encode()
REPLY = json.dumps({'answer': '实付 99 元'}, ensure_ascii=False).encode()


def task(tid, status, updated='2026-12-11T09:00:00Z', revision=3):
    return {'id': tid, 'status': status, 'created_at': '2026-12-11T08:00:00Z', 'updated_at': updated, 'revision': revision,
            'phase': 'DONE', 'platform': 'JD', 'input': {'text': '小佩饮水机', 'requirements': ''},
            'context': {'source_platform': 'TAOBAO_FAMILY', 'target_platform': 'JD'},
            'result': {'platform_reports': {}}, 'experiment': {'model': 'doubao-test', 'algorithm': {'git_commit': 'abc'}}}


@pytest.fixture
def setup(tmp_path, monkeypatch):
    archive = tmp_path / 'archive'; scope = archive / '优惠核价评测'; data = scope / '平台数据'
    for k, v in [('ARCHIVE', archive), ('SCOPE', scope), ('DATA', data)]:
        monkeypatch.setattr(db, k, v)
    db.init(); workflow.init(); jobs.STOP.clear()
    devices = tmp_path / 'devices'
    files = {'T-DONE': {'screen-a.png': png('red'), 'screen-b.png': png('blue'), 'screen-search.png': png('green'),
                        'input-r1.json': page_info('READ_OFFERS', 'a'), 'input-r2.json': page_info('CART_FACTS', 'b'),
                        'input-r3.json': json.dumps({'role': 'demand', 'input': {}}).encode(),
                        'input-c1.json': CONCLUSION, 'output-c1.json': REPLY}}
    make_device(devices, 'phone-a', [task('T-DONE', 'COMPLETED'), task('T-FAIL', 'ERROR'),
                                     task('T-RUN', 'RUNNING', updated='2026-12-11T09:55:00Z'),
                                     task('T-OLD', 'PAUSED', updated='2026-12-09T09:00:00Z')], files)
    out = archive / 'cases' / 'phone'
    return devices, out


def test_export_layout(setup):
    devices, out = setup
    s = phone_sync.export(devices, None, out, now=NOW)
    assert s == {'exported': 3, 'unchanged': 0, 'running': 1, 'duplicate': 0, 'errors': [],
                 'compare': {'exported': 0, 'unchanged': 0, 'running': 0, 'errors': []}}
    d = out / 'phone-a' / 'T-DONE'
    meta = json.loads((d / 'phone_case.json').read_text())
    assert [(e['file'], e['stage']) for e in meta['evidence']] == [('screen-a.png', 'offer'), ('screen-b.png', 'checkout')]
    assert not (d / 'evidence' / 'screen-search.png').exists()
    assert (d / 'originals' / 'input-c1.json').read_bytes() == CONCLUSION and (d / 'originals' / 'output-c1.json').is_file()
    assert json.loads((out / 'phone-a' / 'T-OLD' / 'phone_case.json').read_text())['status'] == 'ABANDONED'
    assert phone_sync.export(devices, None, out, now=NOW)['unchanged'] == 3


def test_import_cases(setup, monkeypatch):
    devices, out = setup
    phone_sync.export(devices, None, out, now=NOW)
    s = phone_cases.import_phone()
    assert len(s['created']) == 3 and not s['errors'], s
    done = db.case(db.one("SELECT * FROM cases WHERE task_id='T-DONE'"))
    assert done['title'] == '小佩饮水机' and done['platform'] == '淘宝 / 京东' and done['source'] == '真机 · phone-a'
    assert [e['stage'] for e in done['evidence']] == ['offer', 'checkout']
    assert done['historical']['phone_task']['status'] == 'COMPLETED'
    fail = db.one("SELECT title FROM cases WHERE task_id='T-FAIL'")['title']
    assert fail.startswith('【失败】')
    assert db.one("SELECT title FROM cases WHERE task_id='T-OLD'")['title'].startswith('【未结束】')
    assert s['samples'] == 1  # the conclusion input paired with its original reply
    again = phone_cases.import_phone()
    assert again['unchanged'] == 3 and not again['created'] and not again['updated']


def test_refresh_draft_but_not_approved(setup):
    devices, out = setup
    phone_sync.export(devices, None, out, now=NOW); phone_cases.import_phone()
    db.execute("UPDATE cases SET status='approved' WHERE task_id='T-DONE'")
    con = sqlite3.connect(devices / 'phone-a' / 'mobile-data' / 'tasks' / 'tasks.sqlite3')
    for tid in ('T-DONE', 'T-FAIL'):
        t = task(tid, 'COMPLETED', updated='2026-12-11T09:30:00Z', revision=4)
        con.execute('UPDATE tasks SET data_json=? WHERE id=?', (json.dumps(t), tid))
    con.commit(); con.close()
    assert phone_sync.export(devices, None, out, now=NOW)['exported'] == 2
    s = phone_cases.import_phone()
    assert s['kept_approved'] == 1 and len(s['updated']) == 1
    assert not db.one("SELECT title FROM cases WHERE task_id='T-FAIL'")['title'].startswith('【失败】')


def test_history_source_and_live_wins(setup, tmp_path):
    devices, out = setup
    history = tmp_path / 'history'
    make_device(history, 'serein-local', [task('T-DONE', 'COMPLETED'), task('T-LEGACY', 'CANCELLED')], {})
    # history layout is <history>/<label>/tasks; move the generated mobile-data/tasks there
    (history / 'serein-local' / 'mobile-data' / 'tasks').rename(history / 'serein-local' / 'tasks')
    s = phone_sync.export(devices, history, out, now=NOW)
    assert s['duplicate'] == 1
    assert (out / 'history-serein-local' / 'T-LEGACY' / 'phone_case.json').is_file()
    assert not (out / 'history-serein-local' / 'T-DONE').exists()


def test_bad_screenshot_reported(setup):
    devices, out = setup
    phone_sync.export(devices, None, out, now=NOW)
    (out / 'phone-a' / 'T-DONE' / 'evidence' / 'screen-a.png').write_bytes(b'not an image')
    s = phone_cases.import_phone()
    assert any(e.get('file') == 'screen-a.png' for e in s['errors'])
    done = db.case(db.one("SELECT * FROM cases WHERE task_id='T-DONE'"))
    assert [e['stage'] for e in done['evidence']] == ['checkout']


def test_offer_reader_screens_come_from_the_task_context(tmp_path):
    """0.6.0+: a scan read by one offer_reader call saves no per-screen page_info input."""
    t = task('T-BATCH', 'COMPLETED')
    t['context']['guided_readings'] = {
        'source': {'offers': {'section': 'offers', 'ref': 'o1',
                              'native': {'surface': {'bounds': [0, 0, 9, 9]}, 'viewer_name': '优惠明细',
                                         'offers': [{'text': 'OLD_OBSERVED_ROW'}], 'batch_scope': 'detail'}}, 'offers:2': {'section': 'offers', 'ref': 'o2'},
                   'detail': {'section': 'detail', 'ref': 'd1'}, 'cart': {'section': 'cart', 'ref': 'c1'},
                   'offers:gone': {'section': 'offers', 'ref': 'missing'}, 'offers:bad': {'section': 'offers', 'ref': '../x'}},
        'target': {'offers': {'ref': 'o3'}}}
    reader_input = json.dumps({'subtask': 'READ_OFFER_SCREENS', 'platform': 'JD', 'frames': [{'frame': 'F1', 'lines': []}]})
    files = {'T-BATCH': {**{f'screen-{r}.png': png('red') for r in ('o1', 'o2', 'o3', 'd1', 'c1')},
                         'input-r9.json': reader_input.encode(), 'input-r2.json': page_info('CART_FACTS', 'c1')}}
    devices = tmp_path / 'devices'
    make_device(devices, 'phone-a', [t], files)
    out = tmp_path / 'out'
    assert phone_sync.export(devices, None, out, now=NOW)['exported'] == 1
    meta = json.loads((out / 'phone-a' / 'T-BATCH' / 'phone_case.json').read_text())
    got = {e['file']: (e['stage'], e['subtask']) for e in meta['evidence']}
    assert got == {'screen-o1.png': ('offer', 'READ_OFFER_SCREENS'), 'screen-o2.png': ('offer', 'READ_OFFER_SCREENS'),
                   'screen-o3.png': ('offer', 'READ_OFFER_SCREENS'), 'screen-c1.png': ('checkout', 'CART_FACTS')}
    assert meta['format'] == phone_sync.FORMAT == 3
    viewers = {e['file']: e.get('viewer') for e in meta['evidence']}
    assert viewers['screen-o1.png'] == {'surface': True, 'name': '优惠明细'}
    assert viewers['screen-o2.png'] is None and viewers['screen-c1.png'] is None
    assert 'OLD_OBSERVED_ROW' not in (out / 'phone-a' / 'T-BATCH' / 'phone_case.json').read_text()


def test_import_keeps_only_the_viewer_binding():
    assert phone_cases.phone_viewer({'surface': True, 'name': '优惠明细', 'offers': ['x']}) == {'surface': True, 'name': '优惠明细'}
    assert phone_cases.phone_viewer({'surface': 'yes', 'name': ' '}) is None
    assert phone_cases.phone_viewer('bad') is None


def test_format_change_reexports_unchanged_tasks(setup):
    devices, out = setup
    phone_sync.export(devices, None, out, now=NOW)
    path = out / 'phone-a' / 'T-DONE' / 'phone_case.json'
    meta = json.loads(path.read_text()); meta['format'] = 1
    path.write_text(json.dumps(meta))
    assert phone_sync.export(devices, None, out, now=NOW)['exported'] == 1
    assert json.loads(path.read_text())['format'] == phone_sync.FORMAT
