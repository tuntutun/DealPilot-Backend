#!/usr/bin/env python3
"""Re-run one historical role against frozen observations. Never controls a phone."""
import argparse
import json
import os
from pathlib import Path
import re


def prepare_replay(store, task_id, request_id):
    from experiments import all_events
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', task_id) or not re.fullmatch(r'[a-f0-9]{32}', request_id):
        raise ValueError('Invalid task or request ID')
    directory = (store.data_dir / 'tasks' / task_id).resolve()
    payload = json.loads((directory / ('input-' + request_id + '.json')).read_text())
    start = next((event for event in all_events(store, task_id) if event['kind'] == 'ROLE_START'
                  and (event.get('data') or {}).get('request_id') == request_id), None)
    if start is None:
        raise ValueError('No matching ROLE_START evidence')
    data = start['data']
    images = data.get('original_images')
    if images is None:
        derived = {item['derived_path'] for item in data.get('image_transforms', [])}
        images = [path for path in data.get('input_refs', []) if Path(path).suffix.lower()
                  in {'.png', '.jpg', '.jpeg', '.webp'} and path not in derived]
    for name in images:
        path = Path(name).resolve()
        if directory not in path.parents or not path.is_file():
            raise ValueError('Original evidence is missing or outside the source task: %s' % path)
    return payload, images


def replay(store, engine, task_id, request_id, run_id=None, prepared=None, cancelled=None):
    payload, images = prepared or prepare_replay(store, task_id, request_id)
    task = store.get_task(run_id) if run_id else store.create_task(
        {'text': 'Offline role replay', 'replay_of': {'task_id': task_id, 'request_id': request_id}})
    run_id = task['id']
    if task['status'] == 'CANCELLED' or (cancelled and cancelled()):
        return {'run_id': run_id, 'mode': 'OFFLINE_ROLE_REPLAY', 'status': 'CANCELLED'}
    store.update_task(run_id, {'status': 'RUNNING', 'mode': 'OFFLINE_ROLE_REPLAY'})
    try:
        # Original business payload and original images, with today's algorithm/model/experience snapshot.
        answer = engine.call(payload['role'], run_id, payload['input'], images=images,
                             cancelled=lambda: bool(cancelled and cancelled()) or store.get_task(run_id)['status'] == 'CANCELLED')
        if store.get_task(run_id)['status'] == 'CANCELLED':
            return {'run_id': run_id, 'mode': 'OFFLINE_ROLE_REPLAY', 'status': 'CANCELLED'}
        store.update_task(run_id, {'status': 'COMPLETED', 'result': {'role_output': answer}})
        return {'run_id': run_id, 'mode': 'OFFLINE_ROLE_REPLAY', 'output': answer}
    except Exception as error:
        if store.get_task(run_id)['status'] != 'CANCELLED':
            store.update_task(run_id, {'status': 'ERROR', 'error': str(error)})
        raise


def frozen_replay(store, task_id, request_id):
    """Return the recorded answer verbatim; no model, repair, or device work."""
    from task_cleanup import task_directory
    if not re.fullmatch(r'[a-f0-9]{32}', request_id):
        raise ValueError('Invalid request ID')
    directory = task_directory(store, task_id)
    paths = [directory / (prefix + request_id + '.json') for prefix in ('answer-', 'output-')]
    paths = [p for p in paths if p.is_file() and not p.is_symlink()]
    if len(paths) != 1:
        raise ValueError('Frozen answer missing or ambiguous')
    return {'task_id': task_id, 'request_id': request_id, 'mode': 'FROZEN_ROLE_REPLAY',
            'model_calls': 0, 'output': json.loads(paths[0].read_text())}


def main(argv=None):
    from contextlib import ExitStack
    parser = argparse.ArgumentParser(description=__doc__)
    root = Path(__file__).resolve().parent
    parser.add_argument('task_id')
    parser.add_argument('request_id')
    parser.add_argument('--trace', type=Path, help='Verified private trace ZIP; no original device paths needed')
    parser.add_argument('--mode', choices=('frozen', 'live'), default='frozen')
    parser.add_argument('--data-dir', type=Path, default=root.parent / 'DealPilot-Data')
    parser.add_argument('--library-dir', type=Path, default=root.parent / 'DealPilot-Experience-Library')
    parser.add_argument('--algorithm-dir', type=Path)
    parser.add_argument('--model', help='Required for explicit paid live replay')
    args = parser.parse_args(argv)
    if args.mode == 'frozen' and args.model:
        parser.error('--model requires explicit --mode live')
    if args.mode == 'live' and not args.model:
        parser.error('--mode live requires --model')
    if args.algorithm_dir:
        os.environ['DEALPILOT_ALGORITHM_DIR'] = str(args.algorithm_dir.resolve())
    with ExitStack() as stack:
        if args.trace:
            from trace_bundle import open_trace
            source = stack.enter_context(open_trace(args.trace))
            if source.task['id'] != args.task_id:
                raise ValueError('Task ID does not match trace')
        else:
            from store import Store
            source = Store(args.data_dir, args.library_dir)
            stack.callback(source.close)
        if args.mode == 'frozen':
            result = frozen_replay(source, args.task_id, args.request_id)
        else:
            from agents import AgentEngine
            from store import Store
            prepared = prepare_replay(source, args.task_id, args.request_id)
            destination = source
            if args.trace:
                destination = Store(args.data_dir, args.library_dir)
                stack.callback(destination.close)
            result = replay(destination, AgentEngine(destination, destination.data_dir, model=args.model),
                            args.task_id, args.request_id, prepared=prepared)
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
