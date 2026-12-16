"""Single-device read-only comparison lease. Only product crops reach Ark."""
import base64
import json
import os
import re
import tempfile
import threading
import time
import uuid
from datetime import datetime, timezone, timedelta
from pathlib import Path

from PIL import Image


def denied(reason):
    return {'ok': False, 'error': reason, 'protocol': 2}


def today(t):
    return datetime.fromtimestamp(t, timezone(timedelta(hours=8))).date()


class CompareSession:
    def __init__(self, ark, directory, clock=time.monotonic, wall=time.time):
        self.ark, self.directory = ark, Path(directory)
        self.clock, self.wall = clock, wall
        self.lock = threading.Lock()
        self.task = None
        self.paused = None
        self.pending = None
        self.revision = 0
        self.count = 0
        self.deadline = 0

    def _admit(self, req):
        origin, other = req.get('source'), req.get('target')
        if not ((origin in ('tb', 'tm') and other == 'jd') or (origin == 'jd' and other in ('tb', 'tm'))):
            return denied('platform')
        if req.get('installed') is not True or req.get('enabled') is not True:
            return denied('platform')
        if self.task:
            return self._receipt() if self.task == req['task'] else denied('busy')
        now = self.wall()
        ledger = self.directory / 'compare-starts.json'
        events = json.loads(ledger.read_text()) if ledger.exists() else []
        if any(key == req['task'] for key, _ in events):
            return denied('stale')
        if sum(now - t < 600 for _, t in events) >= 2 or sum(today(t) == today(now) for _, t in events) >= 10:
            return denied('limit')
        events = [[key, t] for key, t in events if now - t < 86400]
        tmp = ledger.with_suffix('.new')
        tmp.write_text(json.dumps(events + [[req['task'], now]]))
        tmp.replace(ledger)
        self.task, self.revision = req['task'], 0
        self.paused = self.pending = None
        self.count, self.phase = 0, 'selection'
        self.cart_mode = req.get('mode') == 'cartSku'
        self.source_selection = None
        self.deadline = self.clock() + 180
        self.side_end = self.clock() + 45
        self.candidates = set()
        return self._receipt()

    def _receipt(self):
        return dict(ok=True, protocol=2, task=self.task, revision=self.revision, calls=self.count)

    def _end(self):
        self.ark.cancel('compare-' + self.task)
        self.task = self.pending = self.paused = self.source_selection = None

    def _control(self, req, now):
        cmd = req.get('action')
        if cmd == 'stop':
            result = self._receipt()
            self._end()
            return result
        if cmd not in ('pause', 'resume', 'target', 'skip', 'reselect') or req['revision'] <= self.revision:
            return denied('stale')
        if self.paused is not None and cmd not in ('resume', 'reselect', 'skip'):
            return denied('paused')
        if cmd == 'target' and self.phase != 'target':
            return denied('order')
        self.ark.cancel('compare-' + self.task)
        self.pending = None
        self.revision = req['revision']
        if self.paused is not None:
            self.deadline += now - self.paused
            self.side_end += now - self.paused
            self.paused = None
        if cmd == 'pause':
            self.paused = now
        elif cmd == 'target':
            self.phase = 'cart_match' if self.cart_mode else 'rank'
            self.side_end = min(self.deadline, now + 135)
        elif cmd == 'reselect':
            self.source_selection = None
            self.phase = 'selection'
            self.candidates.clear()
            self.side_end = min(self.deadline, self.side_end, now + 45)
        return self._receipt()

    def call(self, fn, req, busy=False):
        try:
            return self._call(fn, req, busy)
        except (KeyError, TypeError, ValueError, OSError, ImportError, Image.DecompressionBombError):
            return denied('invalid')

    def _call(self, fn, req, busy):
        with self.lock:
            now = self.clock()
            if self.task and (busy or (now >= self.deadline if self.paused is None else now - self.paused >= 300)):
                self._end()
            if busy:
                return denied('busy')
            if (req.get('protocol') != 2 or not re.fullmatch('[0-9a-f]{32}', req.get('task', ''))
                    or type(req.get('revision')) is not int or os.environ.get('DP_FLOAT_COMPARE', '1') != '1'):
                return denied('upgrade')
            if fn == 'start_compare':
                return self._admit(req)
            if req['task'] != self.task or req['revision'] < self.revision:
                return denied('stale')
            if fn == 'compare_control':
                return self._control(req, now)
            if self.paused is not None or req['revision'] != self.revision or self.pending:
                return denied('stale')
            if self.count >= 11 or now >= min(self.deadline, self.side_end):
                return denied('budget')
            stage, data = req['stage'], req['context']
            if (stage != self.phase or stage not in ('selection', 'rank', 'panel', 'cart_match') or not isinstance(data, dict)
                    or len(json.dumps(data)) > 40000):
                return denied('order')
            count = 1
            if self.cart_mode:
                if (data.get('mode') != 'cartSku' or type(data.get('qty')) is not int or
                        not 1 <= data['qty'] <= 999 or stage not in ('selection', 'cart_match')):
                    return denied('selection')
                if stage == 'cart_match' and data.get('source') != self.source_selection:
                    return denied('selection')
                count = 2 if stage == 'selection' else 3
            elif data.get('mode') == 'cartSku':
                return denied('selection')
            if stage == 'rank':
                cards = data['cards']
                if not 1 <= len(cards) <= 8 or [c['id'] for c in cards] != list(range(1, len(cards)+1)):
                    return denied('candidate')
                count += (len(cards)+1)//2
            if stage == 'panel':
                if data['candidate']['id'] not in self.candidates:
                    return denied('candidate')
                count = 2
            if len(req['crops']) != count:
                return denied('images')
            key = self.pending = uuid.uuid4().hex
        try:
            from dealpilot_algorithm.floating_compare import PROMPTS, SCHEMAS, validate
            with tempfile.TemporaryDirectory(dir=self.directory, prefix='product-') as folder:
                paths = []
                for i, raw in enumerate(req['crops']):
                    if not isinstance(raw, str) or not 1 <= len(raw) <= 1600000:
                        return denied('images')
                    path = Path(folder) / ('%d.jpg' % i)
                    path.write_bytes(base64.b64decode(raw, validate=True))
                    with Image.open(path, formats=('JPEG',)) as image:
                        if image.width * image.height > 1600000:
                            return denied('images')
                        image.verify()
                    paths.append(str(path))
                with self.lock:
                    remaining = int((min(self.deadline, self.side_end) - self.clock()) * 1000)
                    if self.pending != key or remaining < 500:
                        return denied('stale')
                    self.count += 1
                response = self.ark.answer(dict(task_id='compare-' + req['task'], request_id=key,
                    role='compare_' + stage, input=data, instructions=PROMPTS[stage], schema=SCHEMAS[stage],
                    images=paths, direct_image_result=True, request_budget_ms=min(24000, remaining),
                    max_output_tokens=2500 if stage == 'rank' else 850))
                with self.lock:
                    if self.pending != key or self.clock() >= min(self.deadline, self.side_end):
                        return denied('stale')
                    try:
                        result = validate(stage, json.loads(response['content']), data) if response.get('ok') else None
                    except (KeyError, TypeError, ValueError):
                        result = None
                    receipt = dict(self._receipt(), requestId=key)
                    if result is None:
                        return dict(receipt, ok=False, error='model')
                    if stage == 'selection':
                        self.phase = 'target'
                        if self.cart_mode:
                            self.source_selection = result
                    elif stage == 'rank':
                        self.candidates = {r['id'] for r in result['items'] if r['match'] != 'skip'}
                        self.phase = 'panel'
                    return dict(receipt, result=result)
        finally:
            with self.lock:
                if self.pending == key:
                    self.pending = None
