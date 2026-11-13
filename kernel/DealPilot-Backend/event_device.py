"""Event-backed Android evidence and execution; ADB remains the visual fallback.

The debug ContentProvider is protected by DUMP and a shell UID check. No phone
listener or new credential is introduced. Device ownership and one-shot input
guards from DeviceController still apply before every dispatch.
"""
import base64
import copy
import json
import re
import time
import uuid

from adb import ADBError, DeviceController, PLATFORM_PACKAGES, _utc_now
from target_regions import same_surface, resolve_target, region_unchanged, target_obscured

AUTHORITY = 'content://com.dealpilot.vision2.desktop.page'
PACKAGES = {p for values in PLATFORM_PACKAGES.values() for p in values}


class ObserverUnavailable(RuntimeError):
    pass


class DesktopObserver:
    def __init__(self, device):
        self.device = device
        self.health = {'available': False, 'state': 'not_checked'}
        self.retry_at = 0

    def request(self, serial, method, payload=None, timings=None, mutating=False):
        encoded = base64.urlsafe_b64encode(json.dumps(payload or {}, ensure_ascii=False,
                                                     separators=(',', ':')).encode()).decode()
        reply = self.device._shell(serial, ['content', 'call', '--uri', AUTHORITY,
                                            '--method', method, '--arg', encoded],
                                   'native_' + method, timings if timings is not None else [],
                                   timeout=7 if mutating else 2.5, mutating=mutating)
        match = re.search(rb'result_b64=([A-Za-z0-9_=\-]+)', reply)
        if not match:
            raise ObserverUnavailable('observer_not_installed_or_disabled')
        try:
            result = json.loads(base64.urlsafe_b64decode(match[1]))
        except (ValueError, TypeError) as error:
            raise ObserverUnavailable('invalid_observer_response') from error
        if not isinstance(result, dict):
            raise ObserverUnavailable('invalid_observer_response')
        return result

    def state(self, serial, timings=None, force=False):
        if not force and time.monotonic() < self.retry_at:
            raise ObserverUnavailable(self.health.get('state', 'unavailable'))
        try:
            result = self.request(serial, 'state', timings=timings)
            if not result.get('ok'):
                raise ObserverUnavailable(result.get('error', 'observer_unavailable'))
            state = result['state']
            state['nativeTaskOwnsDevice'] = bool(result.get('native_busy'))
            state['observerVersion'] = result.get('observer_version')
            state['targetScopedActions'] = bool(result.get('target_scoped_actions'))
            if (state.get('protocol') != 1 or not isinstance(state.get('targets'), list)
                    or not state.get('observerEpoch') or not isinstance(state.get('stateVersion'), int)
                    or not isinstance(state.get('capturedUptimeMs'), int)
                    or not 0 < state.get('width', 0) <= 16000 or not 0 < state.get('height', 0) <= 16000):
                raise ObserverUnavailable('invalid_page_state')
            self.health = {'available': True, 'state': 'connected', 'protocol': 1,
                           'observer_version': result.get('observer_version'), 'native_busy': bool(result.get('native_busy')),
                           'observer_epoch': state['observerEpoch'], 'state_version': state['stateVersion']}
            self.retry_at = 0
            return state
        except (ObserverUnavailable, ADBError, KeyError, TypeError, ValueError) as error:
            self.health = {'available': False, 'state': str(error)[:160]}
            self.retry_at = time.monotonic() + 10
            raise ObserverUnavailable(self.health['state']) from error


