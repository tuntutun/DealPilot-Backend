"""Offline regression over floating-comparison runs recorded by the DP server.

phone_sync exports every finished run to <archive>/cases/compare/<device>/<task>/.
Each call-NN.json keeps what the server sent to the model (input, instructions,
schema, product crops), the raw model output and the result the server accepted.

  python compare_replay.py [--archive DIR] [--json]

re-validates every recorded output with the current Algorithm contract (no model
call, no cost) and reports the calls the current code would treat differently:
an output once refused that is now accepted, one once accepted that is now refused
or accepted with a different result, and calls whose schema has changed since.
Exit status 1 when any call differs.
"""
from __future__ import annotations
import argparse, json, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'full_runtime'))
from dealpilot_algorithm import floating_compare as contract  # noqa: E402


def runs(base: Path):
    for meta in sorted(base.glob('*/*/compare_run.json')):
        yield meta.parent


def current(call: dict):
    """What the current contract makes of the recorded output: (verdict, result)."""
    if not isinstance(call.get('output'), str):
        return 'no output', None
    try:
        parsed = json.loads(call['output'])
    except json.JSONDecodeError:
        return 'invalid_json', None
    try:
        return 'accepted', contract.validate(call['stage'], parsed, call['input'], mapped=bool(call.get('mapped')))
    except contract.CartReadError as e:
        return 'refused: ' + str(e), None
    except (KeyError, TypeError, ValueError) as e:
        return 'refused: ' + (str(e) or type(e).__name__), None


def check_call(call: dict) -> dict:
    stage, mapped = call['stage'], bool(call.get('mapped'))
    prompt, schema = contract.model_contract(stage, mapped)
    recorded = 'accepted' if call.get('result') is not None else (call.get('issue') or 'refused')
    verdict, result = current(call)
    row = {'number': call.get('number'), 'stage': stage, 'recorded': recorded, 'now': verdict,
           'schema_changed': schema != call.get('schema'),
           # The server adds store and detail-title text to the contract prompt.
           'prompt_changed': not str(call.get('instructions', '')).startswith(prompt[:200])}
    if recorded == 'stale':
        row['same'] = None  # the reply arrived after a pause or deadline; never judged
    elif recorded == 'accepted':
        row['same'] = verdict == 'accepted' and result == call['result']
    else:
        row['same'] = verdict != 'accepted'
    return row


def check(base: Path) -> dict:
    report = {'runs': 0, 'calls': 0, 'differ': 0, 'schema_changed': 0, 'prompt_changed': 0, 'items': []}
    for folder in runs(base):
        report['runs'] += 1
        for path in sorted(folder.glob('call-[0-9][0-9].json')):
            try:
                call = json.loads(path.read_text(encoding='utf-8'))
                row = check_call(call)
            except (OSError, ValueError, KeyError, TypeError) as e:
                row = {'number': path.stem, 'stage': None, 'error': str(e), 'same': False}
            row['run'] = f'{folder.parent.name}/{folder.name}'
            report['calls'] += 1
            report['differ'] += row.get('same') is False
            report['schema_changed'] += bool(row.get('schema_changed'))
            report['prompt_changed'] += bool(row.get('prompt_changed'))
            if row.get('same') is False or row.get('schema_changed') or row.get('prompt_changed'):
                report['items'].append(row)
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--archive', type=Path, default=Path('/var/lib/dealpilot-eval/archive/cases/compare'))
    ap.add_argument('--json', action='store_true')
    a = ap.parse_args(argv)
    report = check(a.archive)
    if a.json:
        print(json.dumps(report, ensure_ascii=False, indent=1))
    else:
        print(f"{report['runs']} runs, {report['calls']} calls: {report['differ']} differ, "
              f"{report['schema_changed']} schema changed, {report['prompt_changed']} prompt changed")
        for row in report['items']:
            print(f"  {row['run']} #{row['number']} {row['stage']}: recorded {row.get('recorded')}, now {row.get('now', row.get('error'))}"
                  + (' [schema changed]' if row.get('schema_changed') else '') + (' [prompt changed]' if row.get('prompt_changed') else ''))
    return 1 if report['differ'] else 0


if __name__ == '__main__':
    sys.exit(main())
