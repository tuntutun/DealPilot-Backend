"""The kernel's `bridge` when the phone is remote.

On the phone, Chaquopy used to hand the Python kernel a Kotlin `NativeBridge`
whose `request(method, json)` ran synchronously. On the server the kernel gets a
`RemoteBridge` with the same method: model calls are answered here, everything
else is queued for the phone, which long-polls for requests and posts replies.

File paths: the kernel names screenshot paths under the server's data
directory. They travel to the phone relative to that directory; the phone puts
them under its own `mobile-data` directory, so file naming (screen-<id>.png and
so on) is unchanged on both sides. A screenshot the phone captured comes back
with its reply; an image the server made (an OCR crop) goes to the phone with
the request.
"""

import base64
import itertools
import json
import threading
import time
from pathlib import Path

# Methods answered without the phone.
LOCAL = {'model', 'cancel', 'info'}
# Requests that carry a path the phone writes (screenshot) or reads (OCR).
CAPTURE = {'observe', 'guided_picture'}
READ_IMAGE = {'ocr', 'cart_offer_ocr'}
TIMEOUT_S = {'observe': 90, 'guided_picture': 90, 'guided_state': 30, 'state': 20, 'execute': 45,
             'add_selected_sku': 45, 'bind_selected_sku': 30, 'restore_shop': 30, 'show_task': 15,
             'ocr': 45, 'cart_offer_ocr': 45, 'owner': 15, 'phone_info': 15}
DEFAULT_TIMEOUT_S = 45
# A phone that has not polled for this long is treated as offline: new requests
# fail at once instead of waiting for their full timeout.
OFFLINE_AFTER_S = 40
INFO_CACHE_S = 3.0


class PhoneOffline(RuntimeError):
    pass


