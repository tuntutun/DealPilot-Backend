"""Floating-comparison runs: export from the DP server data and offline contract replay."""
import json, sys
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pytest
import compare_replay, phone_sync

NOW = datetime(2026, 12, 22, 8, 0, tzinfo=timezone.utc)
TASK = 'a' * 32
PRODUCT = dict(name='运动鞋', item='X201', shop='品牌自营', specs=['黑色', '42'], qty=2, unit='双',
               reason='原选黑色42码', modelKnown=True, origin='selected', query='X201跑鞋')


def call(number=1, output=PRODUCT, accepted=True, issue=None, **extra):
    prompt, schema = compare_replay.contract.model_contract('selection')
    raw = json.dumps(output, ensure_ascii=False)
    result = compare_replay.contract.validate('selection', json.loads(raw), {'qty': 2}) if accepted else None
    return dict(format=1, task=TASK, number=number, stage='selection', mapped=False, site='jd', request_id='r',
                input={'qty': 2}, instructions=prompt, schema=schema, crops=[f'call-{number:02d}-0.jpg'],
                response_ok=True, response_error=None, output=raw, result=result, issue=issue, provider_ms=900, **extra)


def device(root, calls, run=None, name='phone-a', task=TASK):
    folder = root / name / 'mobile-data' / 'compare-runs' / task
    folder.mkdir(parents=True)
    run = run or dict(format=1, task=task, mode='cartReplay', source='jd', target='tb', calls=[],
                      updated_at='2026-12-22T07:00:00Z', ended_at='2026-12-22T07:00:00Z', end={'state': 'stopped', 'calls': len(calls)})
    (folder / 'run.json').write_text(json.dumps(run))
    for c in calls:
        (folder / f"call-{c['number']:02d}.json").write_text(json.dumps(c, ensure_ascii=False))
        (folder / f"call-{c['number']:02d}-0.jpg").write_bytes(b'\xff\xd8crop')
    (folder / 'compare-session.json').write_text('{}')
    return folder


def exported(tmp_path, calls, **kw):
    devices = tmp_path / 'devices'
    device(devices, calls, **kw)
    out = tmp_path / 'compare'
    summary = phone_sync.export_compare_runs(devices, out, NOW)
    return out, summary


def test_finished_runs_are_exported_with_only_their_records(tmp_path):
    out, summary = exported(tmp_path, [call()])
    assert summary == {'exported': 1, 'unchanged': 0, 'running': 0, 'errors': []}
    folder = out / 'phone-a' / TASK
    assert sorted(p.name for p in folder.iterdir()) == ['call-01-0.jpg', 'call-01.json', 'compare_run.json', 'run.json']
    meta = json.loads((folder / 'compare_run.json').read_text())
    assert (meta['mode'], meta['stores'], meta['end']['state']) == ('cartReplay', ['jd', 'tb'], 'stopped')
    assert phone_sync.export_compare_runs(tmp_path / 'devices', out, NOW)['unchanged'] == 1


def test_running_runs_wait_and_abandoned_runs_are_exported(tmp_path):
    devices = tmp_path / 'devices'
    base = dict(format=1, mode='detail', source='jd', target='tb', calls=[], ended_at=None)
    device(devices, [], run=dict(base, task='b' * 32, updated_at='2026-12-22T07:30:00Z'), task='b' * 32)
    device(devices, [], run=dict(base, task='c' * 32, updated_at='2026-12-20T07:30:00Z'), name='phone-b', task='c' * 32)
    summary = phone_sync.export_compare_runs(devices, tmp_path / 'compare', NOW)
    assert (summary['running'], summary['exported']) == (1, 1)
    assert (tmp_path / 'compare' / 'phone-b' / ('c' * 32) / 'run.json').is_file()


def test_export_reports_compare_runs_beside_tasks(tmp_path):
    devices = tmp_path / 'devices'
    device(devices, [call()])
    summary = phone_sync.export(devices, None, tmp_path / 'cases' / 'phone', now=NOW)
    assert summary['compare']['exported'] == 1
    assert (tmp_path / 'cases' / 'compare' / 'phone-a' / TASK / 'call-01.json').is_file()


def test_replay_finds_nothing_when_the_contract_agrees(tmp_path):
    out, _ = exported(tmp_path, [call()])
    report = compare_replay.check(out)
    assert (report['runs'], report['calls'], report['differ'], report['items']) == (1, 1, 0, [])
    assert compare_replay.main(['--archive', str(out)]) == 0


def test_replay_reports_changed_decisions(tmp_path, capsys):
    changed = call(2)
    changed['result'] = dict(changed['result'], qty=1)          # accepted differently then
    refused = call(3, accepted=False, issue='schema')            # refused then, accepted now
    stale = call(4, accepted=False, issue='stale')               # never judged
    schema = call(5)
    schema['schema'] = {'type': 'object'}
    out, _ = exported(tmp_path, [call(1), changed, refused, stale, schema])
    report = compare_replay.check(out)
    rows = {r['number']: r for r in report['items']}
    assert report['differ'] == 2 and sorted(rows) == [2, 3, 5]
    assert rows[3]['recorded'] == 'schema' and rows[3]['now'] == 'accepted'
    assert rows[5]['schema_changed'] and rows[5]['same'] is True
    assert compare_replay.main(['--archive', str(out)]) == 1
    assert '2 differ' in capsys.readouterr().out


def test_unreadable_output_is_reported_as_refused(tmp_path):
    bad = call(1, accepted=False, issue='invalid_json')
    bad['output'] = '{'
    out, _ = exported(tmp_path, [bad])
    assert compare_replay.check(out)['differ'] == 0
