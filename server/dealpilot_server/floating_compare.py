"""Single-device comparison lease with single-use cart operation permits. Only product crops reach Ark."""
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
        mode = req.get('mode', 'detail')
        if mode not in ('detail', 'cartSku', 'cartReplay'):
            return denied('upgrade')
        self.replay = mode == 'cartReplay'
        self.observing = self.replay and req.get('observeCart') is True
        self.retry_row = None
        if self.replay:
            if req.get('add') not in ('off', 'same', 'near') or type(req.get('check')) is not bool:
                return denied('scope')
            self.add, self.check, self.destination = req['add'], req['check'], other
            previous = self._journal()
            if previous.get('pending'):
                if req.get('reviewed') != previous['pending']:
                    return dict(denied('pending'), operation=previous['pending'], target=previous['target'])
                self._record(dict(previous, pending='', outcome='reviewed'))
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
        self.cart_mode = mode in ('cartSku', 'cartReplay')
        self.plan = self.audit = self.chosen = None
        self.ranked, self.listings = {}, {}
        self.issued = set()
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

    def _journal(self):
        path = self.directory / 'compare-operations.json'
        return json.loads(path.read_text()) if path.exists() else {}

    def _record(self, record):
        path = self.directory / 'compare-operations.json'
        temp = path.with_suffix('.new')
        with temp.open('w') as out:
            json.dump(record, out)
            out.flush()
            os.fsync(out.fileno())
        temp.replace(path)

    def _operation(self, req, now):
        # No UI selector, coordinate or price is ever accepted from the model.
        op, key = req.get('kind'), req.get('operation', '')
        if (not self.replay or self.paused is not None or self.pending or self.revision != req['revision']
                or now >= self.side_end or op not in ('add', 'check') or not re.fullmatch('[0-9a-f]{32}', key)
                or not self.plan or req.get('target') != self.destination or req.get('candidate') != self.chosen
                or req.get('qty') != self.source_selection['qty']):
            return denied('scope')
        log = self._journal()
        if req['action'] == 'receipt':
            if (log.get('pending') != key or log['task'] != self.task or log['kind'] != op
                    or req.get('outcome') not in ('observed', 'unsent', 'failed')):
                return denied('stale')
            self._record(dict(log, pending='', outcome=req['outcome']))
        else:
            if self.observing and not self.source_selection['modelKnown']:
                return denied('scope')
            if op in self.issued or log.get('pending') or self.count >= 11:
                return denied('stale')
            if op == 'add':
                if (self.issued or self.add == 'off' or not self.audit or self.audit[0] != req.get('audit')
                        or now - self.audit[1] > 12 or not self.audit[2]['confirmed']
                        or self.add == 'same' and (self.audit[2]['match'] != 'same'
                                                   or self.plan['match'] != 'same' or not self.plan['equivalent'])):
                    return denied('scope')
            elif not self.check:
                return denied('scope')
            self._record(dict(task=self.task, operation=key, kind=op, candidate=self.chosen, target=self.destination,
                              qty=req['qty'], pending=key, outcome='pending'))
            self.issued.add(op)
            self.audit = None
        return dict(self._receipt(), operation=key)

    def _control(self, req, now):
        cmd = req.get('action')
        if cmd in ('prepare', 'receipt'):
            return self._operation(req, now)
        if cmd == 'stop':
            result = self._receipt()
            self._end()
            return result
        if cmd not in ('pause', 'resume', 'target', 'skip', 'reselect') or req['revision'] <= self.revision:
            return denied('stale')
        if self.paused is not None and cmd not in ('resume', 'reselect', 'skip'):
            return denied('paused')
        if self.replay:
            if cmd in ('skip', 'reselect') and self.issued:
                return denied('pending')
            if cmd == 'skip' and self.phase != 'panel':
                return denied('order')
            if cmd == 'reselect' and self.phase not in ('selection', 'target'):
                return denied('order')
            self.audit = None
            if cmd in ('skip', 'reselect'):
                self.plan = self.chosen = None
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
            self.phase = 'cart_match' if self.cart_mode and not self.replay else 'rank'
            self.side_end = min(self.deadline, now + 135)
        elif cmd == 'reselect':
            self.retry_row = None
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
            extra = self.replay and self.phase == 'panel' and self.plan and stage in ('preadd', 'cart_match')
            if ((stage != self.phase and not extra) or not isinstance(data, dict)
                    or stage not in ('selection', 'rank', 'panel', 'cart_match', 'preadd')
                    or len(json.dumps(data)) > 40000):
                return denied('order')
            count = 1
            if self.replay and stage != 'selection' and data.get('source') != self.source_selection:
                return denied('selection')
            if self.cart_mode and stage in ('selection', 'cart_match'):
                if (data.get('mode') != 'cartSku' or type(data.get('qty')) is not int or
                        not 1 <= data['qty'] <= 999 or stage not in ('selection', 'cart_match')):
                    return denied('selection')
                if stage == 'cart_match' and data.get('source') != self.source_selection:
                    return denied('selection')
                count = 2 if stage == 'selection' else 3
                if stage == 'selection' and self.observing:
                    anchor = tuple(data.get(k) for k in ('title', 'shop', 'rowSpec', 'qty'))
                    if not all(isinstance(v, str) and len(v) <= 160 for v in anchor[:3]) or not anchor[0]:
                        return denied('selection')
                    if self.retry_row is not None and self.retry_row != anchor:
                        return denied('selection')
                    data = dict(data, observeCart=True, secondLook=self.retry_row is not None)
                    if self.retry_row is not None and len(req['crops']) == 3:
                        count = 3
            elif data.get('mode') == 'cartSku':
                return denied('selection')
            if stage == 'rank':
                cards = data['cards']
                if not 1 <= len(cards) <= 8 or [c['id'] for c in cards] != list(range(1, len(cards)+1)):
                    return denied('candidate')
                if self.replay:
                    self.listings = {c['id']: (c['title'], c['shop']) for c in cards}
                count += (len(cards)+1)//2
            if stage == 'panel':
                if data['candidate']['id'] not in self.candidates:
                    return denied('candidate')
                count = 2
                if self.replay:
                    number = data['candidate']['id']
                    if (self.issued or self.ranked.get(number) != data['candidate'] or
                            self.listings[number] != (data.get('title'), data.get('shop'))):
                        return denied('candidate')
                    self.plan = self.audit = self.chosen = None
            if stage == 'preadd':
                self.audit = None
                if (self.issued or self.add == 'off' or data.get('plan') != self.plan or
                        data.get('candidate') != self.chosen or data.get('qty') != self.source_selection['qty']):
                    return denied('scope')
                count = 2
            if len(req['crops']) != count:
                return denied('images')
            key = self.pending = uuid.uuid4().hex
        try:
            from dealpilot_algorithm.floating_compare import CartReadError, PROMPTS, SCHEMAS, validate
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
                    result, issue = None, 'provider'
                    try:
                        if response.get('ok'):
                            result = validate(stage, json.loads(response['content']), data)
                    except CartReadError as exc:
                        issue = str(exc)
                    except json.JSONDecodeError:
                        issue = 'invalid_json'
                    except (KeyError, TypeError, ValueError) as exc:
                        issue = {'unconfirmed cart specification': 'missing_specs',
                                 'incomplete or changed selection': 'incomplete_or_qty',
                                 'unsafe text': 'unsafe_text'}.get(str(exc), 'schema')
                    receipt = dict(self._receipt(), requestId=key)
                    if result is None:
                        if (self.observing and stage == 'selection' and self.retry_row is None
                                and self.count < 11 and self.side_end - self.clock() > 2):
                            self.retry_row = anchor
                            return dict(receipt, retrySelection=True, issue=issue)
                        return dict(receipt, ok=False, error='model', issue=issue)
                    if stage == 'selection':
                        self.phase = 'target'
                        if self.cart_mode:
                            self.source_selection = result
                    elif stage == 'rank':
                        self.candidates = {r['id'] for r in result['items'] if r['match'] != 'skip'}
                        self.ranked = {r['id']: r for r in result['items']}
                        self.phase = 'panel'
                    elif self.replay and stage == 'panel' and result['match'] != 'skip':
                        if not result['shop'].strip():
                            result['shop'] = data['shop']
                        self.plan, self.chosen = result, data['candidate']['id']
                    elif self.replay and stage == 'preadd':
                        self.audit = (key, self.clock(), result)
                    return dict(receipt, result=result)
        finally:
            with self.lock:
                if self.pending == key:
                    self.pending = None