class PhoneChannel:
    """Request queue towards one phone, and the replies coming back."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self._cv = threading.Condition()
        self._queue = []
        self._waiting = {}      # id -> dict(reply=None)
        self._ids = itertools.count(1)
        self._delivered = {}    # id -> clock when the phone took it
        self.last_poll = None
        self.polls = 0

    def connected(self):
        with self._cv:
            return self.last_poll is not None and self.clock() - self.last_poll < OFFLINE_AFTER_S

    def call(self, method, payload, timeout=DEFAULT_TIMEOUT_S, attachment=None, timing=None):
        """Send one request and wait for its reply. Never resends a request.

        ``timing`` (a dict) receives queue_ms (until the phone took it) and
        phone_ms (from then until its reply).
        """
        with self._cv:
            if not (self.last_poll is not None and self.clock() - self.last_poll < OFFLINE_AFTER_S):
                raise PhoneOffline('手机未连接服务端：请打开 DealPilot 并保持联网')
            request_id = 'r%d' % next(self._ids)
            slot = {'reply': None}
            self._waiting[request_id] = slot
            item = {'id': request_id, 'method': method, 'payload': payload}
            if attachment is not None:
                item['image_b64'] = attachment
            self._queue.append(item)
            self._cv.notify_all()
            queued = self.clock()
            deadline = queued + timeout
            def note():
                if timing is not None:
                    taken = self._delivered.get(request_id)
                    now = self.clock()
                    timing.update(queue_ms=round(((taken or now) - queued) * 1000),
                                  phone_ms=round((now - taken) * 1000) if taken else None)
                self._delivered.pop(request_id, None)
            while slot['reply'] is None:
                remaining = deadline - self.clock()
                if remaining <= 0:
                    note()
                    self._waiting.pop(request_id, None)
                    if item in self._queue:
                        # Never delivered: nothing reached the phone.
                        self._queue.remove(item)
                        raise PhoneOffline('手机未取走请求：%s' % method)
                    raise TimeoutError('手机回执超时 (timeout)：%s' % method)
                self._cv.wait(min(remaining, 1.0))
            note()
            self._waiting.pop(request_id, None)
            return slot['reply']

    def poll(self, wait_s=20.0):
        """Called by the phone; returns pending requests, waiting up to wait_s for one."""
        with self._cv:
            self.last_poll = self.clock()
            self.polls += 1
            self._cv.notify_all()
            deadline = self.clock() + wait_s
            while not self._queue:
                remaining = deadline - self.clock()
                if remaining <= 0:
                    break
                self._cv.wait(min(remaining, 1.0))
                self.last_poll = self.clock()
            items, self._queue = self._queue, []
            taken = self.clock()
            for item in items:
                self._delivered[item['id']] = taken
            return items

    def reply(self, request_id, reply):
        with self._cv:
            slot = self._waiting.get(request_id)
            if slot is None:
                return False  # late reply for a request that already timed out
            slot['reply'] = reply
            self._cv.notify_all()
            return True


class RemoteBridge:
    def __init__(self, channel, ark, data_root, logger=None):
        self.channel, self.ark, self.logger = channel, ark, logger
        self.data_root = Path(data_root).resolve()
        self._on_phone = set()          # relative paths the phone already has
        self._info = None
        self._info_at = 0.0
        self._lock = threading.Lock()

    # ---- the interface the kernel uses -------------------------------------------------
    def request(self, method, payload):
        method, data = str(method), json.loads(str(payload))
        if method == 'model':
            return json.dumps(self.ark.answer(data), ensure_ascii=False)
        if method == 'cancel':
            self.ark.cancel(data.get('task_id'))
            return json.dumps({'ok': True})
        if method == 'info':
            return json.dumps(self.info(), ensure_ascii=False)
        return self._phone(method, data)

    # ---- helpers -------------------------------------------------------------------
    def info(self):
        with self._lock:
            fresh = self._info is not None and time.monotonic() - self._info_at < INFO_CACHE_S
            phone = self._info if fresh else None
        if phone is None:
            try:
                phone = json.loads(self.channel.call('phone_info', {}, TIMEOUT_S['phone_info'])['result'])
            except (PhoneOffline, TimeoutError, ValueError, KeyError):
                phone = {'accessibility': False, 'phone_connected': False,
                         'accessibility_setup': {'registered': None, 'enabled': False, 'connected': False}}
            with self._lock:
                self._info, self._info_at = phone, time.monotonic()
        merged = {'ok': True, 'device_model': phone.get('device_model', 'Android'),
                  'accessibility': bool(phone.get('accessibility')),
                  'accessibility_setup': phone.get('accessibility_setup') or {},
                  'phone_connected': phone.get('phone_connected', True)}
        merged.update(self.ark.public_info())
        return merged

    def relative(self, path):
        resolved = Path(path).resolve()
        if self.data_root not in resolved.parents:
            raise ValueError('path outside the device data directory')
        return resolved.relative_to(self.data_root).as_posix()

    def _phone(self, method, data):
        server_path, attachment = None, None
        # Every path travels relative to the device directory, also on requests that only
        # name one (guided_state carries the path of a picture it does not take).
        if isinstance(data.get('path'), str) and data['path']:
            server_path = Path(data['path']).resolve()
            data = dict(data, path=self.relative(server_path))
            if method in READ_IMAGE and data['path'] not in self._on_phone:
                attachment = base64.b64encode(server_path.read_bytes()).decode('ascii')
        timing, started = {}, time.monotonic()
        def log(outcome, reply=None):
            # One line per phone round trip: where the time went (B6, 0.6.0).
            if not self.logger:
                return
            result = (reply or {}).get('result')
            try:
                parsed = json.loads(result) if isinstance(result, str) else {}
            except ValueError:
                parsed = {}
            diagnostics = parsed.get('capture_diagnostics') if isinstance(parsed, dict) else None
            record = {'kind': 'phone', 'method': method, 'outcome': outcome,
                      'total_ms': round((time.monotonic() - started) * 1000), **timing,
                      'upload_bytes': len((reply or {}).get('png_b64') or ''),
                      'download_bytes': len(attachment or ''),
                      'task_id': data.get('task_id') or data.get('guided_task'),
                      'error': parsed.get('error') if isinstance(parsed, dict) else None}
            if isinstance(diagnostics, dict) and diagnostics.get('stages_ms'):
                record['stages_ms'] = diagnostics['stages_ms']
            try:
                self.logger(record)
            except Exception:
                pass
        try:
            reply = self.channel.call(method, data, TIMEOUT_S.get(method, DEFAULT_TIMEOUT_S), attachment, timing)
        except PhoneOffline as error:
            log('offline')
            # Nothing reached the phone; the kernel reports it like a native failure.
            return json.dumps({'ok': False, 'error': 'MOBILE_DISCONNECTED', 'error_kind': None, 'sent': False,
                               'message': str(error)}, ensure_ascii=False)
        except TimeoutError as error:
            log('timeout')
            # Delivered but unanswered. No `sent` field: an action is "uncertain"
            # and the kernel observes again instead of replaying it.
            return json.dumps({'ok': False, 'error': 'MOBILE_TIMEOUT', 'error_kind': None,
                               'message': str(error)}, ensure_ascii=False)
        if method in CAPTURE and server_path is not None:
            png = reply.get('png_b64')
            if png:
                server_path.parent.mkdir(parents=True, exist_ok=True)
                server_path.write_bytes(base64.b64decode(png))
                self._on_phone.add(data['path'])
        elif method in READ_IMAGE and attachment is not None:
            self._on_phone.add(data['path'])
        log('ok', reply)
        return reply['result']
