"""Android ports for an immutable PC kernel. No ADB, CLI or remote host is used."""
from concurrent.futures import ThreadPoolExecutor
import copy
from datetime import datetime, timezone
import hashlib
import hmac
import importlib
import json
import os
import re
from pathlib import Path
import sys
import threading
import time
import uuid

_host = None
SCREEN_UNLOCK_WAIT_S = 20.0
# Failures of the connection itself, not of the model's answer. A refused key
# (401/403) or a malformed answer is never retried here.
TRANSIENT_TRANSPORT = re.compile(
    r'timeout|timed out|超时|HTTP (?:429|500|502|503|504)|Unable to resolve host|Failed to connect|'
    r'connection (?:reset|abort|closed)|unexpected end of stream|stream was reset|SSLException|SSLHandshake|'
    r'EOFException|SocketException|ConnectException|UnknownHost', re.I)
CANCELLED_REQUEST = re.compile(r'\bcancel(?:led|ed|lation)\b|请求已取消|任务已取消', re.I)
TRANSPORT_RETRY_MIN_MS = 7000
TRANSPORT_RETRY_FRESH_MS = 20000
RESEARCH_TRANSPORT_RETRIES = 1
EVIDENCE_RETENTION_DAYS = 14


class MobileBridgeError(RuntimeError):
    """Preserve actionable native errors without importing the kernel at bootstrap."""
    def __init__(self, message, error_kind=None):
        super().__init__(message)
        self.error_kind = error_kind


def _rpc(bridge, method, payload=None):
    answer = json.loads(str(bridge.request(method, json.dumps(payload or {}, ensure_ascii=False))))
    if method not in {'execute', 'add_selected_sku'} and answer.get('error') and not answer.get('ok', False):
        raise MobileBridgeError(answer.get('message') or answer['error'], answer.get('error_kind'))
    return answer


