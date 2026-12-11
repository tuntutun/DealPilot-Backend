"""Explicit failure-only retries; ordinary handoffs and pause/resume stay unchanged."""
import copy
import hashlib
import json
import uuid


OFFER_STEPS = {'detail', 'read_offers', 'picture_offers'}
CART_STEPS = {'open_cart', 'read_cart', 'reread_cart', 'refresh', 'picture_cart', 'cart_reading'}
HANDOFF_RETRIES = {'offers_wait': {'picture_offers'}, 'cart_review': {'reread_cart'},
                   'cart_select': {'confirm_cart'}}


def _retire_pending(context, section):
    side = str(context['runtime'].get('side', 'SOURCE')).lower()
    for reading in context.get('guided_readings', {}).get(side, {}).values():
        if reading.get('section') == section and reading.get('state') == 'pending':
            reading.update(state='superseded', note='本步骤已明确重试，旧尝试不再更新结果')


def retry_capability(task):
    """Issue a token for this failure, never for a normal manual or paused state."""
    if not task or task.get('archived_at') or task.get('status') not in {'ERROR', 'HUMAN_WAIT'}:
        return None
    context = task.get('context') or {}
    guide = context.get('guided') or {}
    side = str((context.get('runtime') or {}).get('side', 'SOURCE')).lower()
    if (not guide or (context.get('platform_reports') or {}).get(side)
            or (task.get('conversation') or {}).get('pending')):
        return None
    step = guide.get('step')
    manual = task.get('manual_request') or {}
    choice = None
    target = step
    if task['status'] == 'HUMAN_WAIT':
        choice = manual.get('retry_choice')
        if (choice not in HANDOFF_RETRIES.get(step, set())
                or choice not in {b.get('id') for b in manual.get('buttons', [])}):
            return None
        if choice in {'confirm_cart', 'reread_cart'} and (
                not guide.get('user_cart_ack') or guide.get('cart_selection_owner') != 'user'):
            return None
    else:
        if manual:
            return None
        if step in OFFER_STEPS:
            target = 'read_offers'
        elif (step in CART_STEPS and guide.get('user_cart_ack')
              and guide.get('cart_selection_owner') == 'user'):
            target = 'picture_cart'
        elif step not in {'demand', 'search'}:
            return None
    identity = [task['id'], task['status'], side, step, task.get('error'), manual.get('id'),
                choice, guide.get('command_id'), guide.get('step_retry_id'), guide.get('resume_attempt_id')]
    token = hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()
    return {'token': token, 'step': step, 'target': target, 'choice': choice, 'title': '重试当前步骤'}


def retry_failed_step(runtime, task_id, token):
    from runtime import TERMINAL
    with runtime._condition:
        task = runtime.store.get_task(task_id)
        capability = retry_capability(task)
        if (not capability or not isinstance(token, str) or token != capability['token']
                or runtime._stopping.is_set() or task_id in runtime._archiving):
            raise ValueError('失败步骤已变化，请使用当前悬浮球的重试按钮')
        active_id = runtime._active_task_id
        if active_id not in {None, task_id}:
            active = runtime.store.get_task(active_id)
            if not active or active.get('status') not in TERMINAL:
                raise ValueError('另一个任务正在使用手机')
        if capability['choice']:
            # The server explicitly marked this existing failure handoff. Never
            # choose a normal product/add/cart confirmation on the user's behalf.
            task = copy.deepcopy(task)
            guide = task['context']['guided']
            target = 'picture_offers' if capability['choice'] == 'picture_offers' else 'picture_cart'
            guide.update(step_retry_id=uuid.uuid4().hex, step_retry_stage=target)
            _retire_pending(task['context'], 'offers' if target == 'picture_offers' else 'cart')
            return runtime._guide_control(task, {'action': 'guided_step', 'actor': 'user',
                'handoff_id': task['manual_request']['id'], 'choice': capability['choice']})

        if hasattr(runtime.engine, 'pin'):
            runtime.engine.pin(task_id)
        context = copy.deepcopy(task['context'])
        guide = context['guided']
        target = capability['target']
        attempt = uuid.uuid4().hex
        guide.update(step=target, step_retry_id=attempt, step_retry_stage=target,
                     command_id=attempt, resume_attempt_id=attempt,
                     message='正在重新执行失败的当前步骤')
        # Retain every saved image and completed reading. Only obsolete pending
        # reads from the failed section lose permission to publish a late result.
        section = 'offers' if target == 'read_offers' else 'cart' if target == 'picture_cart' else None
        if section:
            _retire_pending(context, section)
        if target == 'search':
            # Search is read-only; a new attempt may repeat its navigation, but
            # never forget a completed product, cart or other-platform stage.
            search_intents = {'open_app', 'open_link', 'OPEN_SEARCH', 'TYPE_SEARCH', 'SUBMIT_SEARCH',
                              'RETURN_SEARCH_HOME', 'CLOSE_POPUP', 'RESUME_SHOP'}
            submitted = guide.get('search_submission') or (
                guide.get('search_input') if any(key.split(':')[0] == 'SUBMIT_SEARCH'
                                                 for key in guide.get('dispatches', [])) else None)
            if submitted and submitted.get('query') == guide.get('query'):
                # A verification page interrupted a search that was submitted;
                # once the user clears it the same results may already show.
                guide['retry_submitted_search'] = copy.deepcopy(submitted)
            guide['dispatches'] = [key for key in guide.get('dispatches', [])
                                   if key.split(':')[0] not in search_intents]
            for key in ('search_attempts', 'search_home_attempts', 'popup_closes', 'search_input',
                        'search_submission', 'last_search_action', 'global_entry', 'link_origin'):
                guide.pop(key, None)
            guide['search_retry_id'] = attempt
        elif target == 'picture_cart':
            from dealpilot_algorithm.purchase import purchase_report
            guide.update(automatic_cart=False, from_add=False, quote_pending=True)
            guide['purchase'] = purchase_report(guide)
        context['runtime']['restart_requires_observation'] = True
        runtime._renew(task_id)
        updated = runtime.store.update_task(task_id, {'context': context, 'status': 'QUEUED',
            'manual_request': None, 'error': None})
        if task_id not in runtime._queue and task_id != runtime._active_task_id:
            runtime._queue.append(task_id)
        runtime.store.event(task_id, 'GUIDED_STEP_RETRIED', message='重新执行失败的当前步骤',
            data={'from_step': capability['step'], 'step': target, 'attempt_id': attempt})
        runtime.store.event(task_id, 'TASK_STATUS', message='QUEUED', status='QUEUED',
                            data={'action': 'retry_step'})
        runtime._condition.notify_all()
        return updated
