"""Durable budgets for unresolved actions and model requests, across resumes."""
import hashlib
import json
from pathlib import Path
import threading
import uuid
from dealpilot_algorithm.recovery import MAX_ATTEMPTS

ATTEMPT_LIMIT = MAX_ATTEMPTS
_LOCKS = {}
_LOCKS_GUARD = threading.Lock()


class RetryLimit(RuntimeError):
    pass


def is_retry_limit(error):
    for _ in range(10):
        if isinstance(error, RetryLimit):
            return True
        error = getattr(error, '__cause__', None)
        if error is None:
            return False
    return False


class RetryLedger:
    def __init__(self, root=None):
        self.root = Path(root) if isinstance(root, (str, Path)) else None
        self.memory = {}

    def _lock(self, task_id):
        key = (str(self.root) if self.root else id(self), task_id)
        with _LOCKS_GUARD:
            return _LOCKS.setdefault(key, threading.RLock())

    def _load(self, task_id):
        if self.root is None:
            return self.memory.setdefault(task_id, {})
        path = self.root / 'tasks' / task_id / 'retry-ledger.json'
        return json.loads(path.read_text()) if path.exists() else {}

    def _save(self, task_id, data):
        if self.root is None:
            self.memory[task_id] = data
            return
        path = self.root / 'tasks' / task_id / 'retry-ledger.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name('.retry-' + uuid.uuid4().hex + '.tmp')
        temporary.write_text(json.dumps(data, ensure_ascii=False))
        temporary.replace(path)

    def reserve(self, task_id, scope):
        key = hashlib.sha256(json.dumps(scope, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        with self._lock(task_id):
            data = self._load(task_id)
            record = data.get(key, {})
            attempts = 0 if record.get('verified') else record.get('attempts', 0)
            if attempts >= ATTEMPT_LIMIT:
                raise RetryLimit('同一步已累计尝试 3 次（首次加 2 次重试），已停止自动重试。请补充说明或截图，或手动完成后继续核实。')
            ticket = {'key': key, 'id': uuid.uuid4().hex, 'attempt': attempts + 1}
            data[key] = {**ticket, 'scope': scope, 'attempts': attempts + 1, 'verified': False}
            self._save(task_id, data)
            return ticket

    def confirm(self, task_id, ticket):
        if not ticket:
            return
        with self._lock(task_id):
            data = self._load(task_id)
            record = data.get(ticket['key'])
            if record and record['id'] == ticket['id']:
                record['verified'] = True
                self._save(task_id, data)

    def claim(self, task_id, ticket):
        """A reservation prepared during target rebinding can dispatch only once."""
        if not ticket:
            return False
        with self._lock(task_id):
            data = self._load(task_id)
            record = data.get(ticket['key'])
            if not record or record['id'] != ticket['id'] or record.get('claimed'):
                return False
            record['claimed'] = True
            self._save(task_id, data)
            return True

    def snapshot(self, task_id):
        with self._lock(task_id):
            return self._load(task_id)


def ledger_for(owner):
    if '_retry_ledger' not in owner.__dict__:
        owner.__dict__['_retry_ledger'] = RetryLedger(getattr(owner.store, 'data_dir', None))
    return owner.__dict__['_retry_ledger']


def action_scope(context, action):
    state = context.get('runtime') or {}
    side = str(state.get('side') or 'SOURCE').lower()
    intent = action.get('native_intent') or action.get('type')
    popup = intent in {'CLOSE_AD', 'CLAIM_FREE_RED_PACKET', 'CLAIM_PROMOTION', 'DISMISS_FAILED_PROMOTION'}
    stage = state.get('stage')
    goal = ('popup' if popup else 'navigation' if stage in {'side_start', 'open_candidate'}
            else state.get('cart_step', 'open') if stage == 'cart' else intent)
    return {'kind': 'action', 'side': side, 'platform': context.get(side + '_platform'),
            'stage': 'popup' if popup else stage, 'goal': goal,
            'product': (context.get(side + '_selected_candidate') or {}).get('id') if not popup else None,
            'query': context.get(side + '_search_query') if not popup else None,
            'url': context.get('source_link') if action.get('type') == 'open_link' and side == 'source' else None}


def model_scope(role, task, request):
    context = task.get('context') or {}
    state = context.get('runtime') or {}
    return {'kind': 'model', 'role': role, 'subtask': request.get('subtask'),
            'section': request.get('_parallel_section'), 'side': state.get('side'),
            'stage': state.get('stage'), 'product': ((task.get('context') or {}).get(
                str(state.get('side', 'SOURCE')).lower() + '_selected_candidate') or {}).get('id'),
            'supplement_id': (request.get('supplement') or {}).get('id') or
                             (context.get('user_guidance') or {}).get('supplement_id')}


def usable_model_result(role, request, answer):
    """Valid JSON alone is not progress when it fails the requested page/review."""
    if answer.get('status') not in {'SUCCESS', 'PARTIAL', 'WAITING_USER'}:
        return False
    data, subtask = answer.get('data') or {}, request.get('subtask')
    if role == 'evidence_reviewer' and subtask == 'verify_cart_quote':
        return all(data.get(key) for key in ('target_identity_supported', 'quantity_supported',
                                             'total_supported', 'selected_target_only'))
    if role == 'page_info':
        page = data.get('page') or {}
        expected = {'CART_FACTS': 'CART', 'CANDIDATES_SCORED': 'SEARCH_RESULTS',
                    'DETAIL_OFFER_ENTRY': 'PRODUCT_DETAIL', 'READ_OFFERS': 'OFFER_PANEL'}.get(subtask)
        if not page.get('page_loaded') or page.get('page_type') != expected:
            return False
        if subtask == 'CART_FACTS':
            return bool((data.get('cart') or {}).get('target_found'))
        if subtask == 'CANDIDATES_SCORED':
            return page.get('search_scope') == 'GLOBAL' and bool(data.get('candidates'))
    if role == 'navigator' and data.get('requires_user'):
        return False
    return True
