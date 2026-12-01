"""Background interpretation of a finished platform; no device operations."""
import copy
import re

import offer_interpretation as output


def project(context):
    for side, report in context.get('platform_reports', {}).items():
        saved = context.get('offer_interpretations', {}).get(side)
        if saved and saved.get('fingerprint') == output.fingerprint(report):
            report['interpretation'] = copy.deepcopy(saved['result'])
        elif context.get('offer_interpretation_enabled'):
            report['interpretation'] = output.fallback(output.build(report), 'waiting')


def resume(runtime, task_id):
    with runtime._condition:
        task = runtime.store.get_task(task_id) or {}
        context = task.get('context') or {}
        if (not context.get('offer_interpretation_enabled') or task.get('archived_at')
                or task.get('status') != 'COMPLETED' or runtime._stopping.is_set()):
            return
        if not hasattr(runtime, '_interpretation_jobs'):
            runtime._interpretation_jobs = set()
        for side, report in context.get('platform_reports', {}).items():
            readings = context.get('guided_readings', {}).get(side, {})
            if any(r.get('state') == 'pending' for r in readings.values()):
                continue
            key = (task_id, side, output.fingerprint(report))
            saved = context.setdefault('offer_interpretations', {}).get(side)
            if key in runtime._interpretation_jobs or saved and saved.get('fingerprint') == key[2]:
                # A process restart cannot launch an already attempted role again.
                if saved and saved['result'].get('state') == 'pending' and key not in runtime._interpretation_jobs:
                    saved['result']['state'] = 'fallback'
                    publish(runtime, task_id, context)
                continue
            data = output.build(report)
            context['offer_interpretations'][side] = {'fingerprint': key[2], 'result': output.fallback(data)}
            publish(runtime, task_id, context)
            runtime._interpretation_jobs.add(key)
            runtime._submit_background(run, runtime, key, copy.deepcopy(report), data, task_ids=(task_id,))


def publish(runtime, task_id, context):
    project(context)
    task = runtime.store.get_task(task_id) or {}
    result = task.get('result')
    patch = {'context': context}
    if result:
        patch['result'] = {**result, 'platform_reports': copy.deepcopy(context.get('platform_reports', {}))}
    runtime.store.update_task(task_id, patch)


def run(runtime, key, report, data):
    task_id, side, digest = key

    def current():
        task = runtime.store.get_task(task_id) or {}
        context = task.get('context') or {}
        saved = context.get('offer_interpretations', {}).get(side) or {}
        latest = context.get('platform_reports', {}).get(side)
        return (not runtime._stopping.is_set() and not task.get('archived_at')
                and task.get('status') not in {'CANCELLED', 'PAUSED'} and latest is not None
                and saved.get('fingerprint') == digest and output.fingerprint(latest) == digest)

    result = output.fallback(data, 'fallback')
    try:
        if not current():
            return
        task = runtime.store.get_task(task_id)
        readings = task['context'].get('guided_readings', {}).get(side, {})
        candidates = [(report.get('cart_frame_ref'), 'cart'), ((readings.get('detail') or {}).get('ref'), 'detail')]
        candidates += [(e.get('ref'), 'offers') for e in report.get('offer_evidence', [])]
        images, roles, seen = [], [], set()
        for ref, role in candidates:
            if not re.fullmatch(r'[a-f0-9]{32}', str(ref or '')) or ref in seen:
                continue
            path = runtime.store.data_dir / 'tasks' / task_id / ('screen-' + ref + '.png')
            if path.is_file():
                images.append(str(path))
                roles.append({'ref': ref, 'role': role})
                seen.add(ref)
            if len(images) == 8:
                break
        answer = runtime.engine.call('offer_interpreter', task_id,
            {**data, 'image_roles': roles, 'subtask': 'explain_saved_offers', 'fingerprint': digest},
            images=images, cancelled=lambda: not current())
        result = output.validate(answer.get('data') or {}, data)
        if not {'cart', 'detail'}.issubset({r['role'] for r in roles}):
            result['identity'] = data['identity']
    except Exception as error:
        if current():
            runtime.store.event(task_id, 'OFFER_INTERPRETATION_FALLBACK', role='offer_interpreter',
                message='优惠解读未完成，保留已核实金额与原始优惠',
                data={'side': side, 'reason': type(error).__name__, 'detail': str(error)[:160]})
    finally:
        with runtime._condition:
            if current():
                task = runtime.store.get_task(task_id)
                context = task['context']
                context['offer_interpretations'][side]['result'] = result
                publish(runtime, task_id, context)
                runtime.store.event(task_id, 'OFFER_INTERPRETATION_READY', role='offer_interpreter',
                    message='优惠结论已整理' if result['state'] == 'ready' else '已保留基础优惠结果',
                    data={'side': side, 'fingerprint': digest, 'state': result['state'],
                          'rule_ids': [r['id'] for r in data['rules']]})
            runtime._interpretation_jobs.discard(key)
