"""Background interpretation of a finished platform; no device operations."""
import copy
import re

import offer_interpretation as output
import offer_history


def _event(runtime, task_id, kind, **fields):
    # An optional output diagnostic must not turn a completed shopping step
    # into a failure, even if its log sink is temporarily unavailable.
    try:
        runtime.store.event(task_id, kind, role='offer_interpreter', **fields)
    except Exception:
        pass


def project(context):
    for side, report in context.get('platform_reports', {}).items():
        try:
            saved = context.get('offer_interpretations', {}).get(side)
            saved, migrated = offer_history.migrate(saved, report)
            if migrated:
                context['offer_interpretations'][side] = saved
            if saved and saved.get('fingerprint') == output.fingerprint(report):
                report['interpretation'] = copy.deepcopy(saved['result'])
            elif context.get('offer_interpretation_enabled'):
                report['interpretation'] = output.fallback(output.build(report), 'waiting')
        except Exception:
            # Optional presentation must never prevent saving the raw report,
            # completing the platform or handing the phone back to the user.
            report.pop('interpretation', None)


def resume(runtime, task_id):
    try:
        _resume(runtime, task_id)
    except Exception as error:
        _event(runtime, task_id, 'OFFER_INTERPRETATION_FALLBACK',
            message='优惠解读未启动，保留已核实金额与原始优惠',
            data={'reason': type(error).__name__, 'detail': str(error)[:160]})


def _resume(runtime, task_id):
    with runtime._condition:
        task = runtime.store.get_task(task_id) or {}
        context = task.get('context') or {}
        if (not context.get('offer_interpretation_enabled') or task.get('archived_at')
                or task.get('status') not in {'QUEUED', 'RUNNING', 'HUMAN_WAIT', 'COMPLETED'}
                or runtime._stopping.is_set()):
            return
        if not hasattr(runtime, '_interpretation_jobs'):
            runtime._interpretation_jobs = set()
        for side, report in context.get('platform_reports', {}).items():
            saved = context.get('offer_interpretations', {}).get(side)
            saved, migrated = offer_history.migrate(saved, report)
            if migrated:
                context['offer_interpretations'][side] = saved
                publish(runtime, task_id, context)
            # A finished source report can be explained while the user starts
            # the target platform. It does not depend on the whole task ending.
            if (report.get('quote_pending') and task.get('status') != 'COMPLETED'
                    and side == (context.get('runtime') or {}).get('side', '').lower()):
                continue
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
            rule_diagnostics = {}
            data = output.build(report, rule_diagnostics=rule_diagnostics)
            _event(runtime, task_id, 'OFFER_RULE_RETRIEVAL',
                   message='通用优惠规则检索完成', data={'side': side, **rule_diagnostics})
            context['offer_interpretations'][side] = {
                'fingerprint': key[2], 'evidence_digest': key[2], 'result': output.fallback(data)}
            publish(runtime, task_id, context)
            runtime._interpretation_jobs.add(key)
            try:
                runtime._submit_background(run, runtime, key, copy.deepcopy(report), data, task_ids=(task_id,))
            except Exception:
                runtime._interpretation_jobs.discard(key)
                context['offer_interpretations'][side]['result']['state'] = 'fallback'
                publish(runtime, task_id, context)
                raise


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
        try:
            task = runtime.store.get_task(task_id) or {}
            context = task.get('context') or {}
            saved = context.get('offer_interpretations', {}).get(side) or {}
            latest = context.get('platform_reports', {}).get(side)
            return (not runtime._stopping.is_set() and not task.get('archived_at')
                    and task.get('status') not in {'CANCELLED', 'PAUSED'} and latest is not None
                    and saved.get('fingerprint') == digest and output.fingerprint(latest) == digest)
        except Exception:
            # Unreadable or malformed late data cannot authorize a stale write.
            return False

    result = None
    try:
        result = output.fallback(data, 'fallback')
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
            _event(runtime, task_id, 'OFFER_INTERPRETATION_FALLBACK',
                message='优惠解读未完成，保留已核实金额与原始优惠',
                data={'side': side, 'reason': type(error).__name__, 'detail': str(error)[:160]})
    finally:
        try:
            with runtime._condition:
                if result is not None and current():
                    task = runtime.store.get_task(task_id)
                    context = task['context']
                    context['offer_interpretations'][side]['result'] = result
                    publish(runtime, task_id, context)
                    _event(runtime, task_id, 'OFFER_INTERPRETATION_READY',
                        message='优惠结论已整理' if result['state'] == 'ready' else '已保留基础优惠结果',
                        data={'side': side, 'fingerprint': digest, 'state': result['state'],
                              'rule_ids': [r['id'] for r in data['rules']]})
        except Exception as error:
            _event(runtime, task_id, 'OFFER_INTERPRETATION_FALLBACK',
                message='优惠解读未能保存，原始优惠仍保留',
                data={'side': side, 'reason': type(error).__name__, 'detail': str(error)[:160]})
        finally:
            with runtime._condition:
                runtime._interpretation_jobs.discard(key)