def _device_type(adb, targets_for_state):
    class AndroidDevice(adb.DeviceController):
        def __init__(self, data_dir, bridge):
            super().__init__(data_dir, adb_path='unavailable-on-device')
            self.bridge = bridge
            self.default_serial = 'android-local'

        def _command(self, *args, **kwargs):
            raise adb.ADBError('desktop_transport_disabled', 'This APK uses Android accessibility, never ADB')

        def devices(self):
            info = _rpc(self.bridge, 'info')
            if not info.get('accessibility'):
                setup = info.get('accessibility_setup') or {}
                if setup.get('registered') is False:
                    detail = '系统尚未识别 DealPilot 屏幕辅助，请检查 App 安装后重新打开无障碍设置。'
                elif setup.get('enabled'):
                    detail = '屏幕辅助已开启但服务尚未连接。请返回系统设置检查服务状态，再回到任务重试。'
                else:
                    detail = '屏幕辅助未开启。请打开“屏幕辅助”，在系统“已下载的应用”中启用 DealPilot 手机端屏幕辅助，再重试原任务。'
                raise adb.ADBError('accessibility_not_connected', detail)
            return [{'serial': self.default_serial, 'state': 'device', 'transport': 'android_accessibility',
                     'model': info.get('device_model', 'Android')}]

        def observer_status(self):
            return {'available': bool(_rpc(self.bridge, 'info').get('accessibility')),
                    'transport': 'on_device', 'desktop_required': False}

        def set_owner(self, serial, owner, task_id=None):
            result = super().set_owner(serial, owner, task_id)
            _rpc(self.bridge, 'owner', {'owner': owner, 'task_id': task_id})
            return result

        def show_task(self, task_id):
            """Open DealPilot's page for this task (same as the card's 查看比价 button)."""
            return bool(_rpc(self.bridge, 'show_task', {'task_id': str(task_id)}).get('ok'))

        def _observe_native(self, path):
            """Android shares three attempts across screenshot and layout failures.

            Do not wrap that budget in another retry loop. A locked screen is
            returned immediately for the user's unlock handoff.
            """
            return json.loads(str(self.bridge.request('observe', json.dumps({'path': str(path)}))))

        def observe(self, task_id, serial, tree=False, surface='unknown', *, guided=None, picture=False, expected=None,
                    readonly_offer_handoff=None):
            serial = self._select_serial(serial)
            with self._lock(serial):
                directory = self._task_dir(task_id)
                observation_id = uuid.uuid4().hex
                path = directory / ('screen-' + observation_id + '.png')
                if guided:
                    response = json.loads(str(self.bridge.request('guided_picture' if picture else 'guided_state',
                        json.dumps({'platform':guided, 'task_id':str(task_id), 'path':str(path), 'surface':surface, 'observation_id':observation_id,
                                    'expected':expected if picture else None,
                                    'readonly_offer_handoff':readonly_offer_handoff if picture and surface=='offer_readonly' else None}))))
                else:
                    response = self._observe_native(path)
                if not response.get('ok'):
                    return {'ok': False, 'task_id': str(task_id), 'serial': serial, 'error': response.get('error'),
                            'detail': response.get('message') or response.get('error') or 'observe_failed',
                            'capture_diagnostics': response.get('capture_diagnostics'), 'desktop_required': False}
                state = response['state']
                targets = targets_for_state(state)
                foreground = {'package': state['packageName'], 'activity': state.get('cartActivityClass'),
                              'window': '%s:%s' % (state['observerEpoch'], state.get('windowId')),
                              'window_id': '%s:%s' % (state['observerEpoch'], state.get('windowId'))}
                observation = {'ok': True, 'task_id': str(task_id), 'serial': serial,
                    'observation_id': observation_id, 'captured_at': adb._utc_now(),
                    'captured_at_ms': int(time.time() * 1000), 'width': state['width'], 'height': state['height'],
                    'package': state['packageName'], 'surface': surface, 'targets': targets,
                    'text': '\n'.join(t['text'] for t in targets if t.get('text')),
                    'native_state': state, 'foreground': foreground,
                    'capture_diagnostics': response.get('capture_diagnostics'),
                    'input_allowed': bool(state.get('screenReady') and response.get('consistent')),
                    'capture_consistency': {
                        'status': 'stable' if response.get('consistent') else
                                  'window_changed' if response.get('window_consistent') is False else 'layout_moving',
                        'attempt_count': response.get('capture_attempts', 1),
                        'layout_stable': response.get('layout_stable')},
                    'screenshot_path': str(path), 'screenshot_url': '/artifacts/%s/%s' % (task_id, path.name),
                    'tree': {'requested': True, 'status': 'ok', 'truncated': bool(state.get('truncated'))},
                    'evidence_source': 'android_accessibility_and_screenshot', 'visual_status': 'CAPTURED',
                    'timings': [], 'desktop_required': False}
                if (guided and picture and isinstance(expected, dict) and expected
                        and response.get('consistent') is True and response.get('window_consistent') is True
                        and response.get('layout_stable') is True):
                    # Native guided_picture already checked AGENT/task ownership,
                    # the complete expected content, and both capture surfaces.
                    from guided_user_cart import native_capture_receipt
                    observation['guided_capture_receipt'] = native_capture_receipt(
                        task_id, guided, expected, observation_id)
                    if surface=='offer_readonly' and re.fullmatch(r'[a-f0-9]{32}',readonly_offer_handoff or ''):
                        observation['readonly_offer_handoff']=readonly_offer_handoff
                if guided and (surface == 'search' or surface == 'add_selected' and picture):
                    (directory / (('search-' if surface == 'search' else 'selection-') + observation_id + '.json')).write_text(
                        json.dumps(observation, ensure_ascii=False), encoding='utf-8')
                if guided and surface in {'detail', 'read_offers', 'picture_offers'} and not picture:
                    # Keep two bounded local snapshots so a rejected offer capture
                    # can be replayed against the real controls, even without an image.
                    current = directory / 'state-read_offers-current.json'
                    if current.is_file():
                        current.replace(directory / 'state-read_offers-previous.json')
                    current.write_text(json.dumps(state, ensure_ascii=False), encoding='utf-8')
                with self._guard:
                    if guided:
                        observation['guided_platform'] = guided
                    if guided and not picture:
                        observation.pop('screenshot_path')
                        observation.pop('screenshot_url')
                        observation.update(evidence_source='android_accessibility', visual_status='NOT_REQUESTED')
                    self._latest[serial] = {'payload': copy.deepcopy(observation),
                                           'monotonic': time.monotonic(), 'consumed': False}
                return observation

        def observe_visual(self, task_id, serial, surface='unknown'):
            return self.observe(task_id, serial, surface=surface)

        def ensure_visual(self, task_id, serial, observation):
            return observation if observation.get('screenshot_path') else self.observe(task_id, serial)

        def _foreground_check(self, serial, record, action, timings, *, window_only=False):
            started = time.monotonic()
            state = (_rpc(self.bridge, 'state', {'window_only': True}) if window_only else
                     _rpc(self.bridge, 'guided_state', {'platform': record['payload']['guided_platform']})
                     if record['payload'].get('guided_platform') else _rpc(self.bridge, 'state'))['state']
            timings.append({'stage': 'foreground_check', 'window_only': window_only,
                            'duration_ms': round((time.monotonic() - started) * 1000, 3)})
            expected = record['payload']['native_state']
            if (state.get('observerEpoch'), state.get('windowId'), state.get('packageName'),
                    state.get('width'), state.get('height')) != (
                    expected.get('observerEpoch'), expected.get('windowId'), expected.get('packageName'),
                    expected.get('width'), expected.get('height')):
                raise adb.ADBError('page_state_changed', 'Foreground/window changed before dispatch')
            if not state.get('screenReady'):
                raise adb.ADBError('screen_not_ready', 'Unlock the phone before continuing')
            return state

        def execute(self, task_id, serial, proposal, observation, owner='AGENT'):
            return self._execute(task_id, serial, proposal, observation, owner)

        def add_selected_sku(self, task_id, serial, proposal, observation, handoff):
            return self._execute(task_id, serial, proposal, observation, 'AGENT', handoff)

        def bind_selected_sku(self, task_id, serial, observation, handoff, candidate):
            serial = self._select_serial(serial)
            with self._lock(serial):
                self._owner_check(serial, 'AGENT', task_id)
                record = self._observation_check(task_id, serial, observation)
                saved = record['payload']
                if (saved.get('surface') != 'add_selected' or not re.fullmatch(r'[a-f0-9]{32}', handoff or '')
                        or candidate.get('frame_ref') != saved.get('observation_id')
                        or not Path(saved.get('screenshot_path') or '').is_file()):
                    raise adb.ADBError('selection_image_mismatch', '图片定位不属于当前规格交接')
                response = _rpc(self.bridge, 'bind_selected_sku', {'task_id': str(task_id), 'handoff': handoff,
                    'frame_ref': saved['observation_id'], 'platform': saved['guided_platform'],
                    'expected': saved['native_state'], 'candidate': candidate})
                bound = response.get('selectedSkuAdd')
                if not isinstance(bound, dict) or not bound.get('visual') or not bound.get('modelLocated'):
                    raise adb.ADBError('selection_image_mismatch', '手机未绑定本次图片定位')
                saved['native_state']['selectedSkuAdd'] = bound
                saved['native_state']['selectedSkuModelHandoff'] = handoff
                return copy.deepcopy(saved)

        def _guided_tap(self, task_id, proposal, observation, handoff):
            import guided_pages as pages
            intent = proposal.get('native_intent')
            if intent=='SCROLL_OFFER_READONLY':
                # One swipe inside the offer region of the latest read-only capture
                # (0.6.1 JD popup with 2 native nodes). Android re-checks the capture
                # marker, the region and commerce controls at the start point.
                bound=proposal.get('readonly_offer') or {}
                box=bound.get('bounds')
                if (proposal.get('type')!='swipe' or observation.get('surface')!='offer_readonly'
                        or not observation.get('guided_capture_receipt')
                        or not observation.get('readonly_offer_handoff')
                        or bound.get('handoff_id')!=observation['readonly_offer_handoff']
                        or bound.get('frame_ref')!=observation.get('observation_id')
                        or bound.get('purpose')!='SCROLL_CONTENT'
                        or not isinstance(box,list) or len(box)!=4 or not all(type(v) is int for v in box)):
                    raise adb.ADBError('readonly_offer_binding_invalid','只读滑动不属于当前截图交接')
                l,t,r,b=box
                if (not (0<=l<r<=observation['width'] and 0<t<b<=observation['height'])
                        or proposal.get('x1')!=proposal.get('x2') or not l<=proposal.get('x1',-1)<=r
                        or not t<=proposal.get('y2',-1)<proposal.get('y1',-1)<=b):
                    raise adb.ADBError('readonly_offer_binding_invalid','只读滑动超出优惠区域')
                return self._validate_action(proposal,{**observation,'targets':[]})
            if intent=='BROWSE_OFFER_READONLY':
                bound=proposal.get('readonly_offer') or {}
                box=bound.get('bounds');context_box=bound.get('context_bounds')
                valid_box=lambda b:isinstance(b,list) and len(b)==4 and all(type(v) is int for v in b)
                if (proposal.get('type')!='tap' or observation.get('surface')!='offer_readonly'
                        or not observation.get('guided_capture_receipt')
                        or not observation.get('readonly_offer_handoff')
                        or bound.get('handoff_id')!=observation['readonly_offer_handoff']
                        or bound.get('frame_ref')!=observation.get('observation_id')
                        or bound.get('purpose') not in {'OPEN_OFFERS','EXPAND_DETAILS','SWITCH_SECTION','CLOSE_VIEW'}
                        or not Path(observation.get('screenshot_path') or '').is_file()
                        or not valid_box(box) or not valid_box(context_box)):
                    raise adb.ADBError('readonly_offer_binding_invalid','只读优惠操作不属于当前截图交接')
                l,t,r,b=box;cl,ct,cr,cb=context_box
                if (not (0<=cl<=l<r<=cr<=observation['width'] and 0<=ct<=t<b<=cb<=observation['height'])
                        or (proposal.get('x'),proposal.get('y'))!=((l+r)//2,(t+b)//2)):
                    raise adb.ADBError('readonly_offer_binding_invalid','只读优惠控件位置已变化')
                return self._validate_action(proposal,observation)
            if proposal.get('visual_cart_offer_entry'):
                from guided_offer_surface import cart_entry
                # Use the same bounded OCR pass as both native proofs. A second
                # renderer or a text correction here could bind a different box.
                rows = _rpc(self.bridge, 'cart_offer_ocr', {'path': observation.get('screenshot_path'),
                            'package': observation.get('package')})
                if rows.get('width')!=observation['width'] or rows.get('height')!=observation['height']:
                    raise adb.ADBError('cart_offer_image_mismatch', '购物车优惠入口图片尺寸已变化')
                expected = cart_entry(observation, rows.get('records', []))
                if (not expected or proposal.get('target_id') or
                        any(proposal.get(k) != v for k,v in expected.items())):
                    raise adb.ADBError('cart_offer_image_mismatch', '购物车优惠入口已变化')
                return self._validate_action(proposal, {**observation,'targets':[]})
            if intent == 'CLOSE_CART_RECEIPT':
                from guided_selected_action import receipt_close
                expected = receipt_close(observation)
                if not expected or any(proposal.get(k) != v for k,v in expected.items()):
                    raise adb.ADBError('receipt_image_mismatch', '加购成功提示已变化')
                return self._validate_action(proposal, {**observation,'targets':[]})
            if (proposal.get('visual_offer_ref') == observation.get('observation_id')
                    and intent in {'SCROLL_OFFER_CONTENT','CLOSE_OFFER_VIEW','OPEN_OFFER_SECTION'}):
                # The original native tree can be behind an opaque drawer.
                # Native execution separately checks the saved frame, viewer bounds
                # and the closed set of read-only controls before dispatch.
                return self._validate_action(proposal, {**observation,'targets':[]})
            if intent == 'ADD_SELECTED_SKU':
                from dealpilot_algorithm.guided_contract import execution_contract
                authorized = {f'{task_id}:{side}:ADD_SELECTED_SKU:{handoff}{suffix}'
                    for side in ('SOURCE', 'TARGET') for suffix in [''] + [':' + str(n) for n in range(1, execution_contract()['retry']['max_attempts'] + 1)]
                    + [f':step{step}:{attempt}' for step in range(1, 5) for attempt in range(1, 4)]}
                selection = pages.selected_sku(observation)
                request_identity=proposal.get('request_id') or ''
                if ':retry:' in request_identity:
                    base,scope=request_identity.rsplit(':retry:',1)
                    if re.fullmatch(r'[a-f0-9]{32}',scope):request_identity=base
                if (not handoff or not re.fullmatch(r'[a-f0-9]{32}', handoff) or not selection
                        or observation['surface'] != 'add_selected' or not Path(observation.get('screenshot_path') or '').is_file()
                        or request_identity not in authorized):
                    raise adb.ADBError('selected_sku_not_authorized', '需要本次规格交接和截图')
                node, spec, quantity = selection
                extra = {'selected_sku_authorized': True, 'selected_sku_handoff': handoff, 'selected_sku_frame': observation['observation_id'],
                         'selected_spec': spec, 'selected_quantity': quantity,
                         'selected_sku_visual': bool(observation['native_state']['selectedSkuAdd'].get('visual'))}
            elif intent == 'OPEN_CART' and proposal.get('guided'):
                node = pages.cart_entry(observation)
                if not node or not node.get('clickable') or not pages.is_cart_button(node):
                    return self._validate_action(proposal, observation)
                extra = {'bound_cart_only': True}
            else:
                return self._validate_action(proposal, observation)
            platform = observation.get('guided_platform')
            if (proposal.get('type') != 'tap' or not platform or proposal.get('platform') != platform
                    or observation['package'] not in adb.PLATFORM_PACKAGES.get(platform, ())
                    or proposal.get('target_id') != node['id']):
                raise adb.ADBError('guided_target_changed', '交接控件已改变')
            x, y = self._point(*node['center'], observation['width'], observation['height'])
            others = [n for n in observation['targets'] if n['id'] != node['id'] and n.get('clickable')
                      and n['bounds'][0] <= x < n['bounds'][2] and n['bounds'][1] <= y < n['bounds'][3]]
            if intent == 'OPEN_CART':
                # Fixed cart chrome can overlap a background social-proof label.
                # This exemption applies only after binding an exact cart control;
                # mixed labels containing purchase/payment/claim text still block.
                popularity = re.compile(r'(?:超|已有)?\d+(?:\.\d+)?[万千亿]?\+?人(?:已)?加购[>›]?')
                others = [n for n in others if not popularity.fullmatch(re.sub(r'[,，\s]', '', str(n.get('text') or '')))]
            self._business_check('tap', {}, others)
            return 'tap', {'guided': True, 'platform': platform, 'native_intent': intent, 'target_id': node['id'],
                           'target_text': pages.label(node), 'x': x, 'y': y, **extra}

        def _execute(self, task_id, serial, proposal, observation, owner, handoff=None):
            started = time.monotonic()
            timings = []
            result = {'ok': False, 'status': 'rejected', 'sent': False,
                      'system_accepted': False, 'effect_verified': False}
            dispatching = False
            try:
                serial = self._select_serial(serial)
                with self._lock(serial):
                    self._owner_check(serial, owner, task_id)
                    record = self._observation_check(task_id, serial, observation)
                    observation = record['payload']
                    action, args = self._guided_tap(task_id, proposal, observation, handoff)
                    if args.get('native_intent') == 'ADD_SELECTED_SKU' and not handoff:
                        raise adb.ADBError('selected_sku_not_authorized', '请通过当前规格交接操作')
                    request_id = str(proposal.get('request_id') or uuid.uuid4().hex)
                    key = (str(task_id), serial, request_id)
                    if key in self._sent_ids:
                        raise adb.ADBError('action_already_sent', 'Observe again; never replay a dispatched action')
                    result.update(action=action, serial=serial, observation_id=observation['observation_id'])
                    if action == 'wait':
                        time.sleep(args['duration_ms'] / 1000.0)
                        result.update(ok=True, status='accepted', system_accepted=True, effect_verified=True)
                    else:
                        if not observation.get('input_allowed'):
                            raise adb.ADBError('observation_foreground_unverified', 'Observe a stable unlocked screen first')
                        # Search only needs window identity here. Android still
                        # binds a fresh full page and target immediately before
                        # dispatch; no offer/cart/capture inherits this shortcut.
                        search_control = (action, args.get('native_intent')) in {
                            ('tap', 'OPEN_SEARCH'), ('type_text', 'TYPE_SEARCH'), ('tap', 'SUBMIT_SEARCH')}
                        search_launch = action == 'open_app' and args.get('search_home') is True
                        search_check = (observation.get('surface') == 'search' and
                                        observation.get('guided_platform') and args.get('guided') is True and
                                        (search_control or search_launch))
                        args['search_dispatch'] = bool(search_check)
                        self._foreground_check(serial, record, action, timings, window_only=bool(search_check))
                        self._owner_check(serial, owner, task_id)
                        # Mark before calling Android: an interrupted bridge response
                        # must never cause a possibly delivered gesture to be replayed.
                        record['consumed'] = True
                        self._sent_ids[key] = time.monotonic()
                        if len(self._sent_ids) > 8192:
                            self._sent_ids.pop(next(iter(self._sent_ids)))
                        target = None
                        if args.get('target_id'):
                            target = next((t.get('native_target') for t in observation['targets']
                                           if t['id'] == args['target_id']), None)
                        if action == 'type_text':
                            editors = [t for t in observation['targets'] if t.get('editable')]
                            focused = [t for t in editors if (t.get('native_target') or {}).get('focused')]
                            if len(focused or editors) == 1:
                                target = (focused or editors)[0].get('native_target')
                        dispatching = True
                        method = 'add_selected_sku' if handoff and args.get('native_intent') == 'ADD_SELECTED_SKU' else 'execute'
                        response = _rpc(self.bridge, method, {'task_id': str(task_id),
                            'request_id': request_id, 'action': action, 'args': args,
                            'expected': observation['native_state'], 'target': target})
                        result.update(response)
                        if response.get('message') and not response.get('detail'):
                            result['detail'] = str(response['message'])[:400]
                        if 'sent' not in response:
                            result['sent'] = None
                        result.update(status='accepted' if response.get('ok') else 'uncertain' if result.get('sent') is not False else 'rejected',
                                      effect_verified=False)
            except adb.ADBError as error:
                result.update(error=error.code, detail=error.detail)
            except Exception as error:
                if dispatching:
                    # Native request IDs are also deduplicated. Only a fresh observation
                    # can recover from a missing Android receipt.
                    result.update(status='uncertain', error='android_receipt_unavailable',
                                  detail=str(error)[:400], error_type=type(error).__name__, sent=None)
                else:
                    # Failed before anything reached Android: nothing was sent.
                    result.update(status='rejected', error='android_precheck_failed',
                                  detail=str(error)[:200], sent=False)
            result['duration_ms'] = round((time.monotonic() - started) * 1000, 3)
            result['timings'] = timings
            result['adb_ms'] = 0
            return result
    return AndroidDevice


class AndroidTextReader:
    def __init__(self, bridge):
        self.bridge, self.cache, self.image_cache = bridge, {}, {}
        self.cart_offer_cache = {}

    def read(self, observation):
        path = observation.get('screenshot_path')
        if not path:
            return None
        oid = observation['observation_id']
        if oid in self.cache:
            return {**self.cache[oid], 'cache_hit': True}
        started = time.monotonic()
        try:
            image_sha = hashlib.sha256(Path(path).read_bytes()).hexdigest()
            if image_sha in self.image_cache:
                result = {**self.image_cache[image_sha], 'observation_id': oid, 'cache_hit': True,
                          'duration_ms': round((time.monotonic() - started) * 1000, 2)}
                self.cache[oid] = result
                while len(self.cache) > 16:
                    self.cache.pop(next(iter(self.cache)))
                self._persist(path, oid, result)
                return result
            result = _rpc(self.bridge, 'ocr', {'path': path})
            engine = result.get('engine') or 'android_mlkit_chinese'
            result.update(engine=engine, engine_version='16.0.1' if engine == 'android_mlkit_chinese' else 'v6_tiny',
                          observation_id=oid,
                          image_sha256=image_sha, cache_hit=False,
                          duration_ms=round((time.monotonic() - started) * 1000, 2))
            self.cache[oid] = result
            self.image_cache[image_sha] = result
            while len(self.image_cache) > 16:
                self.image_cache.pop(next(iter(self.image_cache)))
            while len(self.cache) > 16:
                self.cache.pop(next(iter(self.cache)))
            self._persist(path, oid, result)
            return result
        except Exception as error:
            result = {'ok': False, 'records': [], 'error': type(error).__name__, 'detail': str(error)[:400],
                      'observation_id': oid, 'duration_ms': round((time.monotonic() - started) * 1000, 2)}
            self._persist(path, oid, result)
            return result

    @staticmethod
    def _persist(path, oid, result):
        if re.fullmatch(r'[a-f0-9]{32}', oid):
            target = Path(path).with_name('ocr-' + oid + '.json')
            target.write_text(json.dumps(result, ensure_ascii=False))

    def read_crop(self, frame, bounds):
        """OCR a saved row crop and map its evidence back to original image pixels."""
        from PIL import Image
        from guided_offer_surface import inside
        from guided_offer_regions import valid_records
        if not inside(bounds,[0,0,frame['width'],frame['height']]):
            return []
        l,t,r,b=bounds
        ref=hashlib.sha256((frame['observation_id']+':'+str(bounds)+':2x').encode()).hexdigest()[:32]
        path=Path(frame['screenshot_path']).with_name('crop-'+ref+'.png')
        if not path.is_file():
            with Image.open(frame['screenshot_path']) as source:
                source.crop(bounds).resize(((r-l)*2,(b-t)*2),Image.Resampling.LANCZOS).save(path)
        path.with_suffix('.json').write_text(json.dumps({'source_frame_ref': frame['observation_id'],
                                                       'crop_ref': ref, 'bounds': bounds}))
        response=self.read({'screenshot_path':str(path),'observation_id':ref}) or {}
        return [{**row,'bounds':[l+round(row['bounds'][0]/2),t+round(row['bounds'][1]/2),
                                l+round(row['bounds'][2]/2),t+round(row['bounds'][3]/2)],
                 'crop_ref':ref,'source_frame_ref':frame['observation_id']} for row in valid_records(response.get('records',[]))]

    def read_cart_offer(self, frame):
        """Refine only navigation controls in this saved cart image, never quote values."""
        path,ref=frame.get('screenshot_path'),frame.get('observation_id')
        if not path or not ref:
            return None
        try:
            image_sha=hashlib.sha256(Path(path).read_bytes()).hexdigest()
            key=(ref,image_sha,frame.get('package'),frame.get('width'),frame.get('height'))
            if key in self.cart_offer_cache:
                return copy.deepcopy(self.cart_offer_cache[key])
            result=_rpc(self.bridge,'cart_offer_ocr',{'path':path,'package':frame.get('package')})
            if (not result.get('ok') or result.get('width')!=frame['width']
                    or result.get('height')!=frame['height'] or not isinstance(result.get('records'),list)):
                return None
            result={**result,'source_frame_ref':ref,'image_sha256':image_sha,'engine':result.get('engine') or 'ppocr_v6_tiny',
                    'purpose':'cart_offer_navigation_only'}
            self.cart_offer_cache[key]=copy.deepcopy(result)
            while len(self.cart_offer_cache)>8:
                self.cart_offer_cache.pop(next(iter(self.cart_offer_cache)))
            if re.fullmatch(r'[a-f0-9]{32}',ref):
                Path(path).with_name('ocr-cart-offer-'+ref+'.json').write_text(json.dumps(result,ensure_ascii=False))
            return result
        except Exception as error:
            return {'source_frame_ref':ref,'records':[],
                    'footer_ocr':{'used':False,'reason':'cart_offer_ocr_failed','error':type(error).__name__}}

    def close(self):
        self.cache.clear()
        self.cart_offer_cache.clear()


def _research_response(outer, *, allow_uncited=False):
    """Read actual Ark Responses search receipts, never URLs invented in prose."""
    from urllib.parse import urlsplit
    if outer.get('status') != 'completed':
        raise RuntimeError('联网核验输出未完成，未采用不完整结果')
    output = outer.get('output') or []
    searches = [item for item in output if isinstance(item, dict) and item.get('type') == 'web_search_call']
    if not searches or any(item.get('status') != 'completed' for item in searches):
        raise RuntimeError('豆包尚未完成火山 web_search，未把模型回答当作联网结果')
    sources, seen, content = [], set(), []
    for item in output:
        if not isinstance(item, dict) or item.get('type') != 'message' or item.get('role') != 'assistant':
            continue
        for part in item.get('content') or []:
            if not isinstance(part, dict) or part.get('type') != 'output_text':
                continue
            if isinstance(part.get('text'), str) and part['text'].strip():
                content.append(part['text'])
            for annotation in part.get('annotations') or []:
                if not isinstance(annotation, dict) or annotation.get('type') != 'url_citation':
                    continue
                url = annotation.get('url')
                try:
                    parsed = urlsplit(url) if isinstance(url, str) else None
                    valid = parsed and parsed.scheme in {'http', 'https'} and parsed.hostname and not parsed.username
                except ValueError:
                    valid = False
                if valid and url not in seen:
                    sources.append({'url': url, 'title': annotation.get('title') or '', 'index': len(sources) + 1})
                    seen.add(url)
    if not content:
        raise RuntimeError('联网核验没有返回可读取的需求结果')
    if not sources and not allow_uncited:
        raise RuntimeError('火山联网未返回可核验的引用来源，尚不能确认当前型号')
    return '\n'.join(content), sources


PAST_PURCHASE = re.compile(r'上次|上回|之前|以前|原来|同款|一样的|回购|复购|再买|再来|还买|老样子|常买')
SEARCH_TERM_RULES = ('按最新补充修订需求；历史购买仅参考，不得覆盖本次需求。product_goal简述用户购买意图，不把搜索推断的型号当已选；'
                     'search_query为站内搜索词，保留明确品牌、型号、规格，去掉口语。平台仅按用户明确指定：'
                     '淘宝/天猫为TAOBAO_FAMILY，京东为JD，否则UNKNOWN。'
                     'missing_product仅在完全看不出要买什么时为true。只输出JSON。')
SEARCH_TERM_WEB = ('先调用一次联网搜索，按用户已给的商品和限制核实搜索方向；未提供的预算、颜色等保持未知，不再追问。'
                   '用户已明确型号时保留该型号，不擅自替换。需求要“最新/新款/今年”且没有指定型号时，确认当前在售型号后作搜索词。'
                   '不要把检索中推断的具体规格、型号说成用户已选。')
SEARCH_TERM_SCHEMA = {'type': 'object', 'additionalProperties': False,
                      'required': ['product_goal', 'search_query', 'source_platform', 'missing_product'],
                      'properties': {'product_goal': {'type': 'string', 'minLength': 1, 'maxLength': 100},
                                     'search_query': {'type': 'string', 'minLength': 1, 'maxLength': 60},
                                     'source_platform': {'type': 'string', 'enum': ['TAOBAO_FAMILY', 'JD', 'UNKNOWN']},
                                     'missing_product': {'type': 'boolean'}}}

# A screenshot shows price, shop and promotion text; none of that belongs in a search term.
SEARCH_TERM_PHOTO = '附图是用户想买的商品：从图中认出品牌、型号和规格，文字需求优先；不写价格、店铺和促销词。'
SEARCH_TERM_IMAGES = 8
SEARCH_TERM_IMAGE_SIDE = 1024


def _search_term_images(images, directory, request_id):
    """Send small JPEG copies: a phone photo is several MB and only the product matters.

    The user's originals stay untouched; copies live beside the task's other
    evidence (the native bridge only sends files from the app's own storage).
    """
    if not images:
        return []
    from PIL import Image, ImageOps
    from agents import EngineError
    directory.mkdir(parents=True, exist_ok=True)
    sent = []
    for index, original in enumerate(images):
        source = Path(original)
        if not source.is_file():
            raise EngineError('输入图像文件不存在')
        target = directory / ('search-term-%s-%d.jpg' % (request_id, index))
        try:
            with Image.open(source) as image:
                image = ImageOps.exif_transpose(image).convert('RGB')
                image.thumbnail((SEARCH_TERM_IMAGE_SIDE, SEARCH_TERM_IMAGE_SIDE))
                image.save(target, 'JPEG', quality=85)
        except OSError as error:
            raise EngineError('商品图无法读取：' + source.name) from error
        sent.append(str(target))
    return sent


def _fill_search_goal(found, request):
    """A usable search term must not fail the step over a missing intent sentence.

    With the search tool attached Ark does not always honour the strict schema
    (prose or ``` prefixes were seen on 2026-11-25). When only product_goal is
    missing, blank or too long, the user's own words stand in for it; a bad
    search term, platform or extra field still fails validation. Returns True
    when the goal was filled in.
    """
    if not isinstance(found, dict):
        return False
    query = found.get('search_query')
    if not isinstance(query, str) or not query.strip():
        return False
    goal = found.get('product_goal')
    limit = SEARCH_TERM_SCHEMA['properties']['product_goal']['maxLength']
    if isinstance(goal, str) and goal.strip() and len(goal) <= limit:
        return False
    original = ' '.join(str(request.get('需求') or '').split())
    notes = [' '.join(note.split()) for note in request.get('补充') or []
             if isinstance(note, str) and note.strip()]
    # Keep the newest human correction before the length limit. Older words
    # remain labelled context, not a competing statement of the current goal.
    if notes:
        words = '最新补充：' + notes[-1]
        if len(notes) > 1:
            words += '；此前补充：' + '；'.join(reversed(notes[:-1]))
        if original:
            words += '；原需求：' + original
    else:
        words = original
    found['product_goal'] = ' '.join((words or query).split())[:limit]
    return True



class PrioritySlots:
    """The three concurrent Doubao calls, handed out by urgency rather than arrival.

    0.6.0: the cart-row read that supplies the other platform's search spec
    queued 27 s behind ~10 offer-screen reads. A waiting call is admitted only
    when no more urgent call (lower number) is waiting: 0 holds the phone or
    the next search, 1 is ordinary, 2 is background offer work.
    """

    def __init__(self, count):
        self._free, self._condition, self._waiting = count, threading.Condition(), {}

    def acquire(self, blocking=True, timeout=None, priority=1):
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._condition:
            self._waiting[priority] = self._waiting.get(priority, 0) + 1
            try:
                while not (self._free > 0 and not any(count for level, count in self._waiting.items()
                                                       if level < priority)):
                    remaining = None if deadline is None else deadline - time.monotonic()
                    if not blocking or remaining is not None and remaining <= 0:
                        return False
                    self._condition.wait(remaining)
                self._free -= 1
                return True
            finally:
                self._waiting[priority] -= 1
                self._condition.notify_all()

    def release(self):
        with self._condition:
            self._free += 1
            self._condition.notify_all()


def role_priority(role, subtask=None):
    if role == 'demand' or role == 'page_info' and subtask in {'CART_FACTS', 'READONLY_OFFER_BROWSE'}:
        return 0
    if role in {'offer_reader', 'offer_interpreter'} or role == 'page_info' and subtask == 'READ_OFFERS':
        return 2
    return 1

def _first_json_object(text):
    """With a search tool attached, Ark may prefix stray text to the JSON; read the object."""
    text = str(text or '')
    decoder = json.JSONDecoder()
    for index, char in enumerate(text):
        if char == '{':
            try:
                value, _ = decoder.raw_decode(text[index:])
            except ValueError:
                continue
            if isinstance(value, dict):
                return value
    return None


def _keep_cited(answer, sources, input_refs):
    """Drop evidence refs the search did not actually return; a typed URL is not a source."""
    if not isinstance(answer, dict):
        return answer
    allowed = {s['url'] for s in sources} | set(input_refs)
    for obj in [answer] + list((answer.get('data') or {}).get('product_options') or []):
        if isinstance(obj, dict) and isinstance(obj.get('evidence_refs'), list):
            obj['evidence_refs'] = [r for r in obj['evidence_refs'] if r in allowed]
    return answer


def _map_search_refs(answer, sources):
    """Resolve only provider-issued citation indexes; never invent a URL."""
    if not isinstance(answer, dict):
        return answer
    by_index = {str(s['index']): s['url'] for s in sources if type(s.get('index')) is int and s.get('url')}
    for obj in [answer] + list((answer.get('data') or {}).get('product_options') or []):
        refs = []
        for ref in obj.get('evidence_refs') or []:
            match = re.fullmatch(r'\[?(?:ref[_ -]?)?(\d+)\]?', str(ref).strip(), re.I)
            refs.append(by_index.get(match.group(1), ref) if match else ref)
        obj['evidence_refs'] = list(dict.fromkeys(refs))
    return answer


def _visual_evidence_contract(input_data, schema):
    """Give the model short, explicit aliases for this request's evidence only."""
    data, contract = copy.deepcopy(input_data), copy.deepcopy(schema)
    import guided_cart_image
    guided_cart_image.contract(data, contract)
    if data.get('subtask') in {'DETAIL_OFFER_ENTRY', 'CANDIDATES_SCORED', 'CART_FACTS'}:
        # Replays of earlier requests need the same separation as new reads.
        for key in ('selected_candidate', 'chosen_candidate'):
            if isinstance(data.get(key), dict):
                data[key] = {k: v for k, v in data[key].items()
                             if k in {'title', 'shop', 'visible_attributes', 'attributes'}}
    refs = list(dict.fromkeys(data.get('input_refs') or []))
    aliases = {ref: ref for ref in refs}
    data['evidence_inputs'] = []
    for index, ref in enumerate(refs, 1):
        alias = '[ref_%d]' % index
        data['evidence_inputs'].append({'ref': ref, 'alias': alias})
        for value in (alias, 'ref_%d' % index, '[%d]' % index):
            aliases[value] = ref
        for observation in data.get('observations') or []:
            if observation.get('observation_id') == ref:
                for key in ('screenshot_url', 'screenshot_path'):
                    if observation.get(key):
                        aliases[observation[key]] = ref
    _constrain_evidence(contract, refs)
    return data, contract, aliases


def _constrain_evidence(schema, refs):
    """Evidence allowlists belong in the API contract, including nested offers."""
    for key, child in schema.get('properties', {}).items():
        if key == 'evidence_refs':
            # Role schemas share primitive dictionaries. Mutating one reference
            # field in place must not constrain ordinary labels or summaries.
            child=copy.deepcopy(child)
            schema['properties'][key]=child
            if refs:
                child['items'] = {'type': 'string', 'enum': list(refs)}
            else:
                child['maxItems'] = 0
        elif key in {'evidence_ref', 'frame_ref', 'before_ref'}:
            child=copy.deepcopy(child)
            schema['properties'][key]=child
            nullable=isinstance(child.get('type'),list) and 'null' in child['type']
            child['enum'] = (list(refs) or ['']) + ([None] if nullable else [])
        _constrain_evidence(child, refs)
    if 'items' in schema:
        _constrain_evidence(schema['items'], refs)
    for branch in schema.get('anyOf',[]):
        _constrain_evidence(branch,refs)


def _map_visual_evidence(answer, aliases):
    """Normalize declared aliases; unknown and historical references still fail."""
    if isinstance(answer, dict):
        for key, value in answer.items():
            if key == 'evidence_refs' and isinstance(value, list):
                answer[key] = [aliases.get(ref, ref) if isinstance(ref, str) else ref for ref in value]
            elif key in {'evidence_ref', 'frame_ref', 'before_ref'} and isinstance(value, str):
                answer[key] = aliases.get(value, value)
            else:
                _map_visual_evidence(value, aliases)
    elif isinstance(answer, list):
        for item in answer:
            _map_visual_evidence(item, aliases)
    return answer


# Facts the image collection must record so the text-only result call can
# fill them. Only observable facts; result judgments stay with that call.
OBSERVABLE_FIELDS = ('page_loaded', 'landmarks', 'identity_bounds', 'footer_bounds', 'details', 'configuration',
                     'target_found', 'quantity', 'selected_count', 'selected_target_only', 'total_minor',
                     'condition_flags', 'offers', 'source_text', 'need_open_panel', 'panel_x',
                     'evidence_bounds', 'source_fragments', 'display_price')
COLLECT_POSITION_RULE = ('凡是记录位置，一律写成“名称：中心(x, y)，矩形[左, 上, 右, 下]”，均为原图像素整数；'
                         '看不清或无法确定位置时写“位置未知”，不要估算。')
# These read-only results come directly from the saved screenshot in one strict
# call. Their money, item rows and offer terms still require the downstream
# OCR/native/pixel checks; a schema-valid image answer alone does not verify a fact.
# Detail identity is read-only too: the guided flow takes its page type, title
# (matched against the native title when there is one), shop and specs, and no
# position from it becomes a tap. Replayed 2026-11-25 on real detail pages:
# 9.4 s -> 5.9 s, 11/12 -> 10/12 (a space-separated "天猫" badge, now handled by
# matches_title, and one missing shop). Actionable positions
# (LOCATE_SELECTED_ADD_ACTION) keep the collection step.
DIRECT_IMAGE_READS = {('page_info', 'CART_FACTS'), ('page_info', 'DETAIL_OFFER_ENTRY'), ('page_info', 'READ_OFFERS'),
                      ('page_info', 'READONLY_OFFER_BROWSE')}

STRUCTURE_POSITION_RULE = ('\n位置规则：坐标和矩形只能照抄已采集记录或本次输入（文字识别、原生控件）中写出的数值，'
                           '或取其中同一个矩形的中心；记录里没有位置的控件不要列入，可为空的位置填 null，矩形填空数组。')
POSITION_PAIRS = (('x', 'y'), ('x2', 'y2'), ('panel_x', 'panel_y'), ('target_x', 'target_y'))
RECT_FIELDS = ('identity_bounds', 'footer_bounds')
POSITION_TOLERANCE = 4
# Positions from earlier frames or proposals are not evidence for the current image.
HISTORICAL_INPUTS = {'collection_checklist', 'selected_candidate', 'chosen_candidate', 'facts', 'previous_action',
                     'navigation_feedback', 'previous_proposal', 'previous_page_for_reference_only',
                     'candidate_location_hint', 'output_to_repair'}
_POSITION_TUPLE = re.compile(r'[(\[（【]\s*(-?\d{1,5})\s*[,，]\s*(-?\d{1,5})'
                             r'(?:\s*[,，]\s*(-?\d{1,5})\s*[,，]\s*(-?\d{1,5}))?\s*[)\]）】]')


def _collection_checklist(schema):
    """What the image collector must look for, in words; never the field contract itself."""
    found, keys = [], set()
    def walk(node, key=''):
        if key in OBSERVABLE_FIELDS and node.get('description') and node['description'] not in found:
            found.append(node['description'])
        keys.add(key)
        for name, child in node.get('properties', {}).items():
            walk(child, name)
        if 'items' in node:
            walk(node['items'], key)
    walk(schema)
    if 'candidates' in keys:
        found.insert(0, '按屏幕从上到下的顺序，逐个记录真实商品卡片的标题原文、店铺、价格原文和卡片中心位置。')
    if 'action' in keys:
        found.insert(0, '记录与本次目标有关的可点击控件名称及位置，以及遮挡它们的弹窗。')
    return {'facts_to_record': found, 'position_format': COLLECT_POSITION_RULE}


def _position_anchors(text, input_data):
    """Points, rectangles and coordinate values that this request actually observed."""
    points, rects, values = [], [], set()
    for match in _POSITION_TUPLE.finditer(text or ''):
        numbers = [int(v) for v in match.groups() if v is not None]
        (rects if len(numbers) == 4 else points).append(numbers)
        values.update(numbers)
    def walk(node):
        if isinstance(node, dict):
            if type(node.get('x')) is int and type(node.get('y')) is int:
                points.append([node['x'], node['y']])
                values.update((node['x'], node['y']))
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            if len(node) == 4 and all(type(v) is int for v in node):
                rects.append(list(node))
                values.update(node)
            elif len(node) == 2 and all(type(v) is int for v in node):
                points.append(list(node))
                values.update(node)
            else:
                for value in node:
                    walk(value)
    walk({k: v for k, v in (input_data or {}).items() if k not in HISTORICAL_INPUTS})
    for left, top, right, bottom in rects:
        center = [(left + right) // 2, (top + bottom) // 2]
        points.append(center)
        values.update(center)
    return {'points': points, 'rects': rects, 'values': values}


def _point_observed(x, y, anchors, max_area):
    tolerance = POSITION_TOLERANCE
    if any(abs(x - px) <= tolerance and abs(y - py) <= tolerance for px, py in anchors['points']):
        return True
    return any(left <= x <= right and top <= y <= bottom and (right - left) * (bottom - top) <= max_area
               for left, top, right, bottom in anchors['rects'])


def _ground_positions(answer, schema, anchors, size):
    """Remove positions the result call could not have taken from this request's evidence.

    A strict schema forces integers even when the collection recorded no
    position; such a value would become a tap. Nullable positions become null,
    rectangles become empty and list entries that need a position are dropped.
    """
    width, height = (size or {}).get('width'), (size or {}).get('height')
    max_area = (width * height // 4) if type(width) is int and type(height) is int else 600000
    removed = []

    def nullable(node_schema, key):
        kinds = ((node_schema or {}).get('properties', {}).get(key) or {}).get('type')
        return kinds == 'null' or (isinstance(kinds, list) and 'null' in kinds)

    def clean(node, node_schema, path):
        """Returns False when this dict needs a position it cannot keep."""
        if isinstance(node, list):
            item_schema = (node_schema or {}).get('items') or {}
            kept = []
            for index, item in enumerate(node):
                if clean(item, item_schema, '%s[%d]' % (path, index)) is False:
                    removed.append('%s[%d]' % (path, index))
                else:
                    kept.append(item)
            node[:] = kept
            return True
        if not isinstance(node, dict):
            return True
        for first, second in POSITION_PAIRS:
            # A swipe is a scroll gesture, and an end point exists only for a swipe.
            if (first, second) == ('x2', 'y2') or node.get('type') == 'swipe':
                continue
            x, y = node.get(first), node.get(second)
            if type(x) is not int or type(y) is not int or _point_observed(x, y, anchors, max_area):
                continue
            if nullable(node_schema, first) and nullable(node_schema, second):
                node[first] = node[second] = None
                removed.append('%s.%s/%s' % (path, first, second))
            else:
                return False
        for key in RECT_FIELDS:
            box = node.get(key)
            if (isinstance(box, list) and box and not all(
                    any(abs(v - known) <= POSITION_TOLERANCE for known in anchors['values']) for v in box)):
                node[key] = []
                removed.append('%s.%s' % (path, key))
        for key, value in node.items():
            if isinstance(value, (dict, list)):
                child_schema = ((node_schema or {}).get('properties') or {}).get(key) or {}
                if clean(value, child_schema, path + '.' + key) is False:
                    raise EngineError('%s.%s 的位置在本次采集记录中找不到依据' % (path, key))
        return True

    clean(answer, schema, '$')
    return answer, removed


class MobileModelEngine:
    supports_offer_interpretation = True
    execution_profile = 'pc_fused_v1'
    supports_web_research = True
    supports_goal_options = True
    bounded_role_deadlines = True
    role_budgets_ms = {'demand': 20000, 'navigator': 20000, 'page_info': 30000,
                       'evidence_reviewer': 45000, 'diagnosis': 20000}

    def __init__(self, store, algorithm_root, manifest, bridge):
        from agents import AgentEngine
        from experiments import ExperimentPins
        self.store, self.bridge = store, bridge
        info = _rpc(bridge, 'info')
        self.worker_model = info['model']
        self._research_info = info.get('research') or {}
        self._pins = ExperimentPins(store, algorithm_root, self.worker_model)
        self._pins.revision = (manifest.get('component_commits') or {}).get('algorithm') or manifest['commits']['DealPilot-Algorithm']
        self._instructions = AgentEngine._instructions.__get__(self)
        self._continue_demand_handoff = AgentEngine.continue_demand_handoff.__get__(self)
        self._recovery_commits = set(manifest.get('compatible_pre_cart_recovery', []))
        self._verified_source_recovery = set(manifest.get('compatible_verified_source_recovery', []))
        self._cart_recovery = set(manifest.get('compatible_cart_recovery', []))
        self._lock, self._slots, self._active = threading.RLock(), PrioritySlots(3), {}
        self._last_error, self._last_success = None, None
        self._research_sources = {}

    def research_configuration_required(self):
        return self._research_info.get('configured') is False

    def research_sources(self, task_id):
        with self._lock:
            return copy.deepcopy(self._research_sources.get(task_id, []))

    def pin(self, task_id):
        with self._lock:
            return self._pins.pin(task_id)

    def continue_demand_handoff(self, task_id):
        try:
            return self._continue_demand_handoff(task_id)
        except RuntimeError:
            with self._lock:
                task = self.store.get_task(task_id) or {}
                context = task.get('context') or {}
                runtime = context.get('runtime') or {}
                saved = self._pins.load(task_id)
                from dealpilot_algorithm.workflow import AlgorithmWorkflow
                target_pre_cart = (saved and saved['algorithm'].get('git_commit') in self._verified_source_recovery
                    and saved['model'] == self.worker_model and task.get('status') in {'PAUSED', 'ERROR', 'HUMAN_WAIT'}
                    and runtime.get('side') == 'TARGET' and runtime.get('stage') in {'open_candidate', 'detail_offer'}
                    and not context.get('target_quote') and not context.get('target_cart')
                    and AlgorithmWorkflow._cart_quote_valid(context.get('source_quote'), task.get('input', {}).get('quantity', 1)))
                if target_pre_cart:
                    snapshot = self._pins.continue_segment(task_id,
                        '恢复已核实来源报价后的目标平台详情；重新核实当前页面，保留实际选品和报价')
                    context.pop('page_info_cache', None)
                    context.pop('recognitions', None)
                    progress = context.get('target_detail_offer_progress') or {}
                    if progress:
                        progress['resume_requires_capture'] = True
                    self.store.update_task(task_id, {'context': context, 'manual_request': None})
                    return snapshot
                valid_source = (saved and saved['algorithm'].get('git_commit') in self._verified_source_recovery
                    and saved['model'] == self.worker_model and task.get('status') in {'PAUSED', 'ERROR', 'HUMAN_WAIT'}
                    and ((runtime.get('stage') == 'side_start' and runtime.get('side') == 'TARGET')
                         or (runtime.get('stage') == 'platform_review' and runtime.get('side') == 'SOURCE'))
                    and not context.get('target_quote') and AlgorithmWorkflow._cart_quote_valid(
                        context.get('source_quote'), task.get('input', {}).get('quantity', 1)))
                if valid_source:
                    snapshot = self._pins.continue_segment(task_id,
                        '用户恢复已核实来源报价，新增单平台策略决策；保留原始复核与实验快照，不自动开始其他平台')
                    runtime.update(stage='platform_review', side='SOURCE')
                    self.store.update_task(task_id, {'context': context, 'side': 'SOURCE',
                        'platform': context['source_platform'], 'phase': 'PLATFORM_REVIEW', 'manual_request': None})
                    return snapshot
                side = str(runtime.get('side') or '').lower()
                cart_continuation = (saved and saved['algorithm'].get('git_commit') in self._cart_recovery
                    and saved['model'] == self.worker_model and task.get('status') in {'PAUSED', 'ERROR', 'HUMAN_WAIT'}
                    and runtime.get('stage') == 'cart' and side in {'source', 'target'}
                    and not context.get(side + '_quote'))
                if cart_continuation:
                    snapshot = self._pins.continue_segment(task_id,
                        '用户恢复购物车核价，重新读取实际规格；保留已选商品、加购进度与原实验快照')
                    # Old snapshots may carry a listing-derived SKU conflict.
                    # Re-observe once after the user resumes; never re-add/SKU-edit.
                    runtime['cart_step'] = 'open'
                    for key in (side + '_cart_target', side + '_cart_selection', side + '_cart_checkbox_anchor',
                                'page_info_cache', 'pending_cart_target_tap', 'cart_target_tap_receipt'):
                        context.pop(key, None)
                    self.store.update_task(task_id, {'context': context})
                    return snapshot
                if (not saved or saved['algorithm'].get('git_commit') not in self._recovery_commits
                        or saved['model'] != self.worker_model or task.get('status') not in {'PAUSED', 'ERROR', 'HUMAN_WAIT'}
                        or runtime.get('side') != 'SOURCE' or runtime.get('stage') not in {
                            'demand', 'side_start', 'collect_candidates', 'open_candidate', 'detail_offer'}
                        or any(context.get(key) for key in ('source_quote', 'source_selection', 'source_cart'))):
                    raise RuntimeError('This task belongs to another deployment/model; create a separate run')
                return self._pins.continue_segment(task_id,
                    '用户恢复兼容旧版的加购前任务；保留原实验快照、选品与进度')

    def status(self):
        info = _rpc(self.bridge, 'info')
        with self._lock:
            return {'name': '豆包模型 · 火山联网搜索', 'available': info['configured'],
                    'authenticated': info['configured'], 'ready': bool(self._last_success and not self._last_error),
                    'status': ('MODEL_OUTPUT_INVALID' if getattr(self, '_last_error_kind', None) == 'output_contract'
                               else 'MODEL_UNREACHABLE') if self._last_error else 'READY' if self._last_success else 'NOT_TESTED',
                    'last_error': self._last_error, 'last_success': self._last_success,
                    'active_roles': list(self._active.values()), 'max_parallel': 3,
                    'transport': 'on-device HTTPS · Doubao Responses + web_search', 'mock': False,
                    'model': self.worker_model, 'algorithm_sha256': self._pins.algorithm_hash,
                    'research': info.get('research') or {},
                    'desktop_required': False}

    def cancel(self, task_id):
        _rpc(self.bridge, 'cancel', {'task_id': task_id})

    def call(self, role, task_id, input_data, images=None, cancelled=None):
        if role == 'offer_interpreter':
            return self._interpret_offers(task_id, input_data, images, cancelled)
        if role == 'offer_reader':
            return self._read_offer_screens(task_id, input_data, cancelled)
        if role == 'demand' and input_data.get('subtask') == 'conversation_intent':
            return self._conversation_intent(task_id, input_data, images, cancelled)
        if (role == 'demand' and input_data.get('subtask') == 'prepare_platform_search'
                and input_data.get('fast_search_term')):
            return self._search_term(task_id, input_data, images, cancelled)
        if role != 'page_info' or input_data.get('subtask') != 'DETAIL_OFFER_ENTRY' or input_data.get('_parallel_section'):
            return self._call_single(role, task_id, input_data, images, cancelled)
        # Readers share immutable evidence; only the workflow may move the phone.
        def read(section):
            data = copy.deepcopy(input_data)
            data['_parallel_section'] = section
            return self._call_single(role, task_id, data, images, cancelled)
        with ThreadPoolExecutor(max_workers=2) as pool:
            identity = pool.submit(read, 'identity')
            discount = pool.submit(read, 'discount')
            left, right = identity.result(), discount.result()
        result = copy.deepcopy(left)
        result['data'].update({k: right['data'][k] for k in ('discount', 'footer_bounds')})
        result['_section_findings'] = {name: {key: copy.deepcopy(value.get(key))
            for key in ('status', 'summary', 'missing_fields', 'conflicts')}
            for name, value in (('identity', left), ('discount', right))}
        for key in ('evidence_refs', 'missing_fields', 'conflicts'):
            result[key] = list(dict.fromkeys(left.get(key, []) + right.get(key, [])))
        if any(left['data']['page'].get(k) != right['data']['page'].get(k)
               for k in ('platform', 'page_type', 'page_loaded')):
            result['conflicts'].append('同图商品与优惠读取的页面判断不一致')
            for findings in result['_section_findings'].values():
                findings['conflicts'].append('同图商品与优惠读取的页面判断不一致')
        statuses = {left['status'], right['status']}
        result['status'] = next((s for s in ('FAILED', 'WAITING_USER', 'PARTIAL') if s in statuses), 'SUCCESS')
        result['summary'] = left['summary'] + '；' + right['summary']
        return result

    def _interpret_offers(self, task_id, input_data, images=None, cancelled=None):
        """One additional Doubao call, independent of screenshot extraction."""
        from offer_interpretation import SCHEMA, INSTRUCTIONS
        from agents import EngineError, validate_shape
        request_id = uuid.uuid4().hex
        started = time.monotonic()
        while not self._slots.acquire(timeout=.25, priority=role_priority('offer_interpreter')):
            if time.monotonic()-started > 60 or cancelled and cancelled():
                raise EngineError('优惠解读等待超时或已取消')
        try:
            if cancelled and cancelled():
                raise EngineError('优惠解读已取消')
            self.pin(task_id)
            directory = self.store.data_dir / 'tasks' / task_id
            directory.mkdir(parents=True, exist_ok=True)
            if len(images or []) > 8:
                raise EngineError('优惠解读截图超过上限')
            payload = {'role': 'offer_interpreter', 'subtask': 'explain_saved_offers',
                'task_id': task_id, 'request_id': request_id, 'instructions': INSTRUCTIONS,
                'input': input_data, 'schema': SCHEMA, 'web_search': False,
                'response_mode': 'structure', 'direct_image_result': True,
                'images': images or [],
                'max_output_tokens': 4000, 'request_budget_ms': 30000}
            with self._lock:
                self._active[request_id] = {'role': 'offer_interpreter', 'task_id': task_id}
            self.store.event(task_id, 'ROLE_START', role='offer_interpreter', step_id=request_id,
                message='豆包正在整理优惠结论', data={'web_search': False, 'fingerprint': input_data['fingerprint'],
                    'source_count': len(input_data['sources']), 'rule_ids': [r['id'] for r in input_data['rules']]})
            (directory / ('input-'+request_id+'.json')).write_text(json.dumps(input_data, ensure_ascii=False))
            response = _rpc(self.bridge, 'model', payload)
            if cancelled and cancelled():
                raise EngineError('优惠解读已取消')
            answer = _first_json_object(response.get('content'))
            validate_shape(answer, SCHEMA)
            (directory / ('output-'+request_id+'.json')).write_text(json.dumps(answer, ensure_ascii=False))
            self.store.event(task_id, 'ROLE_END', role='offer_interpreter', step_id=request_id,
                status='SUCCESS', message='优惠解读完成', duration_ms=(time.monotonic()-started)*1000)
            return {'status': 'SUCCESS', 'data': answer}
        except Exception as error:
            self.store.event(task_id, 'ROLE_END', role='offer_interpreter', step_id=request_id,
                status='FAILED', message='优惠解读未完成，使用基础结果', data={'reason': type(error).__name__})
            raise
        finally:
            with self._lock:
                self._active.pop(request_id, None)
            self._slots.release()

    def _read_offer_screens(self, task_id, input_data, cancelled=None):
        """One text-only structured call over the OCR lines of a whole offer scan."""
        from offer_batch import INSTRUCTIONS, _schema
        from agents import EngineError, validate_shape
        schema = _schema()
        request_id = uuid.uuid4().hex
        started = time.monotonic()
        while not self._slots.acquire(timeout=.25, priority=role_priority('offer_reader')):
            if time.monotonic()-started > 60 or cancelled and cancelled():
                raise EngineError('优惠截图文字整理等待超时或已取消')
        try:
            if cancelled and cancelled():
                raise EngineError('优惠截图文字整理已取消')
            self.pin(task_id)
            directory = self.store.data_dir / 'tasks' / task_id
            directory.mkdir(parents=True, exist_ok=True)
            payload = {'role': 'offer_reader', 'subtask': 'READ_OFFER_SCREENS',
                'task_id': task_id, 'request_id': request_id, 'instructions': INSTRUCTIONS,
                'input': input_data, 'schema': schema, 'web_search': False,
                'response_mode': 'structure', 'images': [],
                'max_output_tokens': 4000, 'request_budget_ms': 30000}
            with self._lock:
                self._active[request_id] = {'role': 'offer_reader', 'task_id': task_id}
            self.store.event(task_id, 'ROLE_START', role='offer_reader', step_id=request_id,
                message='豆包正在整理优惠截图文字', data={'frames': len(input_data['frames']),
                    'lines': sum(len(f['lines']) for f in input_data['frames'])})
            (directory / ('input-'+request_id+'.json')).write_text(json.dumps(input_data, ensure_ascii=False))
            response = _rpc(self.bridge, 'model', payload)
            if cancelled and cancelled():
                raise EngineError('优惠截图文字整理已取消')
            answer = _first_json_object(response.get('content'))
            validate_shape(answer, schema)
            (directory / ('answer-'+request_id+'.json')).write_text(json.dumps(answer, ensure_ascii=False))
            self.store.event(task_id, 'ROLE_END', role='offer_reader', step_id=request_id,
                status='SUCCESS', message='优惠截图文字已整理', duration_ms=(time.monotonic()-started)*1000,
                data={'offers': len(answer.get('offers') or [])})
            return {'status': 'SUCCESS', 'data': answer}
        except Exception as error:
            self.store.event(task_id, 'ROLE_END', role='offer_reader', step_id=request_id,
                status='FAILED', message='优惠截图文字整理未完成', data={'reason': type(error).__name__})
            raise
        finally:
            with self._lock:
                self._active.pop(request_id, None)
            self._slots.release()

    def _conversation_intent(self, task_id, input_data, images=None, cancelled=None):
        from conversation_intent import SCHEMA, RULES
        from agents import EngineError, validate_shape
        request_id = uuid.uuid4().hex
        while not self._slots.acquire(timeout=.25, priority=role_priority('demand')):
            if cancelled and cancelled(): raise EngineError('角色请求已取消')
        try:
            if cancelled and cancelled(): raise EngineError('角色请求已取消')
            self.pin(task_id)
            directory = self.store.data_dir / 'tasks' / task_id
            directory.mkdir(parents=True, exist_ok=True)
            request = {k: input_data.get(k) for k in ('history','latest_message','current_task','observed_result','initial','clarification_policy')}
            request['history'] = (request.get('history') or [])[-5:]
            payload = {'role':'demand','subtask':'conversation_intent','task_id':task_id,'request_id':request_id,
                'instructions':RULES,'input':request,'schema':SCHEMA,'web_search':False,'response_mode':'structure',
                'direct_image_result':True,
                'images':_search_term_images(images or [], directory, request_id),
                'max_output_tokens':1400,'request_budget_ms':20000}
            with self._lock: self._active[request_id] = {'role':'demand','subtask':'conversation_intent','task_id':task_id}
            self.store.event(task_id,'ROLE_START',role='demand',step_id=request_id,message='豆包理解当前对话',
                data={'subtask':'conversation_intent','web_search':False,'history_rounds':len(request['history'])})
            (directory / ('input-'+request_id+'.json')).write_text(json.dumps(request,ensure_ascii=False))
            response = _rpc(self.bridge,'model',payload)
            if cancelled and cancelled(): raise EngineError('角色请求已取消')
            found = _first_json_object(response.get('content'))
            validate_shape(found,SCHEMA)
            if not found['reply'].strip() or len(found['resolved_request'])>20000 or len(found['reply'])>10000:
                raise EngineError('意图理解输出不完整')
            answer={'status':'SUCCESS','summary':found['reply'],'data':found,'evidence_refs':[], 'missing_fields':[], 'conflicts':[]}
            self.store.event(task_id,'ROLE_END',role='demand',step_id=request_id,status='SUCCESS',
                message='已理解你的消息，正在核对当前任务状态。',
                data={'subtask':'conversation_intent','web_search':False,'intent':found['intent']})
            return answer
        finally:
            with self._lock: self._active.pop(request_id,None)
            self._slots.release()

    def _search_term(self, task_id, input_data, images=None, cancelled=None):
        """One short call (text and/or product photos), with the same evidence and retry budget as other roles.

        Ark accepts images with the strict schema: one product photo answered in
        0.9-2.1 s on 2026-11-25, where the old image path collected facts first
        and formatted them in a second call.
        """
        from agents import EngineError, validate_shape
        from retry_policy import ledger_for, model_scope
        research = bool(input_data.get('web_search'))
        request_id = uuid.uuid4().hex
        self.store.event(task_id, 'ROLE_QUEUED', role='demand', step_id=request_id,
                         message='搜索词请求等待执行槽位', data={'request_id': request_id})
        while not self._slots.acquire(timeout=0.25, priority=role_priority('demand')):
            if cancelled and cancelled():
                raise EngineError('角色请求已取消')
        started = time.monotonic()
        budget_ms = self.role_budgets_ms['demand']
        deadline = started + budget_ms / 1000
        info = {'request_id': request_id, 'task_id': task_id, 'role': 'demand', 'subtask': 'search_term',
                'started_at': datetime.now(timezone.utc).isoformat()}
        attempts, schema_error = 0, None
        try:
            with self._lock:
                self._research_sources.pop(task_id, None)
            if cancelled and cancelled():
                raise EngineError('角色请求已取消')
            self.pin(task_id)
            with self._lock:
                self._active[request_id] = info
            request = {'需求': ((input_data.get('task_input') or {}).get('text') or '').strip(),
                       '补充': [c.get('note') for c in input_data.get('human_clarifications') or [] if c.get('note')],
                       '今天': input_data.get('current_date')}
            history = input_data.get('purchase_history') or []
            # 0.5.100: "小米手环" became "小米手环11 NFC版 银色" from history. Only a
            # request that points back to an earlier purchase may use it.
            if history and PAST_PURCHASE.search(' '.join([request['需求'], *request['补充']])):
                request['以往购买（仅在需求含糊时参考）'] = [h.get('chosen') for h in history[:3]]
            if len(images or []) > SEARCH_TERM_IMAGES:
                raise EngineError('一次最多附 %d 张商品图' % SEARCH_TERM_IMAGES)
            directory = self.store.data_dir / 'tasks' / task_id
            transport = _search_term_images(images or [], directory, request_id)
            if not request['需求'] and not request['补充'] and not transport:
                raise EngineError('需求为空，未生成搜索词')
            if transport:
                request['附图'] = '%d 张，用户想买的商品' % len(transport)
            instructions = (SEARCH_TERM_RULES + (SEARCH_TERM_PHOTO if transport else '')
                            + (SEARCH_TERM_WEB if research else ''))
            payload = {**info, 'instructions': instructions, 'input': request, 'schema': SEARCH_TERM_SCHEMA,
                       'images': transport, 'web_search': research, 'response_mode': 'structure',
                       'max_output_tokens': 256, 'search_limit': 2, 'max_tool_calls': 1}
            directory = self.store.data_dir / 'tasks' / task_id
            directory.mkdir(parents=True, exist_ok=True)
            saved = {**info, 'input': input_data, 'model_input': request,
                     'original_images': list(images or []), 'sent_images': transport}
            (directory / ('input-' + request_id + '.json')).write_text(json.dumps(saved, ensure_ascii=False, indent=2))
            (directory / ('schema-' + request_id + '.json')).write_text(json.dumps(SEARCH_TERM_SCHEMA, ensure_ascii=False))
            (directory / ('prompt-' + request_id + '.txt')).write_text(instructions + '\n' + json.dumps(request, ensure_ascii=False))
            self.store.event(task_id, 'ROLE_START', role='demand', step_id=request_id,
                             message='豆包联网确认型号并给出搜索词' if research else
                             '豆包看图生成站内搜索词' if transport else '豆包生成站内搜索词',
                             data={**info, 'web_search': research, 'model': self.worker_model, 'budget_ms': budget_ms,
                                   'original_images': list(images or []), 'sent_images': transport,
                                   'input_refs': input_data.get('input_refs') or []})
            ledger = ledger_for(self)
            scope = model_scope('demand', self.store.get_task(task_id), input_data)
            while True:
                if cancelled and cancelled():
                    raise EngineError('角色请求已取消')
                remaining_ms = int((deadline - time.monotonic()) * 1000)
                if remaining_ms <= 500 or attempts and remaining_ms < TRANSPORT_RETRY_MIN_MS:
                    raise EngineError('本次角色时间预算已用完，进度已保留；不会叠加整轮重试')
                payload['request_budget_ms'] = min(12000, remaining_ms)
                ticket = ledger.reserve(task_id, scope)
                attempts += 1
                try:
                    response = _rpc(self.bridge, 'model', payload)
                    break
                except RuntimeError as error:
                    if (attempts >= 2 or CANCELLED_REQUEST.search(str(error)) or cancelled and cancelled()
                            or not TRANSIENT_TRANSPORT.search(str(error))):
                        raise
            # Keep the actual response even if it cannot be accepted (cancelled, incomplete or malformed).
            collected_path = directory / ('collected-' + request_id + '.json')
            collected = {key: response.get(key) for key in ('content', 'research_response', 'usage', 'timings')}
            collected_path.write_text(json.dumps(collected, ensure_ascii=False))
            if cancelled and cancelled():
                raise EngineError('角色请求已取消')
            if time.monotonic() >= deadline:
                raise EngineError('本次角色时间预算已用完，未采用超时返回的结果')
            sources, unknowns = [], []
            if research:
                _, sources = _research_response(response.get('research_response') or {}, allow_uncited=True)
                if not sources:
                    unknowns.append('联网已完成但未取得可核验来源，请核对搜索词里的型号是否为当前在售款')
                    self.store.event(task_id, 'ROLE_SEARCH_UNCITED', role='demand', step_id=request_id,
                                     message=unknowns[0], data={'request_id': request_id})
            found = _first_json_object(response.get('content'))
            if isinstance(found, dict) and 'missing_product' not in found:
                # With the search tool Ark may drop a field; only an explicit true asks the user.
                found['missing_product'] = False
            goal_filled = _fill_search_goal(found, request)
            if goal_filled:
                (directory / ('invalid-' + request_id + '-goal.json')).write_text(str(response.get('content') or ''))
                self.store.event(task_id, 'ROLE_SEARCH_GOAL_FILLED', role='demand', step_id=request_id,
                                 message='模型未给出可用的购买意图，已用用户原话代替',
                                 data={'request_id': request_id, 'product_goal': found['product_goal']})
            try:
                validate_shape(found, SEARCH_TERM_SCHEMA)
                query = ' '.join(found['search_query'].split())
                goal = ' '.join(found['product_goal'].split())
                if not query or not goal:
                    raise EngineError('模型未给出可用的购买意图和站内搜索词')
            except EngineError as error:
                schema_error = error
                (directory / ('invalid-' + request_id + '-1.json')).write_text(str(response.get('content') or ''))
                raise
            answer = {'status': 'PARTIAL' if unknowns else 'SUCCESS', 'summary': '站内搜索词：' + query,
                      'evidence_refs': [s['url'] for s in sources], 'missing_fields': [], 'conflicts': [],
                      'data': {'product_goal': goal, 'source_platform': found['source_platform'],
                               'search_query': query, 'requirements': [], 'unknowns': unknowns,
                               'missing_product': found['missing_product'] is True}}
            if cancelled and cancelled():
                raise EngineError('角色请求已取消')
            if time.monotonic() >= deadline:
                raise EngineError('本次角色时间预算已用完，未采用超时返回的结果')
            collected['search_sources'] = sources
            collected_path.write_text(json.dumps(collected, ensure_ascii=False))
            answer_path = directory / ('answer-' + request_id + '.json')
            answer_path.write_text(json.dumps(answer, ensure_ascii=False))
            ledger.confirm(task_id, ticket)
            with self._lock:
                self._research_sources[task_id] = sources
            self._last_success, self._last_error = datetime.now(timezone.utc).isoformat(), None
            self.store.event(task_id, 'ROLE_END', role='demand', step_id=request_id, status=answer['status'],
                             duration_ms=round((time.monotonic() - started) * 1000, 3), message=answer['summary'],
                             data={**info, 'status': answer['status'], 'output': answer, 'output_ref': str(answer_path),
                                   'usage': response.get('usage'), 'attempts': attempts,
                                   'transport_timings': [response.get('timings') or {}],
                                   'web_search': research, 'search_sources': sources})
            return answer
        except Exception as error:
            interrupted = bool(CANCELLED_REQUEST.search(str(error)) or cancelled and cancelled())
            message = '任务已暂停或取消，本次只读请求已中止' if interrupted else '模型请求失败：' + str(error)[:240]
            error_kind = getattr(error, 'error_kind', None) or ('output_contract' if schema_error else
                         'transport' if TRANSIENT_TRANSPORT.search(str(error)) else 'request')
            if not interrupted:
                self._last_error, self._last_error_kind = message, error_kind
            self.store.event(task_id, 'ROLE_END', role='demand', step_id=request_id,
                             status='CANCELLED' if interrupted else 'FAILED', message=message,
                             data={**info, 'error_kind': error_kind, 'attempts': attempts},
                             duration_ms=(time.monotonic() - started) * 1000)
            wrapped = EngineError(message)
            wrapped.error_kind = error_kind
            raise wrapped from error
        finally:
            with self._lock:
                self._active.pop(request_id, None)
            self._slots.release()

    def _call_single(self, role, task_id, input_data, images=None, cancelled=None):
        from agents import AgentEngine, EngineError, ModelOutputError, validate_shape
        from dealpilot_algorithm.roles import schema_for
        from retry_policy import ATTEMPT_LIMIT, RetryLimit, ledger_for, model_scope, usable_model_result
        input_data = dict(input_data)
        reading_frame = input_data.pop('_reading_frame', None)
        request_id = uuid.uuid4().hex
        queued_at = time.monotonic()
        self.store.event(task_id, 'ROLE_QUEUED', role=role, step_id=request_id,
                         message='独立模型角色等待执行槽位', data={'request_id': request_id})
        while not self._slots.acquire(timeout=0.25, priority=role_priority(role, input_data.get('subtask'))):
            if cancelled and cancelled():
                raise EngineError('角色请求已取消')
        started = time.monotonic()
        budget_ms = self.role_budgets_ms.get(role, 30000)
        deadline = started + budget_ms / 1000
        try:
            if cancelled and cancelled():
                raise EngineError('角色请求已取消')
            self.pin(task_id)
            guided = bool((self.store.get_task(task_id).get('context') or {}).get('guided'))
            if guided:
                from dealpilot_algorithm.guided_contract import model_contract, schema_for_guided
                # A trusted contract replaces old human-add/field-rule prompts.
                input_data['runtime_contract'] = model_contract(role, input_data.get('subtask'), input_data.get('_parallel_section'))
                from guided_cart_isolation import model_contract as cart_contract
                cart_contract(input_data['runtime_contract'])
                instructions, selected = '你是 DealPilot 的业务处理角色。完成本次结构化任务。', []
            else:
                instructions, selected = self._instructions(role, task_id, input_data)
            research = (role == 'demand' and input_data.get('subtask') in {
                'prepare_platform_search', 'propose_purchase_goals', 'resolve_current_product'}
                and bool(input_data.get('web_search')))
            if research:
                # Bound search and formatting separately, so a successful
                # search does not force an avoidable formatting timeout.
                deadline = started + 2 * budget_ms / 1000
                with self._lock:
                    self._research_sources.pop(task_id, None)
            section = input_data.get('_parallel_section')
            schema = (schema_for_guided if guided else schema_for)(role, input_data.get('subtask'), section)
            aliases = {}
            if not research:
                input_data, schema, aliases = _visual_evidence_contract(input_data, schema)
            directory = self.store.data_dir / 'tasks' / task_id
            directory.mkdir(parents=True, exist_ok=True)
            if len(images or []) > 8:
                raise EngineError('单次角色输入最多8张图；拒绝静默丢弃证据')
            transport, transforms = AgentEngine._transport_images(role, images, directory, request_id, input_data.get('subtask'))
            direct_image = bool(guided and transport and not research
                                and (role, input_data.get('subtask')) in DIRECT_IMAGE_READS)
            visual_collection = bool(transport) and not research and not direct_image
            response_mode = 'collect' if transport and not direct_image else 'structure'
            if guided and (direct_image or visual_collection):
                input_data['runtime_contract']['phase'] = ('structure_result' if direct_image else
                                                          'collect_observable_facts')
            saved = {'request_id': request_id, 'role': role, 'task_id': task_id,
                     'input': input_data, 'image_transforms': transforms,
                     'direct_image_result': direct_image, 'response_mode': response_mode}
            (directory / ('input-' + request_id + '.json')).write_text(json.dumps(saved, ensure_ascii=False, indent=2))
            (directory / ('schema-' + request_id + '.json')).write_text(json.dumps(schema, ensure_ascii=False))
            (directory / ('prompt-' + request_id + '.txt')).write_text(instructions + '\n' + json.dumps(saved, ensure_ascii=False))
            info = {'role': role, 'task_id': task_id, 'request_id': request_id,
                    'subtask': input_data.get('subtask'), 'section': section,
                    'started_at': datetime.now(timezone.utc).isoformat()}
            with self._lock:
                self._active[request_id] = info
            self.store.event(task_id, 'ROLE_START', role=role, step_id=request_id,
                             message='豆包联网检索并直接给出结果' if research else '豆包业务角色已启动', data={**info, 'subtask': input_data.get('subtask'),
                             'web_search': research,
                             'collection_provider': 'doubao_web_search' if research else 'doubao',
                             'research_model': self._research_info.get('model') if research else None,
                             'result_provider': 'doubao',
                             'model': self.worker_model, 'input_refs': input_data.get('input_refs', []),
                             'budget_ms': 2 * budget_ms if research else budget_ms, 'request_budget_ms': budget_ms,
                             'original_images': images or [], 'image_transforms': transforms,
                             'direct_image_result': direct_image, 'response_mode': response_mode,
                             'queue_ms': round((started - queued_at) * 1000, 3)})
            payload = {**info, 'instructions': instructions, 'input': input_data,
                       'schema': schema, 'images': transport, 'web_search': research,
                       # A web search runs inside the one strict call; other images are collected first.
                       'response_mode': response_mode}
            if direct_image:
                payload['direct_image_result'] = True
            if visual_collection:
                # The collector cannot see the result contract; tell it, in words,
                # which observable facts and positions the result will need.
                payload['input'] = {**input_data, 'collection_checklist': _collection_checklist(schema)}
                if guided:
                    payload['input']['collection_checklist']['position_format'] = input_data['runtime_contract']['positions']
                    payload['input']['runtime_contract']['phase'] = 'collect_observable_facts'
            answer = None
            schema_error = None
            transport_timings = []
            search_sources = []
            collection_usage = None
            attempt_ledger = ledger_for(self)
            scope = model_scope(role, self.store.get_task(task_id), input_data)
            if role == 'page_info' and reading_frame and re.fullmatch(r'[a-f0-9]{32}', reading_frame):
                scope.update(frame=reading_frame, platform=input_data.get('platform'))
            local_prepare_ms = round((time.monotonic() - started) * 1000, 3)
            for attempt in range(ATTEMPT_LIMIT):
                if cancelled and cancelled():
                    raise EngineError('角色请求已取消')
                remaining_ms = int((deadline - time.monotonic()) * 1000)
                if remaining_ms <= 500 or attempt and remaining_ms < (2000 if research else 7000):
                    if schema_error:
                        raise ModelOutputError('角色输出格式异常，剩余预算不足以修正：' + str(schema_error)[:180])
                    raise EngineError('本次角色时间预算已用完，进度已保留；不会叠加整轮重试')
                payload['request_budget_ms'] = min(budget_ms, remaining_ms)
                transport_retries = 0
                research_retries = 0
                while True:
                    bridge_started = time.monotonic()
                    try:
                        try:
                            model_ticket = attempt_ledger.reserve(task_id, scope)
                        except RetryLimit as error:
                            raise EngineError(str(error)) from error
                        if payload['response_mode'] == 'collect':
                            collected = _rpc(self.bridge, 'model', payload)
                            timing = {'attempt': attempt + 1, 'phase': 'collect',
                                      'provider': collected.get('provider'), 'model': collected.get('model'),
                                      'bridge_ms': round((time.monotonic() - bridge_started) * 1000, 3)}
                            for name in ('prepare_ms', 'http_wait_headers_ms', 'response_body_ms', 'response_parse_ms',
                                         'transport_total_ms', 'request_bytes', 'image_bytes'):
                                value = (collected.get('timings') or {}).get(name)
                                if type(value) in (int, float) and value >= 0:
                                    timing[name] = value
                            transport_timings.append(timing)
                            if research:
                                observation, search_sources = _research_response(collected.get('research_response') or {})
                                with self._lock:
                                    self._research_sources[task_id] = search_sources
                                refs = list(dict.fromkeys((input_data.get('input_refs') or [])
                                                         + [source['url'] for source in search_sources]))
                                _constrain_evidence(schema, refs)
                                (directory / ('schema-' + request_id + '.json')).write_text(json.dumps(schema, ensure_ascii=False))
                            else:
                                observation = collected.get('content')
                                if not isinstance(observation, str) or not observation.strip():
                                    raise EngineError('本次图片采集未返回可读事实，未开始结构化输出')
                            collection_usage = collected.get('usage')
                            observation_record = {'content': observation, 'search_sources': search_sources,
                                                  'usage': collection_usage}
                            if research:
                                receipt = collected.get('research_response') or {}
                                observation_record['web_search_receipt'] = {
                                    'provider': 'doubao_web_search', 'response_id': receipt.get('id'),
                                    'status': receipt.get('status'),
                                    'calls': [{'id': item.get('id'), 'status': item.get('status')}
                                              for item in receipt.get('output', [])
                                              if item.get('type') == 'web_search_call']}
                            (directory / ('collected-' + request_id + '.json')).write_text(
                                json.dumps(observation_record, ensure_ascii=False))
                            payload['input'] = {**input_data, 'collected_observation': observation,
                                                'verified_search_sources': search_sources}
                            # Reuse sourced search observations in a text-only schema call.
                            payload.update(response_mode='structure', images=[], web_search=False)
                            if guided:
                                payload['input']['runtime_contract']['phase'] = 'structure_result'
                            if visual_collection and not guided:
                                payload['instructions'] = instructions + STRUCTURE_POSITION_RULE
                            remaining_ms = int((deadline - time.monotonic()) * 1000)
                            if remaining_ms <= 500:
                                raise EngineError('采集已完成，剩余预算不足以整理结果；未采用未经约束的输出')
                            payload['request_budget_ms'] = min(budget_ms, remaining_ms)
                            self.store.event(task_id, 'ROLE_COLLECTION_END', role=role, step_id=request_id,
                                             message='事实采集完成，开始严格结构化整理', data={**info,
                                             'phase': 'collect', 'search_sources': search_sources,
                                             'transport_timings': list(transport_timings)})
                            if cancelled and cancelled():
                                raise EngineError('角色请求已取消')
                            bridge_started = time.monotonic()
                        response = _rpc(self.bridge, 'model', payload)
                        break
                    except RuntimeError as error:
                        # Transport and format failures share the same persistent
                        # three-attempt limit. Completed collection is reused.
                        # A web search is read-only; one slow search gets one fresh attempt
                        # instead of ending the whole demand step (observed: 20 s timeout,
                        # the user's manual retry then succeeded in 13 s).
                        if (CANCELLED_REQUEST.search(str(error)) or transport_retries >= ATTEMPT_LIMIT - 1
                                or payload['web_search'] and research_retries >= RESEARCH_TRANSPORT_RETRIES
                                or not TRANSIENT_TRANSPORT.search(str(error))
                                or (cancelled and cancelled())):
                            raise
                        if payload['web_search']:
                            research_retries += 1
                        transport_retries += 1
                        left_ms = int((deadline - time.monotonic()) * 1000)
                        retry_ms = left_ms if left_ms >= TRANSPORT_RETRY_MIN_MS else min(budget_ms, TRANSPORT_RETRY_FRESH_MS)
                        deadline = max(deadline, time.monotonic() + retry_ms / 1000)
                        if payload['web_search']:
                            # The repeated search gets its own window and the formatting
                            # step after it keeps a full budget, as on a first success.
                            retry_ms = min(budget_ms, TRANSPORT_RETRY_FRESH_MS)
                            deadline = max(deadline, time.monotonic() + (retry_ms + budget_ms) / 1000)
                        payload['request_budget_ms'] = retry_ms
                        transport_timings.append({'attempt': attempt + 1, 'phase': payload['response_mode'], 'transport_retry': transport_retries,
                            'bridge_ms': round((time.monotonic() - bridge_started) * 1000, 3), 'error': str(error)[:160]})
                        self.store.event(task_id, 'ROLE_TRANSPORT_RETRY', role=role, step_id=request_id,
                                         message='模型连接临时失败，共用最多两次失败重试；复用已采集事实',
                                         data={**info, 'reason': str(error)[:180], 'retry_budget_ms': retry_ms,
                                               'phase': payload['response_mode'], 'retry_limit': ATTEMPT_LIMIT - 1})
                        time.sleep(2.0 if 'HTTP 429' in str(error) else 0.8)
                        if cancelled and cancelled():
                            raise EngineError('角色请求已取消')
                timing = {'attempt': attempt + 1, 'phase': 'structure',
                          'provider': response.get('provider'), 'model': response.get('model'),
                          'bridge_ms': round((time.monotonic() - bridge_started) * 1000, 3)}
                native_timing = response.get('timings') or {}
                for name in ('prepare_ms', 'http_wait_headers_ms', 'response_body_ms', 'response_parse_ms',
                             'transport_total_ms', 'request_bytes', 'image_bytes'):
                    value = native_timing.get(name)
                    if type(value) in (int, float) and value >= 0:
                        timing[name] = value
                transport_timings.append(timing)
                if research and payload['web_search']:
                    # Same receipt rules as before: completed web_search_call and Ark citations.
                    receipt = response.get('research_response') or {}
                    _, search_sources = _research_response(receipt)
                    with self._lock:
                        self._research_sources[task_id] = search_sources
                    (directory / ('collected-' + request_id + '.json')).write_text(json.dumps({
                        'search_sources': search_sources, 'usage': response.get('usage'),
                        'web_search_receipt': {'provider': 'doubao_web_search', 'response_id': receipt.get('id'),
                            'status': receipt.get('status'), 'mode': 'one_call',
                            'calls': [{'id': item.get('id'), 'status': item.get('status')}
                                      for item in receipt.get('output', []) if item.get('type') == 'web_search_call']}},
                        ensure_ascii=False))
                try:
                    content = response['content']
                    content = content.strip()
                    if content.startswith('```'):
                        content = content.split('\n', 1)[1].rsplit('```', 1)[0]
                    answer = json.loads(content)
                    if not research:
                        answer = _map_visual_evidence(answer, aliases)
                    if research:
                        answer = _keep_cited(_map_search_refs(answer, search_sources), search_sources,
                                             input_data.get('input_refs') or [])
                    validate_shape(answer, schema)
                    if visual_collection:
                        anchors = _position_anchors(payload['input'].get('collected_observation'), input_data)
                        if input_data.get('subtask') == 'LOCATE_SELECTED_ADD_ACTION':
                            from guided_selected_action import collection_supports
                            action = (answer.get('data') or {}).get('action')
                            if action and not collection_supports(action,payload['input'].get('collected_observation')):
                                raise EngineError('加购操作原文与位置未在本次原图同一条采集记录中得到支持')
                        answer, ungrounded = _ground_positions(answer, schema, anchors, input_data.get('image_size'))
                        if ungrounded:
                            validate_shape(answer, schema)
                            self.store.event(task_id, 'POSITION_UNGROUNDED', role=role, step_id=request_id,
                                             message='整理结果中有位置在本次采集记录中找不到依据，已移除，不用于点击',
                                             data={**info, 'removed': ungrounded[:40]})
                    refs = input_data.get('input_refs') or []
                    if not research and any(ref not in refs for ref in answer.get('evidence_refs', [])):
                        raise EngineError('evidence_refs 含本次输入以外的证据编号')
                    if usable_model_result(role, input_data, answer):
                        attempt_ledger.confirm(task_id, model_ticket)
                    break
                except (ValueError, EngineError) as error:
                    schema_error = error
                    (directory / ('invalid-%s-%d.json' % (request_id, attempt + 1))).write_text(content)
                    if attempt == ATTEMPT_LIMIT - 1:
                        raise ModelOutputError('角色输出不符合 PC 契约：' + str(error)[:180]) from error
                    # Prior output and its error are data, never another textual
                    # field contract. The API schema remains the single authority.
                    payload['input'] = {**payload['input'], 'output_to_repair': content,
                                        'validation_failure': str(error)[:180]}
                    if research and payload['web_search']:
                        # Repair the format with the sources already found: no second
                        # search, and the contract only admits those source URLs.
                        refs = list(dict.fromkeys((input_data.get('input_refs') or [])
                                                  + [source['url'] for source in search_sources]))
                        _constrain_evidence(schema, refs)
                        payload.update(web_search=False, schema=schema)
                        payload['input']['verified_search_sources'] = search_sources
                    self.store.event(task_id, 'ROLE_SCHEMA_RETRY', role=role,
                                     message='只读结果校验失败，复用采集事实修正；失败后最多重试两次',
                                     data={**info, 'reason': str(error)[:180], 'budget_ms': budget_ms,
                                           'retry': attempt + 1, 'retry_limit': ATTEMPT_LIMIT - 1,
                                           'transport_timings': list(transport_timings)})
            if cancelled and cancelled():
                raise EngineError('角色请求已取消')
            self._last_success, self._last_error = datetime.now(timezone.utc).isoformat(), None
            elapsed = round((time.monotonic() - started) * 1000, 3)
            answer_path = directory / ('answer-' + request_id + '.json')
            answer_path.write_text(json.dumps(answer, ensure_ascii=False))
            message = answer.get('summary', '')
            if role == 'navigator' and not (answer.get('data') or {}).get('goal_reached'):
                page_type = ((answer.get('data') or {}).get('page') or {}).get('page_type')
                page_name = {'SEARCH_RESULTS': '搜索结果', 'HOME': '首页', 'PRODUCT_DETAIL': '商品详情',
                             'SEARCH_INPUT': '搜索输入页', 'OFFER_PANEL': '优惠面板', 'CART': '购物车'}.get(page_type, '待确认页面')
                message = '当前在%s；导航建议已生成，执行及目标页面仍待核实' % page_name
            self.store.event(task_id, 'ROLE_END', role=role, step_id=request_id, status=answer['status'], duration_ms=elapsed,
                             message=message, data={**info, 'status': answer['status'],
                             'output': answer, 'output_ref': str(answer_path), 'usage': response.get('usage'),
                             'experiences': selected, 'image_transforms': transforms,
                             'model': self.worker_model, 'process_ms': elapsed,
                             'local_prepare_ms': local_prepare_ms, 'transport_timings': transport_timings,
                             'output_mode': 'json_schema', 'strict': True, 'collection_usage': collection_usage,
                             'web_search': research, 'search_sources': self.research_sources(task_id) if research else []})
            return answer
        except Exception as error:
            interrupted = bool(CANCELLED_REQUEST.search(str(error)) or cancelled and cancelled())
            message = '任务已暂停或取消，本次只读请求已中止' if interrupted else '模型请求失败：' + str(error)[:240]
            error_kind = getattr(error, 'error_kind', None) or ('output_contract' if locals().get('schema_error') else
                    'transport' if TRANSIENT_TRANSPORT.search(str(error)) else 'request')
            if not interrupted:
                self._last_error = message
                self._last_error_kind = error_kind
            self.store.event(task_id, 'ROLE_END', role=role, step_id=request_id,
                             status='CANCELLED' if interrupted else 'FAILED', message=message,
                             data={'request_id': request_id, 'subtask': input_data.get('subtask'), 'error_kind': error_kind,
                                   'transport_timings': locals().get('transport_timings', [])},
                             duration_ms=(time.monotonic() - started) * 1000)
            wrapped = EngineError(message)
            wrapped.error_kind = error_kind
            raise wrapped from error
        finally:
            with self._lock:
                self._active.pop(request_id, None)
            self._slots.release()


# Compatibility for replay fixtures and earlier imports; live runtime uses the
# provider-neutral engine name and records each transport's actual provider.
QwenEngine = MobileModelEngine


def seed_pc_search_profiles(visual_profiles, bundle_text, serial='android-local'):
    """Import verified PC markers under the local device key; matching stays strict."""
    import base64
    import io
    import re
    from PIL import Image
    bundle = json.loads(bundle_text)
    if bundle.get('format') != 1:
        raise ValueError('Unsupported PC search profile format')
    root = visual_profiles.root
    digest = hashlib.sha256(bundle_text.encode()).hexdigest()
    marker = root / 'pc-seed-set.json'
    if marker.is_file() and json.loads(marker.read_text()).get('sha256') == digest:
        return
    root.mkdir(parents=True, exist_ok=True)
    with visual_profiles.lock:
        index = visual_profiles._index()
        count = 0
        for item in bundle['profiles']:
            if item['package'] not in {'com.taobao.taobao', 'com.tmall.wireless', 'com.jingdong.app.mall'}:
                raise ValueError('Unsupported profile app')
            if item['page_type'] not in {'HOME', 'SEARCH_INPUT'} or len(item['markers']) < 2:
                raise ValueError('Incomplete search control proof')
            width, height = item['width'], item['height']
            if type(width) is not int or type(height) is not int or width <= 0 or height <= 0:
                raise ValueError('Invalid profile geometry')
            x, y = item['click']['x'], item['click']['y']
            if not (type(x) is int and type(y) is int and 0 <= x < width and 0 <= y < height):
                raise ValueError('Invalid profile click')
            for control in item['markers']:
                name, box = control['image'], control['bounds']
                if not re.fullmatch(r'[0-9a-f]{64}\.png', name) or len(box) != 4 or not all(type(v) is int for v in box):
                    raise ValueError('Invalid control marker')
                if not (0 <= box[0] < box[2] <= width and 0 <= box[1] < box[3] <= height
                        and box[2] - box[0] <= 128 and box[3] - box[1] <= 128):
                    raise ValueError('Invalid control marker bounds')
                packed = bundle['images'][name]
                data = base64.b64decode(packed['data'], validate=True)
                if hashlib.sha256(data).hexdigest() != packed['sha256']:
                    raise ValueError('Control marker checksum mismatch')
                with Image.open(io.BytesIO(data)) as picture:
                    if picture.size != (box[2] - box[0], box[3] - box[1]):
                        raise ValueError('Control marker geometry mismatch')
                (root / name).write_bytes(data)
            key = '|'.join(map(str, (serial, item['package'], width, height, item['page_type'])))
            profile = {'format': 1, 'key': key, 'page_type': item['page_type'], 'platform': item['platform'],
                       'source_observation_id': 'verified-pc-' + item['source_profile'],
                       'markers': item['markers'], 'click': item['click']}
            profile_id = hashlib.sha256(json.dumps(profile, sort_keys=True).encode()).hexdigest()
            (root / (profile_id + '.json')).write_text(json.dumps(profile, ensure_ascii=False))
            previous = index.get(key) or []
            if isinstance(previous, str):
                previous = [previous]
            index[key] = (previous + ([profile_id] if profile_id not in previous else []))[:4]
            count += 1
        (root / 'index.json').write_text(json.dumps(index, ensure_ascii=False))
        marker.write_text(json.dumps({'sha256': digest, 'profiles': count}))


CLAIM_INTENTS = {'CLAIM_PROMOTION', 'CLAIM_FREE_RED_PACKET'}
TRANSIENT_CLAIM_FAILURE = re.compile(
    r'失效|过期|领完|抢光|抢完|来晚了|无法领取|领取失败|领取异常|领取上限|已达上限|不符合.{0,6}条件|稍后再试|网络异常|系统繁忙|活动太火爆')
# A success popup often also says "x天后过期" or "有效期"; it is not a failure.
TRANSIENT_CLAIM_SUCCESS = re.compile(r'领取成功|成功领取|已领取|已收下|收下成功|已到账|已存入|已放入|已发放')
# Shop window text must itself be about a claim; toasts are gated by timing.
TRANSIENT_CLAIM_CONTEXT = re.compile(r'红包|领|券|优惠|抢|活动|补贴')
# Transient feedback is attributed to a claim only shortly after it was sent.
CLAIM_FEEDBACK_WINDOW_MS = 20000
SHOP_PACKAGES = {'com.taobao.taobao', 'com.tmall.wireless', 'com.jingdong.app.mall'}
HOME_READY_WAIT_S = 1.5
SHOP_FOREGROUND_WAIT_S = 4.0


def claim_identity(observation, page, action):
    """Stable name for one claim entry, independent of task stage."""
    package = observation.get('package') or ''
    intent = action.get('native_intent') or ''
    if intent == 'CLAIM_PROMOTION':
        label = (page.get('promotion_claim') or {}).get('label') or action.get('target_text') or ''
        return '|'.join([package, intent, label] + sorted(str(v) for v in page.get('promotion_identity') or []))
    width, height = max(1, observation.get('width') or 1), max(1, observation.get('height') or 1)
    x, y = action.get('x'), action.get('y')
    cell = '%s,%s' % (x * 10 // width, y * 20 // height) if type(x) is int and type(y) is int else '?'
    return '|'.join([package, intent, action.get('target_text') or '', cell])


def page_claim_identity(observation, page):
    if page.get('promotion_claim'):
        claim = page['promotion_claim']
        return claim_identity(observation, page, {'native_intent': 'CLAIM_PROMOTION', 'target_text': claim.get('label')})
    if page.get('verified_free_red_packet') is True:
        found = [n for n in page.get('landmarks', []) if n.get('label') == '领取免费红包']
        if len(found) == 1:
            return claim_identity(observation, page, {'native_intent': 'CLAIM_FREE_RED_PACKET', 'target_text': '领取免费红包',
                                                      'x': found[0].get('x'), 'y': found[0].get('y')})
    return None


# Phone-side refusals that sent nothing and are cleared by a fresh observation.
MOBILE_RECOVERABLE_REJECTIONS = {'observation_foreground_unverified', 'input_target_changed', 'screen_not_ready',
                                 'observation_not_current', 'observation_consumed', 'stale_observation',
                                 'android_precheck_failed'}
SHOP_PLATFORMS = {'TAOBAO_FAMILY', 'JD'}


def mobile_runtime_type(base, bridge):
    from guided_shopping import GuidedShopping
    from retry_policy import ATTEMPT_LIMIT, ledger_for
    class MobileRuntime(GuidedShopping, base):
        def observe(self, task_id=None):
            task = self.store.get_task(task_id or self._active_task_id) or {}
            active = self.store.get_task(self._active_task_id) if self._active_task_id and self._active_task_id!=task_id else None
            if any((item.get('context') or {}).get('guided') for item in (task,active or {})):
                raise RuntimeError('请在购物 App 的任务悬浮窗选择「截当前页一次并分析」')
            return super().observe(task_id)

        def _local_operation(self, task_id, context, observation, recognized, facts):
            recognized = {**(recognized or {}), 'promotion_claim': None, 'verified_free_red_packet': False}
            data = super()._local_operation(task_id, context, observation, recognized, facts)
            action = (data or {}).get('action') or {}
            if ((facts or {}).get('navigation_intent') == 'CLOSE_OFFERS'
                    and (recognized or {}).get('page_type') == 'OFFER_PANEL'
                    and action.get('native_intent') == 'CLOSE_PANEL'):
                data = copy.deepcopy(data)
                closes = [n for n in (recognized or {}).get('landmarks', []) if re.search(r'关闭.*优惠|优惠.*关闭', n.get('label', ''))]
                target = next((t for t in observation.get('targets', []) if t.get('id') == action.get('target_id')), {})
                if (action.get('type') == 'tap' and action.get('target_id')
                        and re.fullmatch(r'关闭|关闭优惠|收起|×|✕', str(target.get('text') or '').strip())):
                    return data
                data['action'] = ({'type': 'tap', 'native_intent': 'CLOSE_PANEL',
                                   'x': closes[0]['x'], 'y': closes[0]['y'],
                                   'target_text': '关闭优惠面板', 'expected_effect': 'product detail'} if len(closes) == 1 else
                                  {'type': 'back', 'native_intent': 'CLOSE_PANEL',
                                   'target_text': '返回商品详情', 'expected_effect': 'product detail'})
            return data

        @property
        def _claim_sent(self):
            if '_mobile_claim_sent' not in self.__dict__:
                self.__dict__['_mobile_claim_sent'] = {}
            return self.__dict__['_mobile_claim_sent']

        @staticmethod
        def _recent(record, now_ms=None):
            now_ms = time.time() * 1000 if now_ms is None else now_ms
            if record and now_ms - record['at_ms'] <= CLAIM_FEEDBACK_WINDOW_MS:
                return record
            return None

        def _execute(self, task_id, context, generation, action, observation, goal, *args, **kwargs):
            if action.get('native_intent') in CLAIM_INTENTS:
                raise RuntimeError('红包和优惠券仅记录，禁止自动点击领取')
            return super()._execute(task_id, context, generation, action, observation, goal, *args, **kwargs)

        def _handle_unconfirmed_action(self, task_id, context, generation, action, observation, goal, action_facts,
                                       proposal, before, result, *args):
            error = result.get('error')
            stage = context['runtime'].get('stage')
            if not result.get('sent') and error == 'manual_owner':
                # The phone side released control (service lost, workbench opened).
                # Persist that as a pause rather than a handoff about this action.
                self._check(task_id, generation)
                from runtime import _Interrupted
                base.control(self, task_id, {'action': 'pause'})
                raise _Interrupted()
            if not result.get('sent') and error in MOBILE_RECOVERABLE_REJECTIONS | {'input_point_obscured'}:
                try:
                    fresh = self._capture(task_id, context['runtime']['serial'], 'refresh_mobile_rejected_action',
                                          generation=generation)
                except RuntimeError as failure:
                    fresh = None
                    context['last_observation_error'] = str(failure)
                if fresh is not None:
                    context['latest_observation'] = fresh
                if fresh is not None and error != 'input_point_obscured':
                    self.store.event(task_id, 'STALE_ACTION_REJECTED', role='runtime',
                                     message='手机端发送前拦截，按新画面继续规划，未发送旧动作',
                                     data={'sent': False, 'effect_verified': None, 'error': error,
                                           'observation_id': fresh.get('observation_id')})
                    return fresh
                if error == 'input_point_obscured':
                    self._human(task_id, context, generation, 'platform_verification', '有窗口挡住了点击位置',
                                '本次点击未发送。点击位置被其他窗口遮挡（如系统悬浮球、输入法或其他应用的悬浮窗）。'
                                '请收起遮挡后点击继续，将按新画面重新定位。', stage)
                if error == 'screen_not_ready':
                    self._human(task_id, context, generation, 'platform_verification', '请亮屏并解锁手机',
                                '手机已锁屏或息屏，本次动作未发送。请解锁并回到购物 App 后点击继续。', stage)
            return super()._handle_unconfirmed_action(task_id, context, generation, action, observation, goal,
                                                      action_facts, proposal, before, result, *args)

        @property
        def _claim_attempts(self):
            if '_mobile_claim_attempts' not in self.__dict__:
                self.__dict__['_mobile_claim_attempts'] = {}
            return self.__dict__['_mobile_claim_attempts']

        @property
        def _transient_seen(self):
            if '_mobile_transient_seen' not in self.__dict__:
                self.__dict__['_mobile_transient_seen'] = {}
            return self.__dict__['_mobile_transient_seen']

        def _new_transient_texts(self, observation):
            state = observation.get('native_state') or {}
            epoch = state.get('observerEpoch')
            items = [i for i in state.get('transientTexts') or [] if type(i.get('seq')) is int]
            if not epoch or not items:
                return []
            seen = self._transient_seen.get(epoch, 0)
            fresh = [i for i in items if i['seq'] > seen]
            self._transient_seen[epoch] = max(seen, max(i['seq'] for i in items))
            return fresh

        def _transient_claim_failure(self, observation, fresh):
            claim = self._recent(self._claim_sent.get(observation.get('task_id')))
            if not claim:
                # No claim was just sent: an ordinary "网络异常/稍后再试" toast or a
                # shop banner saying "x天后过期" says nothing about a claim.
                return None
            captured = observation.get('captured_at_ms') or time.time() * 1000
            for item in fresh:
                text = str(item.get('text') or '')
                if not TRANSIENT_CLAIM_FAILURE.search(text) or TRANSIENT_CLAIM_SUCCESS.search(text):
                    continue
                age = item.get('ageMs')
                appeared = captured - age if type(age) in (int, float) else captured
                if appeared + 300 < claim['at_ms']:
                    continue  # shown before the claim was dispatched
                if item.get('source') != 'toast' and not TRANSIENT_CLAIM_CONTEXT.search(text):
                    continue
                return item
            return None

        def _page_text(self, observation):
            texts = [str(t.get('text') or '') for t in observation.get('targets', [])]
            texts.extend(str(r.get('text') or '') for r in (self.text_reader.read(observation) or {}).get('records', []))
            return ''.join(texts)

        def _promotion_failure(self, observation):
            if self._promotion_received(observation):
                return None
            failure = super()._promotion_failure(observation)
            fresh = self._new_transient_texts(observation)
            page = self._fast_page(observation) or {}
            if failure:
                # The PC check matches any page mentioning a coupon and "过期/失效",
                # including validity notes in an offer panel and "x天后过期" in a
                # success popup. Count it only for a recognized failure popup or
                # right after this task's own claim, and never on a success message.
                if page.get('promotion_received') is True or TRANSIENT_CLAIM_SUCCESS.search(self._page_text(observation)):
                    failure = None
                elif not (page.get('promotion_failed') is True
                          or self._recent(self._claim_sent.get(observation.get('task_id')))):
                    failure = None
            if failure:
                return failure
            hit = self._transient_claim_failure(observation, fresh)
            if hit:
                self.store.event(observation.get('task_id'), 'TRANSIENT_FEEDBACK', role='runtime',
                                 message='动作后出现的短暂提示：' + str(hit.get('text'))[:80],
                                 data={'observation_id': observation.get('observation_id'), 'source': hit.get('source'),
                                       'seq': hit.get('seq'), 'age_ms': hit.get('ageMs')})
                return '领取后提示“%s”，跳过领取并继续原步骤' % str(hit.get('text'))[:40]
            return None

        def _promotion_received(self, observation):
            claim = self._recent(self._claim_sent.get(observation.get('task_id')))
            if not claim:
                return False
            if (self._fast_page(observation) or {}).get('promotion_received') is True:
                return True
            if not claim.get('success_was_visible') and TRANSIENT_CLAIM_SUCCESS.search(self._page_text(observation)):
                return True
            captured = observation.get('captured_at_ms') or time.time() * 1000
            for item in (observation.get('native_state') or {}).get('transientTexts') or []:
                age = item.get('ageMs')
                if (type(age) in (int, float) and 0 <= age <= CLAIM_FEEDBACK_WINDOW_MS
                        and captured - age + 300 >= claim['at_ms']
                        and TRANSIENT_CLAIM_SUCCESS.search(str(item.get('text') or ''))):
                    return True
            return False

        def _record_promotion_received(self, task_id, context, generation):
            claim = self._claim_sent.pop(task_id, None) or {}
            identity = claim.get('identity')
            received = context.setdefault('received_promotion_identities', [])
            if identity and identity not in received:
                received.append(identity)
                self._save(task_id, context, generation)

        def _skip_promotion_claim(self, task_id, context, generation, observation, reason):
            # Prefer the claim actually sent (or proposed) just now; an old
            # record must not attach this failure to a different packet.
            sent = self._recent(self._claim_sent.pop(task_id, None))
            pending = self._recent(self._claim_attempts.pop(task_id, None))
            # Only an entry this task actually tried is excluded for the whole task;
            # the kernel still skips claims for the current step.
            identity = (sent or {}).get('identity') or (pending or {}).get('identity')
            identities = context.setdefault('skipped_promotion_identities', [])
            if identity and identity not in identities:
                identities.append(identity)
                self._save(task_id, context, generation)
            return super()._skip_promotion_claim(task_id, context, generation, observation, reason)

        def _drive(self, task_id, context, generation, goal, facts=None, max_steps=8,
                   stop_at_page=None, initial_observation=None):
            facts = facts or {}
            state = context['runtime']
            side = state.get('side', 'SOURCE').lower()
            prepared_key = side + '_mobile_search_entry_prepared'
            if (state.get('stage') == 'side_start' and facts.get('navigation_intent') == 'SEARCH'
                    and not context.get(prepared_key)
                    and not ((context.get('user_guidance') or {}).get('stage') == state.get('stage')
                             and (context.get('user_guidance') or {}).get('side') == state.get('side'))):
                observation = initial_observation or self._capture(task_id, state['serial'],
                    'prepare_mobile_global_search', generation=generation)
                initial_observation = self._execute(task_id, context, generation,
                    {'type': 'open_app', 'platform': facts.get('platform') or context.get(side + '_platform'),
                     'search_home': True, 'target_text': '打开本次平台的首页搜索入口',
                     'expected_effect': 'The shopping home page is visible for this new global search'},
                    observation, goal, action_facts=facts, defer_navigation_review=True)
                waits = backs = reopened = 0
                while True:
                    page = self._fast_page(initial_observation) or {}
                    if any(o.get('blocking') for o in page.get('overlays', [])):
                        initial_observation = self._settle_page_popups(task_id, context, generation, initial_observation)
                        page = self._fast_page(initial_observation) or {}
                        if any(o.get('blocking') for o in page.get('overlays', [])):
                            self._human(task_id, context, generation, 'platform_verification', '首页弹窗尚未关闭',
                                '尚未确认可点击的领取或关闭按钮，已停止重复返回。请处理当前弹窗后继续。', state['stage'])
                    if page.get('page_type') == 'HOME':
                        from native_navigation import home_search_obscured
                        if waits < 2 and home_search_obscured(initial_observation):
                            waits += 1
                            time.sleep(HOME_READY_WAIT_S)
                            initial_observation = self._capture(task_id, state['serial'],
                                'wait_home_search_unobscured', generation=generation)
                            continue
                        break
                    package = (initial_observation or {}).get('package')
                    if package and package not in SHOP_PACKAGES and reopened < 1:
                        # The app was left (for example a back on its splash
                        # screen); open it again instead of pressing back outside.
                        reopened += 1
                        initial_observation = self._execute(task_id, context, generation,
                            {'type': 'open_app', 'platform': facts.get('platform') or context.get(side + '_platform'),
                             'search_home': True, 'target_text': '重新打开本次平台首页',
                             'expected_effect': 'The shopping home page is visible for this new global search'},
                            initial_observation, goal, action_facts=facts, defer_navigation_review=True)
                        continue
                    if page.get('page_type') in {None, 'UNKNOWN', 'SPLASH', 'LOADING'} and waits < 2:
                        # A cold start shows a splash/ad first; back would quit the app.
                        waits += 1
                        time.sleep(HOME_READY_WAIT_S)
                        initial_observation = self._capture(task_id, state['serial'], 'wait_shop_home_ready',
                                                            generation=generation)
                        continue
                    if backs >= 4 or (package and package not in SHOP_PACKAGES):
                        self._human(task_id, context, generation, 'platform_verification', '尚未回到购物首页',
                            '已尝试返回当前平台首页，请检查手机页面后继续本次搜索。', state['stage'])
                    # Some shops keep chat/detail inside the launcher Activity;
                    # CLEAR_TOP alone then restores that page. Back is local,
                    # bounded, and applies only to a known in-app page.
                    backs += 1
                    initial_observation = self._execute(task_id, context, generation,
                        {'type': 'back', 'native_intent': 'RETURN_SEARCH_HOME', 'target_text': '返回购物首页',
                         'expected_effect': 'Return toward this platform home before starting the new search'},
                        initial_observation, goal, defer_navigation_review=True)
                context[prepared_key] = True
                self._save(task_id, context, generation)
            return super()._drive(task_id, context, generation, goal, facts, max_steps,
                                  stop_at_page, initial_observation)

        def control(self, task_id, payload):
            if payload.get('action') == 'retry_step':
                from guided_retry import retry_failed_step
                return retry_failed_step(self, task_id, payload.get('token'))
            # Restore the existing page before explicit human handoff resumes.
            with self._condition:
                previous = self.store.get_task(task_id) or {}
                if isinstance(previous,dict) and (previous.get('context') or {}).get('guided'):
                    if payload.get('action')=='guided_step':
                        return self._guide_control(previous,payload)
                    if payload.get('action') not in {'pause','resume','cancel'}:
                        raise ValueError('请使用当前购物步骤的明确操作')
                    if payload.get('action')=='resume' and (previous.get('manual_request') or {}).get('type') == 'conversation_clarification':
                        raise ValueError('请先在聊天输入框补充需求')
                    if (payload.get('action')=='resume' and previous['status'] in {'PAUSED','ERROR'}
                            and not (previous.get('conversation') or {}).get('pending')):
                        from guided_shopping import platform_result_saved
                        if (platform_result_saved(previous['context'])
                                and previous['context']['guided'].get('cart_observation_requested')):
                            return self._finish_saved_comparison(previous)
                        self._guide_restore(previous)
                    updated = super().control(task_id,payload)
                    if payload.get('action') == 'resume' and not (previous.get('conversation') or {}).get('pending'):
                        self._resume_readings(task_id)
                    return updated
                if task_id in getattr(self,'_legacy_at_start',()) and payload.get('action') not in {'pause','cancel'}:
                    raise ValueError('这是旧版自动购物任务，记录已保留。请新建任务使用站内选品交接。')
                goal_handoff = (previous.get('manual_request') or {}).get('type') == 'choose_product_goal'
                result = super().control(task_id, payload)
                stage = ((result.get('context') or {}).get('runtime') or {}).get('stage')
                # Demand and reports run without the shop; a not-yet-chosen
                # platform (AUTO) must not open Taobao by default.
                report_only = stage in {'platform_review', 'finish_platform', 'demand'}
                if (not goal_handoff and not report_only and result.get('platform') in SHOP_PLATFORMS
                        and payload.get('action') in {'choose', 'continue', 'resume', 'compare_next'}
                        and result.get('status') == 'QUEUED'):
                    try:
                        expected_package = 'com.jingdong.app.mall' if result.get('platform') == 'JD' else 'com.taobao.taobao'
                        foreground = (_rpc(bridge, 'state').get('state') or {}).get('packageName')
                        restore_ticket = None
                        restored = {}
                        if foreground != expected_package:
                            restore_ticket = ledger_for(self).reserve(task_id, {'kind': 'restore_shop', 'platform': result['platform']})
                            restored = _rpc(bridge, 'restore_shop', {'platform': result.get('platform')})
                        deadline = time.monotonic() + SHOP_FOREGROUND_WAIT_S
                        checks = 0
                        while foreground != expected_package and checks < ATTEMPT_LIMIT:
                            checks += 1
                            time.sleep(0.5)
                            foreground = (_rpc(bridge, 'state').get('state') or {}).get('packageName')
                            if foreground == expected_package:
                                break
                            if time.monotonic() >= deadline:
                                raise RuntimeError('shop not foreground: %s' % foreground)
                        if foreground != expected_package:
                            raise RuntimeError('shop not foreground: %s' % foreground)
                        ledger_for(self).confirm(task_id, restore_ticket)
                        if restored.get('launched'):
                            time.sleep(0.5)
                    except Exception:
                        super().control(task_id, {'action': 'pause'})
                        raise RuntimeError('尚未回到购物平台，进度已暂停。请打开本次平台后恢复。')
                    runtime_state = ((result.get('context') or {}).get('runtime') or {})
                    if runtime_state.get('stage') == 'open_candidate' and not runtime_state.get('restart_requires_observation'):
                        # The user spent time in DealPilot; the shop may have been
                        # reclaimed and relaunched at home. Re-check the result
                        # list before opening the chosen product.
                        context = copy.deepcopy(result['context'])
                        context['runtime']['restart_requires_observation'] = True
                        result = self.store.update_task(task_id, {'context': context})
                return result
    return MobileRuntime


def deployment_info(manifest, model, build_info=None):
    """Report the commits that were actually built, plus the PC kernel provenance."""
    build_info = build_info or {}
    components = manifest.get('component_commits') or {}
    source = manifest['commits']
    return {'backend_commit': build_info.get('backend_commit') or source['DealPilot-Backend'],
            'algorithm_commit': components.get('algorithm') or source['DealPilot-Algorithm'],
            'frontend_commit': components.get('frontend') or source['DealPilot-Frontend'],
            'app_version': build_info.get('version_name'),
            'kernel_source_commits': dict(source), 'kernel_local_patches': list(manifest.get('local_patches') or []),
            'kernel_id': manifest['kernel_id'], 'api_version': 1,
            'model': model, 'platform': 'ANDROID', 'desktop_required': False}


def start(kernel_path, data_path, bridge, token, search_profiles=None, build_info=None):
    global _host
    if _host:
        return json.dumps(_host['info'])
    kernel, data = Path(kernel_path), Path(data_path)
    manifest = json.loads((kernel / 'manifest.json').read_text())
    for relative, expected in manifest['files'].items():
        if hashlib.sha256((kernel / relative).read_bytes()).hexdigest() != expected:
            raise RuntimeError('PC kernel checksum mismatch: ' + relative)
    algorithm = kernel / 'DealPilot-Algorithm'
    os.environ['DEALPILOT_ALGORITHM_DIR'] = str(algorithm)
    sys.path.insert(0, str(kernel / 'DealPilot-Backend'))
    sys.path.insert(0, str(algorithm))
    from store import Store
    from runtime import Runtime
    import adb
    import server
    from event_device import targets_for_state
    store = Store(data / 'tasks', data / 'experience-library')
    engine = MobileModelEngine(store, algorithm, manifest, bridge)
    device = _device_type(adb, targets_for_state)(store.data_dir, bridge)
    MobileRuntime = mobile_runtime_type(Runtime, bridge)
    runtime = MobileRuntime(store, store.data_dir, engine=engine, device=device,
                      text_reader=AndroidTextReader(bridge), execution_profile='pc_fused_v1')
    runtime._legacy_at_start = {task['id'] for task in store.list_tasks(archived=None) if not (task.get('context') or {}).get('guided')
                                and task.get('mode','LIVE_WORKFLOW')=='LIVE_WORKFLOW'}
    if search_profiles:
        seed_pc_search_profiles(runtime.visual_profiles, str(search_profiles))

    from quick_shopping import dispatch as quick_dispatch

    class SessionHandler(server._Handler):
        def _get(self, path, segments, query):
            if path == '/api/quick-shopping':
                return self._json(*quick_dispatch(bridge, runtime, {'action': 'status'}))
            return super()._get(path, segments, query)

        def _post(self, path, segments):
            if path == '/api/quick-shopping':
                if self.headers.get('X-DealPilot-Quick') != '1':
                    raise server.RequestError(403, 'explicit_quick_request_required')
                return self._json(*quick_dispatch(bridge, runtime, self._body()))
            return super()._post(path, segments)

        def _guard(self):
            super()._guard()
            cookies = dict(pair.strip().split('=', 1) for pair in self.headers.get('Cookie', '').split(';') if '=' in pair)
            if not hmac.compare_digest(cookies.get('dp_mobile_session', ''), str(token)):
                raise server.RequestError(403, 'mobile_session_required', 'Open this workbench inside DealPilot Mobile')

    http = server.make_server(store, runtime, port=0, frontend_dir=kernel / 'DealPilot-Frontend')
    http.RequestHandlerClass = SessionHandler
    http.deployment = deployment_info(manifest, engine.worker_model,
                                      json.loads(str(build_info)) if build_info else None)
    thread = threading.Thread(target=http.serve_forever, name='mobile-loopback-ui', daemon=True)
    thread.start()
    info = {'url': 'http://127.0.0.1:%s' % http.server_port, 'deployment': http.deployment}
    _host = {'info': info, 'runtime': runtime, 'store': store, 'server': http, 'engine': engine}
    for task in store.list_tasks():
        if (task.get('context') or {}).get('guided_readings'):
            runtime._resume_readings(task['id'])
    # Register restored readers before retention can consider their files idle.
    threading.Thread(target=lambda: _prune_old_evidence(store, runtime=runtime),
                     name='mobile-evidence-prune', daemon=True).start()
    return json.dumps(info)


def _overlay_task(task):
    if not task or task.get('status') in {'COMPLETED','CANCELLED'}:
        return None
    context = task.get('context') or {}
    state = context.get('runtime') or {}
    side = str(state.get('side') or task.get('side') or 'SOURCE').lower()
    candidate = context.get(side + '_selected_candidate') or {}
    demand = context.get('demand') or {}
    progress = context.get(side + '_detail_offer_progress') or {}
    guided = context.get('guided')
    if guided:
        if guided.get('overlay_active') is False:
            return None
        from guided_shopping import STEPS, comparison_finished
        if task.get('status') == 'COMPLETED' and comparison_finished(context):
            # Also retires watches from results saved before the completion fix.
            return None
        from guided_user_cart import POLICY as cart_policy
        from guided_retry import retry_capability
        return {**{k:task.get(k) for k in ('id','status','side','phase','platform','manual_request','error')},
                'guided':True,'stage':guided['step'],'step':STEPS.get(guided.get('resume_step') if guided['step']=='blocked' else guided['step'],1),
                'retry_current_step':retry_capability(task),
                'title':guided.get('title') or guided.get('query') or '站内购物',
                'message':guided.get('message','AI 正在联网理解购买需求'),'image_note':guided.get('image_note',''),
                'background_note':guided.get('background_note',''),'cart_summary':guided.get('cart_summary',''),
                'offer_preview':((guided.get('offers') or [{}])[0].get('text') or
                                 ('优惠识别中' if guided.get('offer_status') == 'pending' else '')),
                'result_actions':guided.get('result_actions'),'cart_facts':guided.get('cart_ref') is not None,
                'quote_status': (task.get('result') or {}).get('quote_status'),
                'cart_signature':guided.get('cart_signature',''), 'cart_selection_owner':guided.get('cart_selection_owner'),
                'cart_observing':guided.get('cart_observing',False), 'cart_capture_binding':guided.get('cart_capture_binding'),
                'cart_observe_min_interval_ms':cart_policy['observe_min_interval_ms'],
                'alert':((guided.get('cart') or {}).get('threshold') or {}).get('text','')}
    return {**{k: task.get(k) for k in ('id', 'status', 'phase', 'side', 'platform', 'manual_request', 'error')},
            'title': candidate.get('title') or demand.get('product_goal') or (task.get('input') or {}).get('text') or '当前购物任务',
            'stage': state.get('stage'),
            'offer_stage': progress.get('stage') if state.get('stage') == 'detail_offer' else None}


OVERLAY_RECENT_S = 30 * 60
_overlay_cache = {'at': 0.0, 'task_id': None}


def _recent_task_id(store, now=None):
    """The task the user most likely needs to hear about: recently updated and not done.

    A failed task stays visible so the user learns that it stopped; tasks left
    paused long ago do not take over the overlay.
    """
    now = time.time() if now is None else now
    best = None
    for task in store.list_tasks():
        try:
            updated = datetime.fromisoformat(str(task.get('updated_at')).replace('Z', '+00:00')).timestamp()
        except ValueError:
            continue
        if now - updated <= OVERLAY_RECENT_S and (best is None or updated > best[0]):
            best = (updated, task['id'], task.get('status'))
    # A completed newest task closes the overlay session; do not resurrect an
    # older paused/error task merely because the user opens a shopping app.
    return best[1] if best and best[2] not in {'CANCELLED','COMPLETED'} else None


def _prune_old_evidence(store, days=EVIDENCE_RETENTION_DAYS, now=None, runtime=None):
    """Drop screenshots of tasks finished more than ``days`` ago; keep their JSON records."""
    from contextlib import nullcontext
    from task_cleanup import IMAGE_SUFFIXES, task_directory
    now = time.time() if now is None else now
    removed = 0
    for summary in store.list_tasks(archived=None):
        # Same condition -> store order used by readers/control. A list snapshot
        # alone cannot authorize deletion after the task has resumed.
        with (runtime._condition if runtime is not None else nullcontext()), store._lock:
            task = store.get_task(summary['id'])
            if not task or task['status'] not in ('COMPLETED', 'CANCELLED', 'ERROR'):
                continue
            task_id, context = task['id'], task.get('context') or {}
            if runtime is not None and (
                    task_id in {getattr(runtime, '_active_task_id', None), getattr(runtime, '_running_task_id', None)}
                    or task_id in getattr(runtime, '_queue', ()) or task_id in getattr(runtime, '_archiving', ())
                    or any(not ids or task_id in ids for ids in getattr(runtime, '_background_tasks', {}).values())
                    or any(key[0] == task_id for key in getattr(runtime, '_reading_jobs', ()))
                    or any(key[0] == task_id for key in getattr(runtime, '_interpretation_jobs', ()))):
                continue
            if (any(reading.get('state') == 'pending' for readings in context.get('guided_readings', {}).values()
                    for reading in readings.values()) or any(
                    (job.get('result') or {}).get('state') == 'pending'
                    for job in context.get('offer_interpretations', {}).values())):
                continue
            try:
                updated = datetime.fromisoformat(str(task.get('updated_at')).replace('Z', '+00:00')).timestamp()
                if now - updated < days * 86400:
                    continue
                directory = task_directory(store, task_id)
            except (ValueError, TypeError, OSError):
                continue
            if not directory.is_dir():
                continue
            names = []
            for image in directory.iterdir():
                if image.suffix.lower() not in IMAGE_SUFFIXES or image.is_symlink() or not image.is_file():
                    continue
                try:
                    image.unlink()
                    names.append(image.name)
                except OSError:
                    # A failed file remains for the next retention attempt.
                    continue
            if names:
                from store import _json
                old = (task.get('evidence_expired') or {}).get('names', [])
                task['evidence_expired'] = {
                    'at': datetime.fromtimestamp(now, timezone.utc).isoformat(), 'names': sorted(set(old + names))}
                # Maintenance must not make an old ERROR task look recently
                # active (and resurrect its overlay), or reset its retention age.
                task['revision'] += 1
                with store._db:
                    store._db.execute('BEGIN IMMEDIATE')
                    store._db.execute('UPDATE tasks SET data_json=? WHERE id=?', (_json(task), task_id))
                # A diagnostic failure must not roll back the durable marker
                # after its files have already been removed.
                try:
                    store.event(task_id, 'EVIDENCE_EXPIRED', message='过期截图已清理，文字结果保留',
                                data={'removed_count': len(names), 'retention_days': days})
                except Exception:
                    pass
                removed += len(names)
    return removed


def workbench_entered(expected_task_id=None):
    """Returning to DP relinquishes shopping control; leaving DP never resumes it."""
    if not _host: return json.dumps({'paused':False,'reason':'not_ready'})
    runtime,store=_host['runtime'],_host['store']
    with runtime._condition:
        task=store.get_task(runtime._active_task_id) if runtime._active_task_id else None
        if not task: return json.dumps({'paused':False,'reason':'no_active_task'})
        if expected_task_id and str(expected_task_id)!=task['id']:
            return json.dumps({'paused':False,'reason':'task_changed'})
        guide=(task.get('context') or {}).get('guided') or {}
        step=guide.get('step')
        # Demand/replies and processing already captured evidence can stay in DP.
        if (not guide or task['status'] in {'PAUSED','COMPLETED','CANCELLED','ERROR'}
                or (task.get('conversation') or {}).get('pending')
                or step in {'demand','confirm_demand','finish','result'}
                or guide.get('overlay_active') is False
                or (guide.get('cart_ref') and step in {'cart_review','cart_reading'})):
            return json.dumps({'paused':False,'task_id':task['id'],'reason':'no_shop_execution'})
        runtime.control(task['id'],{'action':'pause'})
        store.event(task['id'],'WORKBENCH_PAUSED',message='已回到 DealPilot，购物操作已暂停，需明确恢复')
        return json.dumps({'paused':True,'task_id':task['id'],'reason':'returned_to_dp'})


def status():
    if not _host:
        return json.dumps({'ready': False})
    runtime, store = _host['runtime'], _host['store']
    current = runtime.status()
    active = current.get('active_task_id')
    if active:
        _overlay_cache.update(at=time.monotonic(), task_id=active)
    if not active and time.monotonic() - _overlay_cache['at'] > 5:
        _overlay_cache.update(at=time.monotonic(), task_id=_recent_task_id(store))
    task = store.get_task(active or _overlay_cache['task_id']) if (active or _overlay_cache['task_id']) else None
    return json.dumps({'ready': True, 'active_task_id': active, 'queued_task_ids': current.get('queued_task_ids', []),
                       'task': _overlay_task(task),
                       'active_roles': [call for call in (current.get('engine') or {}).get('active_roles', [])
                                        if task and call.get('task_id') == task['id']]})


def control_active(action):
    state = json.loads(status())
    task = state.get('task')
    if task:
        _host['runtime'].control(task['id'], {'action': str(action)})
    return status()


def control_task(task_id, action):
    """Bind a floating-window action to the task the user actually saw."""
    action = str(action)
    if action not in {'pause', 'resume', 'cancel'}:
        raise ValueError('不支持的任务操作')
    _host['runtime'].control(str(task_id), {'action': action})
    return status()


def retry_current_step(task_id, token):
    """A native retry is bound to the displayed failure, separate from resume."""
    _host['runtime'].control(str(task_id), {'action': 'retry_step', 'token': token})
    return status()


def message_task(task_id, request_id, text):
    """Submit native-overlay text through the same conversation entry as /messages.

    The overlay must first obtain a persisted pause (or an already stopped error).
    The existing runtime handles
    generation invalidation, request idempotency, five-round history and Doubao;
    this bridge never interprets text or restarts shopping itself.
    """
    def receipt(accepted, message=''):
        return json.dumps({'accepted':accepted,'task_id':task_id,'request_id':request_id,
                           'message':message},ensure_ascii=False)

    if not _host: return receipt(False,'工作台尚未就绪，请稍后重试')
    if not isinstance(task_id,str) or not task_id:
        return receipt(False,'当前任务已变化，请回 DP 查看')
    if not isinstance(request_id,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',request_id):
        return receipt(False,'消息标识无效，请重新打开输入框')
    if not isinstance(text,str) or not text.strip() or len(text)>20000:
        return receipt(False,'请输入消息，且不超过20000字')
    runtime,store=_host['runtime'],_host['store']
    with runtime._condition:
        task=store.get_task(task_id)
        if not task: return receipt(False,'当前任务已删除，请回 DP 查看')
        duplicate=any(turn.get('request_id')==request_id
                      for turn in (task.get('conversation') or {}).get('turns',[]))
        if not duplicate:
            current=runtime._active_task_id or _recent_task_id(store)
            if current!=task_id or _overlay_task(task) is None:
                return receipt(False,'当前任务已变化或结束，请回 DP 查看')
            if task.get('status') not in {'PAUSED','ERROR'}:
                return receipt(False,'请先暂停当前任务，再发送消息')
        try:
            # Duplicate requests still pass through the runtime's content-signature
            # check. A lost acknowledgement cannot append a second user message.
            runtime.conversation_message(task_id,{'text':text,'images':[],'request_id':request_id})
        except (ValueError,RuntimeError) as error:
            return receipt(False,str(error))
    return receipt(True)


def control_guided(task_id, handoff_id, choice, automatic=False):
    _host['runtime'].control(str(task_id),{'action':'guided_step','handoff_id':str(handoff_id),'choice':str(choice),
                                         'actor':'cart_observer' if automatic else 'user'})
    return status()


def stop():
    global _host
    if _host:
        _host['runtime'].close()
        _host['server'].shutdown()
        _host['server'].server_close()
        _host['store'].close()
        _host = None


def self_check():
    """Runs inside the installed APK; captures nothing and performs no phone input."""
    from PIL import Image
    from dealpilot_algorithm.quote_review import cart_review_feedback
    draft = cart_review_feedback({'target_found': True, 'quantity': 1, 'total_minor': 1199900,
                                 'selected_target_only': True, 'selected_count': 1},
        {'status': 'SUCCESS', 'conflicts': [], 'missing_fields': ['完整实际配置', '最新款身份依据'],
         'data': {'verdict': 'INSUFFICIENT', 'blocking': True, 'target_identity_supported': True,
                  'quantity_supported': True, 'total_supported': True, 'selected_target_only': True,
                  'configuration_supported': False, 'issues': ['完整配置被截断']}})
    assert draft['category'] == 'INSUFFICIENT' and not draft['conflicts']
    assert '购物车合计 ¥11,999.00' in draft['confirmed_facts']
    assert Image.new('RGB', (4, 4), 'white').getpixel((0, 0)) == (255, 255, 255)
    return json.dumps({'ok': True, 'deployment': _host['info']['deployment'],
                       'python': sys.version, 'pillow': Image.__version__, 'desktop_required': False})