def targets_for_state(state):
    result = []
    for raw in state.get('targets', []):
        r = raw.get('bounds') or {}
        box = [r.get(k) for k in ('left', 'top', 'right', 'bottom')]
        if (not all(type(v) is int for v in box) or not 0 <= box[0] < box[2] <= state['width']
                or not 0 <= box[1] < box[3] <= state['height']):
            continue
        result.append({'id': raw['ref'], 'text': raw.get('text', ''), 'resource_id': raw.get('resourceId'),
                       'bounds': box, 'center': [(box[0] + box[2]) // 2, (box[1] + box[3]) // 2],
                       'clickable': raw.get('clickable', False), 'editable': raw.get('editable', False),
                       'checked': raw.get('checked'), 'selected': raw.get('selected'),
                       'value': raw.get('value'), 'class': raw.get('className'),
                       'parent_id': raw.get('parentRef'), 'enabled': True, 'native_target': raw})
    return result


class EventDeviceController(DeviceController):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.observer = DesktopObserver(self)
        self._evidence_not_before = {}

    def observer_status(self):
        return copy.deepcopy(self.observer.health)

    def _wait_for_evidence(self, serial):
        remaining = self._evidence_not_before.get(serial, 0) - time.monotonic()
        if remaining > 0:
            time.sleep(remaining)

    def _native_observation(self, task_id, serial, surface, state, timings):
        identity = '%s:%s' % (state['observerEpoch'], state.get('windowId'))
        targets = targets_for_state(state)
        result = {'ok': True, 'task_id': str(task_id), 'serial': serial,
                  'observation_id': uuid.uuid4().hex, 'captured_at': _utc_now(),
                  'captured_at_ms': int(time.time() * 1000), 'width': state['width'], 'height': state['height'],
                  'package': state.get('packageName'), 'surface': surface, 'targets': targets,
                  'text': '\n'.join(t['text'] for t in targets if t['text']),
                  'native_state': copy.deepcopy(state), 'evidence_source': 'android_accessibility',
                  'input_allowed': bool(state.get('screenReady') and not state.get('nativeTaskOwnsDevice')),
                  'foreground': {'package': state.get('packageName'), 'window': identity, 'window_id': identity},
                  'capture_consistency': {'status': 'stable' if state.get('stable') else 'pending'},
                  'tree': {'requested': True, 'status': 'ok', 'truncated': bool(state.get('truncated'))},
                  'timings': timings, 'visual_status': 'NOT_REQUESTED'}
        filename = 'page-state-%s.json' % result['observation_id']
        result['state_path'] = self._write_artifact(self._task_dir(task_id), filename,
                                                   json.dumps(state, ensure_ascii=False).encode())
        result['state_url'] = '/artifacts/%s/%s' % (task_id, filename)
        with self._guard:
            self._latest[serial] = {'payload': copy.deepcopy(result), 'monotonic': time.monotonic(), 'consumed': False}
        return result

    def observe(self, task_id, serial, tree=False, surface='unknown'):
        selected = self._select_serial(serial)
        with self._lock(selected):
            self._wait_for_evidence(selected)
            if surface == 'manual_observation':
                return self.observe_visual(task_id, selected, surface)
            timings = []
            try:
                state = self.observer.state(selected, timings)
                if state.get('packageName') in PACKAGES or state.get('nativeTaskOwnsDevice'):
                    return self._native_observation(task_id, selected, surface, state, timings)
            except ObserverUnavailable:
                pass
            result = super().observe(task_id, selected, tree=tree, surface=surface)
            result['observer_status'] = self.observer_status()
            return result

    def observe_visual(self, task_id, serial, surface='visual_fallback'):
        selected = self._select_serial(serial)
        with self._lock(selected):
            self._wait_for_evidence(selected)
            for _ in range(2):
                try:
                    before = self.observer.state(selected)
                except ObserverUnavailable:
                    before = None
                result = super().observe(task_id, selected, tree=False, surface=surface)
                if not result.get('ok') or not before or before.get('packageName') not in PACKAGES:
                    return result
                try:
                    after = self.observer.state(selected)
                except ObserverUnavailable:
                    result['input_allowed'] = False
                    result['observer_status'] = self.observer_status()
                    return result
                consistent = (before['observerEpoch'] == after['observerEpoch']
                              and before.get('windowId') == after.get('windowId')
                              and result.get('package') == after['packageName']
                              and result['width'] == after['width'] and result['height'] == after['height'])
                if consistent:
                    result.update(native_state=after, targets=targets_for_state(after),
                                  text='\n'.join(t.get('text', '') for t in after['targets']),
                                  evidence_source='android_accessibility_and_screenshot', visual_status='CAPTURED')
                    result['input_allowed'] = bool(result.get('input_allowed') and after.get('screenReady') and not after.get('nativeTaskOwnsDevice'))
                    result['tree'] = {'requested': True, 'status': 'ok', 'truncated': bool(after.get('truncated'))}
                    with self._guard:
                        self._latest[selected]['payload'] = copy.deepcopy(result)
                    return result
            result['input_allowed'] = False
            result['capture_consistency']['status'] = 'unstable_native_tree'
            with self._guard:
                self._latest[selected]['payload'] = copy.deepcopy(result)
            return result

    def ensure_visual(self, task_id, serial, observation):
        if observation.get('screenshot_path'):
            return observation
        return self.observe_visual(task_id, serial, observation.get('surface', 'visual_fallback'))

    def _foreground_check(self, serial, record, action, timings):
        expected = record['payload'].get('native_state')
        if not expected:
            if self.observer.health.get('available'):
                try:
                    if self.observer.state(serial, timings, force=True).get('nativeTaskOwnsDevice'):
                        raise ADBError('native_task_owns_device', 'A native task owns the phone')
                except ObserverUnavailable:
                    raise ADBError('observer_disconnected', 'The connected observer was lost before input')
            return super()._foreground_check(serial, record, action, timings)
        try:
            actual = self.observer.state(serial, timings, force=True)
        except ObserverUnavailable as error:
            raise ADBError('observer_disconnected', str(error)) from error
        current = {'ok': True, 'package': actual.get('packageName'), 'width': actual.get('width'),
                   'height': actual.get('height'), 'native_state': actual}
        if not same_surface(record['payload'], current):
            raise ADBError('page_state_changed', 'The foreground/window or device ownership changed')
        return record['payload']['foreground']

    @staticmethod
    def _target(action, args, observation):
        if args.get('target_id'):
            return next((t for t in observation['targets'] if t['id'] == args['target_id']), None)
        if action == 'type_text':
            candidates = [t for t in observation['targets'] if t.get('editable') and t['bounds'][1] < observation['height'] * .35]
        elif action == 'tap':
            x, y = args.get('x', -1), args.get('y', -1)
            candidates = [t for t in observation['targets'] if t['bounds'][0] <= x < t['bounds'][2]
                          and t['bounds'][1] <= y < t['bounds'][3] and t.get('clickable')]
            if candidates:
                area = lambda t: (t['bounds'][2] - t['bounds'][0]) * (t['bounds'][3] - t['bounds'][1])
                minimum = min(map(area, candidates))
                candidates = [t for t in candidates if area(t) == minimum]
        else:
            return None
        return candidates[0] if len(candidates) == 1 else None

    def execute(self, task_id, serial, proposal, observation, owner='AGENT'):
        selected = self._select_serial(serial)
        action = proposal.get('action', proposal.get('type'))
        if not observation.get('native_state') or action in {'open_app', 'open_link', 'wait'}:
            result = super().execute(task_id, selected, proposal, observation, owner)
        else:
            result = self._execute_native(task_id, selected, proposal, observation, owner)
        if action == 'tap' and result.get('sent'):
            self._evidence_not_before[selected] = time.monotonic() + 1.0
        return result

    def _execute_native(self, task_id, serial, proposal, observation, owner):
        started, timings = time.monotonic(), []
        result = {'ok': False, 'sent': False, 'system_accepted': False, 'effect_verified': False,
                  'status': 'rejected', 'evidence_source': 'android_accessibility'}
        try:
            with self._lock(serial):
                self._owner_check(serial, owner, task_id)
                record = self._observation_check(task_id, serial, observation)
                action, args = self._validate_action(proposal, record['payload'])
                target = self._target(action, args, record['payload'])
                if action == 'tap' and not args.get('target_id') and record['payload'].get('screenshot_path'):
                    return self._execute_visual_tap(task_id, serial, proposal, record['payload'], args, owner)
                if action in {'tap', 'type_text'} and target is None:
                    raise ADBError('native_target_not_found', 'Current UI tree has no unique target; acquire visual evidence')
                if not record['payload'].get('input_allowed'):
                    raise ADBError('page_state_changed', 'Current page state is not stable')
                state = self.observer.state(serial, timings, force=True)
                current = {'ok': True, 'package': state.get('packageName'), 'width': state.get('width'),
                           'height': state.get('height'), 'native_state': state, 'targets': targets_for_state(state)}
                if not same_surface(record['payload'], current):
                    raise ADBError('page_state_changed', 'The foreground/window or device ownership changed')
                if target:
                    target = resolve_target(target, current)
                    if target is None:
                        raise ADBError('target_changed', 'The target region changed or is ambiguous')
                    if target_obscured(current, target):
                        raise ADBError('target_obscured', 'A higher window covers this target region')
                request_id = str(proposal.get('request_id') or uuid.uuid4().hex)
                replay_key = (str(task_id), serial, request_id)
                if replay_key in self._sent_ids:
                    raise ADBError('action_already_sent', 'Action ID was already dispatched; do not replay')
                self._owner_check(serial, owner, task_id)
                self._age_check(record)
                record['consumed'] = True
                self._sent_ids[replay_key] = time.monotonic()
                if len(self._sent_ids) > 8192:
                    self._sent_ids.pop(next(iter(self._sent_ids)))
                payload = {'action': action, 'request_id': request_id, 'observer_epoch': state['observerEpoch'],
                           'state_version': state['stateVersion'], 'expected_package': state['packageName'],
                           'expected_window_id': state.get('windowId'), 'width': state['width'], 'height': state['height'],
                           'intent': args.get('native_intent') or ('TYPE_SEARCH' if action == 'type_text' else 'SCROLL' if action == 'swipe' else 'NAVIGATE'),
                           'text': args.get('text', ''), 'target': target.get('native_target') if target else None,
                           'direction': 'DOWN' if args.get('y1', 1) > args.get('y2', 0) else 'UP'}
                # Any loss of the shell response after this point is uncertain.
                result['sent'] = True
                reply = self.observer.request(serial, 'execute', payload, timings, mutating=True)
                result.update(reply)
                result['status'] = 'accepted' if reply.get('ok') else 'uncertain' if reply.get('sent') else 'rejected'
        except (ADBError, ObserverUnavailable, OSError, ValueError) as error:
            result.update(error=getattr(error, 'code', 'native_bridge_error'), detail=str(error),
                          status='uncertain' if result['sent'] else 'rejected')
        result.update(duration_ms=(time.monotonic() - started) * 1000, timings=timings,
                      adb_ms=sum(t.get('adb_ms', 0) for t in timings))
        return result

    def _execute_visual_tap(self, task_id, serial, proposal, observation, args, owner):
        """Canvas fallback: reacquire pixels, compare the target, then use one guarded input.

        A new popup/tree, changed target pixels, missing source image, or an
        ownership change rejects the proposal before input. Never retry a sent
        native action through this path.
        """
        fresh = self.observe_visual(task_id, serial, 'verify_visual_target_before_tap')
        if not same_surface(observation, fresh):
            raise ADBError('visual_target_changed', 'Page changed before a visual-only tap; reobserve without input')
        x, y = args['x'], args['y']
        box = (max(0, x - 80), max(0, y - 80), min(fresh['width'], x + 81), min(fresh['height'], y + 81))
        if not region_unchanged(observation, fresh, box):
            raise ADBError('visual_target_changed', 'Target pixels changed before input; use the new evidence')
        rebound = {**proposal, 'observation_id': fresh['observation_id']}
        # A visual popup can be absent from the accessibility tree. Honor the
        # verified physical point instead of activating an underlying node.
        rebound.pop('target_id', None)
        result = super().execute(task_id, serial, rebound, fresh, owner)
        result['evidence_source'] = 'fresh_visual_target_and_native_state'
        result['visual_target_verified_before_input'] = True
        return result
