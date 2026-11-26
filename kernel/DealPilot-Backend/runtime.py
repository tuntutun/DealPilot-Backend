"""Guarded, resumable local workflow. Only this runtime may request phone input."""

import concurrent.futures
import copy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import threading
import time
import uuid

from adb import DeviceController
from event_device import EventDeviceController
import native_navigation
from target_regions import candidate_target, descendant_labels, resolve_target, same_surface, target_obscured, unobscured_point, region_unchanged, region_similar, label, remember_visual_action, visual_action_anchor, detail_footer_bounds
from page_facts import page_matches
from visual_profiles import VisualProfiles
import adb as adb_transport
from agents import AgentEngine, EngineError, ROLE_SPECS
from dealpilot_algorithm.roles import LEGACY_ROLE_SPECS
from dealpilot_algorithm.fused_workflow import FusedWorkflow
from dealpilot_algorithm.cart_selection import scope_cart_request
from pc_ocr import PCTextReader
from cart_positions import remember_checkbox, matches_checkbox, cart_identity
from cart_perception import assess_cart, cart_activity
from pc_navigation import promotional_popup, offer_panel
from timing import span, timed
from retry_policy import ATTEMPT_LIMIT, RetryLimit, ledger_for, action_scope, is_retry_limit
from dealpilot_algorithm.recovery import route_supplement


TERMINAL = {"COMPLETED", "CANCELLED", "ERROR"}
PLATFORMS = {"TAOBAO_FAMILY", "JD"}


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _attributes(value):
    if isinstance(value, dict):
        return value
    if isinstance(value, list):
        return {str(item["key"]): str(item["value"]) for item in value
                if isinstance(item, dict) and item.get("key") and item.get("value") is not None}
    return {}


class _Interrupted(Exception):
    pass


class SystemClock:
    """Real time source for workflow pauses; tests inject a virtual clock."""

    @staticmethod
    def monotonic():
        return time.monotonic()

    @staticmethod
    def wait(event, seconds):
        return event.wait(seconds)


class Runtime(FusedWorkflow):
    def __init__(self, store, data_dir, library_dir=None, engine=None, device=None, execution_profile=None, text_reader=None,
                 clock=None):
        self.store = store
        self.clock = clock if clock is not None else SystemClock()
        self.data_dir = Path(data_dir).resolve()
        self.library_dir = Path(library_dir or store.library_dir).resolve()
        self.engine = engine if engine is not None else AgentEngine(store, self.data_dir, self.library_dir)
        self.execution_profile = execution_profile or getattr(self.engine, 'execution_profile', 'pc_fused_v1')
        if self.execution_profile not in {'pc_fused_v1', 'legacy'}:
            raise ValueError('Unknown PC execution profile')
        self.text_reader = text_reader if text_reader is not None else PCTextReader()
        self.device = device if device is not None else EventDeviceController(self.data_dir)
        self.visual_profiles = VisualProfiles(self.data_dir)
        self._condition = threading.Condition(threading.RLock())
        self._device_lock = threading.RLock()
        self._probe_lock = threading.Lock()
        self._stopping = threading.Event()
        self._queue = []
        self._flags = {}
        self._archiving = set()
        self._active_task_id = None
        self._running_task_id = None
        self._role_states = {}
        self._device_status = {"available": False, "connected": False, "state": "checking", "devices": [],
                               "serial": None, "owner": "NONE", "checked_at": None, "error": None}
        self._background = concurrent.futures.ThreadPoolExecutor(max_workers=3, thread_name_prefix="lab-readonly")
        self._background_futures = set()
        self._background_tasks = {}
        # A restart never silently resumes the phone, including an interrupted handoff.
        for task in self.store.list_tasks():
            if task["status"] not in TERMINAL:
                context = copy.deepcopy(task.get("context") or {})
                state = context.setdefault("runtime", {})
                state["paused_status"] = task["status"]
                state["restart_requires_observation"] = True
                self.store.update_task(task["id"], {"status": "PAUSED", "context": context})
        self._worker = threading.Thread(target=self._work, name="lab-device-workflow", daemon=True)
        self._probe_thread = threading.Thread(target=self._probe_loop, name="lab-device-status", daemon=True)
        self._worker.start()
        self._probe_thread.start()

    def _flag(self, task_id):
        return self._flags.setdefault(task_id, {"generation": 0, "cancelled": threading.Event()})

    def _check(self, task_id, generation):
        flag = self._flag(task_id)
        task = self.store.get_task(task_id)
        if (self._stopping.is_set() or flag["generation"] != generation or flag["cancelled"].is_set()
                or task is None or task.get("archived_at") or task_id in self._archiving
                or task["status"] in TERMINAL | {"PAUSED", "HUMAN_WAIT"}):
            raise _Interrupted()

    def _invalidate(self, task_id):
        flag = self._flag(task_id)
        flag["cancelled"].set()
        flag["generation"] += 1

    def _renew(self, task_id):
        self._invalidate(task_id)
        self._flags[task_id]["cancelled"] = threading.Event()

    def submit(self, task_id):
        with self._condition:
            task = self.store.get_task(task_id)
            if task is None:
                raise KeyError(task_id)
            if task.get('mode', 'LIVE_WORKFLOW') != 'LIVE_WORKFLOW':
                raise RuntimeError('Offline runs cannot enter the phone workflow queue')
            if self._stopping.is_set():
                raise RuntimeError("Runtime is closed")
            if task.get("archived_at") or task_id in self._archiving:
                raise RuntimeError("Restore the archived task before submitting it")
            if task["status"] != "QUEUED":
                raise RuntimeError("Only a queued task can be submitted")
            if hasattr(self.engine, "pin"):
                self.engine.pin(task_id)
            self._flag(task_id)
            if task_id not in self._queue and task_id != self._active_task_id:
                self._queue.append(task_id)
            self._condition.notify_all()

    def _owner(self, owner, task_id=None, serial=None):
        serial = serial or self._device_status.get("serial")
        if serial and hasattr(self.device, "set_owner"):
            self.device.set_owner(serial, owner, task_id)
        self._device_status["owner"] = owner

    def _reselect(self, task_id):
        with self._device_lock:
            with self._condition:
                task = self.store.get_task(task_id)
                if not task or task.get('archived_at') or task.get('mode', 'LIVE_WORKFLOW') != 'LIVE_WORKFLOW':
                    raise RuntimeError('Only an unarchived live task can return to its candidates')
                context = copy.deepcopy(task.get('context') or {})
                state = context.get('runtime') or {}
                side = state.get('side', 'SOURCE').lower()
                candidates = context.get(side + '_candidates') or []
                if (task['status'] in TERMINAL or state.get('stage') not in {'open_candidate', 'detail_offer'}
                        or not candidates or context.get(side + '_quote')):
                    raise RuntimeError('Return to candidates is available before human SKU/add and cart quotation')
                if self._active_task_id not in {None, task_id}:
                    raise RuntimeError('Another task owns the phone')
                self._invalidate(task_id)
                history = {'at': _now(), 'side': side.upper(), 'reason': 'user_returned_to_cached_candidates'}
                for key in ('selected_candidate', 'detail', 'detail_review', 'detail_offers', 'detail_offer_progress', 'cart_target'):
                    previous = context.pop(side + '_' + key, None)
                    if previous is not None:
                        history[key] = previous
                context.setdefault('candidate_selection_history', []).append(history)
                context.pop('navigation_feedback', None)
                state.update(stage='open_candidate', navigation_recoveries=0, candidate_return_pending=True)
                state.pop('paused_status', None)
                context['runtime'] = state
                ranked = sorted(enumerate(candidates), key=lambda item: (-(item[1].get('score')
                    if isinstance(item[1].get('score'), (int, float)) else -1), item[0]))
                manual = {'type': 'choose_candidate', 'title': '请选择要省钱的商品',
                          'instructions': '已返回本轮前三候选，保留原评分，无需重新搜索。请选择要省钱的商品。',
                          'options': [item[1] for item in ranked[:3]], 'platform': task.get('platform')}
                self._active_task_id = task_id
                self._queue = [item for item in self._queue if item != task_id]
                result = self.store.update_task(task_id, {'status': 'HUMAN_WAIT', 'phase': 'CHOOSE',
                    'context': context, 'manual_request': manual, 'error': None})
                self._owner('HUMAN', task_id, state.get('serial'))
                self.store.event(task_id, 'CANDIDATES_REOPENED', role='runtime', message='直接返回本轮候选与评分，未重新搜索',
                                 data={'available': len(manual['options']), 'phone_action_sent': False}, status='HUMAN_WAIT')
                self._condition.notify_all()
        self.engine.cancel(task_id)
        return result

    def control(self, task_id, payload):
        action = payload.get("action")
        if action == 'reselect':
            return self._reselect(task_id)
        if action not in {"pause", "resume", "cancel", "choose", "continue", "direct_search", 'finish_platform', 'compare_next'}:
            raise ValueError("Unknown control action")
        cancel_engine = False
        with self._condition:
            task = self.store.get_task(task_id)
            if task is None:
                raise KeyError(task_id)
            if task.get('mode', 'LIVE_WORKFLOW') != 'LIVE_WORKFLOW' and action != 'cancel':
                raise RuntimeError('Offline runs support cancellation only; create a new replay to rerun')
            if task.get("archived_at") or task_id in self._archiving:
                raise RuntimeError("Restore the archived task before controlling it")
            if action in {"resume", "continue", "choose", "direct_search", 'finish_platform', 'compare_next'} and hasattr(self.engine, "pin"):
                try:
                    self.engine.pin(task_id)
                except RuntimeError:
                    if (action in {'resume', 'continue', 'choose', 'direct_search', 'finish_platform', 'compare_next'} and payload.get('actor', 'user') == 'user'
                            and hasattr(self.engine, 'continue_demand_handoff')):
                        self.engine.continue_demand_handoff(task_id)
                        task = self.store.get_task(task_id)
                    else:
                        raise
            context = copy.deepcopy(task.get("context") or {})
            state = context.setdefault("runtime", {"stage": "demand", "side": "SOURCE"})
            status = task["status"]
            patch = {"context": context}
            if action == "cancel":
                if status in {'COMPLETED', 'CANCELLED'}:
                    return task
                self._invalidate(task_id)
                patch.update(status="CANCELLED", manual_request=None)
                if self._active_task_id == task_id:
                    self._owner("NONE", task_id)
                cancel_engine = True
            elif action == "pause":
                if status in TERMINAL:
                    raise RuntimeError("A finished task cannot be paused")
                if status == "PAUSED":
                    return task
                state["paused_status"] = status
                self._invalidate(task_id)
                patch["status"] = "PAUSED"
                if self._active_task_id == task_id:
                    self._owner("PAUSED", task_id)
                cancel_engine = True
            elif action == "resume":
                if status not in {"PAUSED", "ERROR"}:
                    raise RuntimeError("Resume applies to paused or failed tasks; use Continue for a human handoff")
                if task.get("manual_request"):
                    if self._active_task_id not in {None, task_id}:
                        raise RuntimeError("Another task owns the phone; finish or cancel it before restoring this human handoff")
                    self._active_task_id = task_id
                    self._owner("HUMAN", task_id, state.get("serial"))
                self._renew(task_id)
                patch["status"] = "HUMAN_WAIT" if task.get("manual_request") else "QUEUED"
                patch['error'] = None
                state['restart_requires_observation'] = True
                if state.get('stage') == 'open_candidate':
                    patch['phase'] = 'CHOOSE' if (task.get('manual_request') or {}).get('type') == 'choose_candidate' else 'DETAIL'
                state.pop("paused_status", None)
            elif action in {'finish_platform', 'compare_next'}:
                manual = task.get('manual_request') or {}
                side = state.get('side', 'SOURCE').lower()
                quote = context.get(side + '_quote') or {}
                if (status != 'HUMAN_WAIT' or manual.get('type') != 'platform_quote_decision'
                        or state.get('stage') != 'platform_review' or payload.get('actor', 'user') != 'user'
                        or payload.get('quote_id') != quote.get('id')
                        or not self._cart_quote_valid(quote, self._expected_cart_quantity(task_id))):
                    raise RuntimeError('请选择本次已核实报价对应的下一步')
                if action == 'compare_next':
                    if side != 'source' or context.get('target_quote'):
                        raise RuntimeError('当前没有其他待比较的平台')
                    state.update(stage='side_start', side='TARGET')
                    patch.update(side='TARGET', platform=context['target_platform'], phase='SEARCH')
                else:
                    state['stage'] = 'finish_platform'
                context.setdefault('human_notes', []).append({'at': _now(), 'side': side.upper(),
                    'type': 'platform_quote_decision', 'action': action, 'quote_id': quote['id']})
                self._renew(task_id)
                patch.update(status='QUEUED', manual_request=None, error=None)
                self.store.event(task_id, 'PLATFORM_DECISION', message='用户选择继续其他平台' if action == 'compare_next' else '用户选择结束并保留报价',
                                 data={'action': action, 'quote_id': quote['id'], 'actor': 'user'})
            else:
                manual = task.get("manual_request")
                if status != "HUMAN_WAIT" or not manual:
                    raise RuntimeError("No explicit human handoff is waiting")
                if manual.get('type') == 'platform_quote_decision':
                    raise RuntimeError('请明确选择结束本平台或继续其他平台')
                actor = payload.get("actor", "user")
                if actor not in {"user", "automation"}:
                    raise ValueError("Unknown control actor")
                policy = context.get("interaction_policy") or {}
                if actor == "automation":
                    if manual.get("type") in {"choose_candidate", "choose_product_goal", "select_spec_and_add", "clarify", "configure_search"}:
                        raise RuntimeError("This handoff requires actual user input")
                    permitted = policy.get("allow_auto_candidate_selection") if action == "choose" else policy.get("autonomous_navigation")
                    if not permitted:
                        raise RuntimeError("Autonomous handling is not enabled for this task")
                if action == 'direct_search':
                    if state.get('stage') != 'demand' or manual.get('type') not in {'choose_product_goal', 'clarify'}:
                        raise RuntimeError('直接搜索仅用于初始需求确认，不会跳过后续商品或报价核实')
                    query = str(payload.get('search_query', task['input'].get('text') or '')).strip()
                    query = ' '.join(query.split())
                    if not query or len(query) > 512:
                        raise ValueError('请输入1至512字的搜索关键词')
                    source = task['input'].get('source_platform')
                    if source not in {'TAOBAO_FAMILY', 'JD'}:
                        options = (context.get('current_product_options') or {}).get('options') or [{}]
                        source = context.get('source_platform') or (options[0].get('demand') or {}).get('source_platform')
                    if source not in {'TAOBAO_FAMILY', 'JD'}:
                        source = 'TAOBAO_FAMILY'
                        context['source_platform_assumption'] = '未指定来源平台，先淘宝系，再京东。'
                    context.update(source_platform=source, target_platform='JD' if source == 'TAOBAO_FAMILY' else 'TAOBAO_FAMILY',
                        source_search_query=query, demand={'product_goal': query, 'search_query': query,
                            'source_platform': source, 'source_link': None, 'input_kind': 'TEXT',
                            'requirements': [query], 'requested_quantity': task['input'].get('quantity', 1),
                            'known_attributes': [], 'unknowns': ['具体商品与规格待页面核实'],
                            'requires_clarification': False, 'clarification_question': None,
                            'interpretation_status': 'USER_DIRECT_KEYWORDS'})
                    for key in ('source_link', 'current_product_confirmation', 'pending_text_delivery',
                                'search_dispatch_proof', 'source_mobile_search_entry_prepared'):
                        context.pop(key, None)
                    context['current_product_resolution'] = {'source': 'USER_DIRECT_KEYWORDS', 'query': query}
                    context['current_product_confirmed'] = {'method': 'DIRECT_KEYWORDS', 'query': query}
                    state.update(stage='side_start', side='SOURCE')
                    patch.update(phase='SEARCH', platform=source, side='SOURCE')
                elif action == "choose":
                    if manual.get('type') == 'choose_product_goal':
                        bundle = context.get('current_product_options') or {}
                        if payload.get('research_id') != bundle.get('id') or payload.get('research_id') != manual.get('research_id'):
                            raise ValueError('联网结果已更新，请刷新后重新选择')
                        option_id = payload.get('product_option_id')
                        candidate = next((o for o in bundle.get('options', []) if o.get('id') == option_id), None)
                        if not candidate or option_id not in {o.get('id') for o in manual.get('options', [])}:
                            raise ValueError('请选择本次展示的联网商品目标')
                        context['current_product_confirmation'] = {'research_id': bundle['id'], 'option_id': option_id}
                    elif manual.get("type") != "choose_candidate":
                        raise RuntimeError("This handoff does not ask for a candidate choice")
                    else:
                        candidate_id = payload.get("candidate_id")
                        side = state.get("side", "SOURCE").lower()
                        candidates = context.get(side + "_candidates", [])
                        candidate = next((item for item in candidates if item.get("id") == candidate_id), None)
                        allowed = {item.get("id") for item in manual.get("options", [])}
                        if candidate is None or candidate_id not in allowed:
                            raise ValueError("Choose a candidate shown in this handoff")
                        context[side + "_selected_candidate"] = candidate
                        patch['phase'] = 'DETAIL'
                elif manual.get('type') == 'choose_product_goal':
                    if not str(payload.get('note') or '').strip() and not payload.get('images'):
                        raise ValueError('请选择商品目标，或填写修改需求后重新检索')
                    context.pop('current_product_options', None)
                    context.pop('current_product_confirmation', None)
                elif manual.get("type") == "choose_candidate":
                    raise RuntimeError("Choose a candidate before continuing")
                if action == 'direct_search':
                    context.setdefault('human_notes', []).append({'at': _now(), 'side': 'SOURCE',
                        'type': 'direct_keyword_search', 'note': '用户明确选择直接按关键词搜索：' + query,
                        'search_query': query})
                elif action == 'choose':
                    context.setdefault('human_notes', []).append({'at': _now(), 'side': state.get('side'),
                        'type': manual.get('type'), 'candidate_id': candidate['id'],
                        'scope': 'PRODUCT_LISTING', 'implicit': not bool(payload.get('note')),
                        'note': payload.get('note') or ('用户已明确选择当前候选：' + candidate.get('title', candidate['id']))})
                else:
                    # A bare Continue is still an explicit confirmation of this
                    # handoff (e.g. "the opened product is the chosen one").
                    # Record it so later model inputs see it; mark it implicit
                    # so it never grants anything beyond what the handoff asked.
                    entry = {"at": _now(), "side": state.get("side"), "type": manual.get("type"),
                             "handoff_title": manual.get("title"), "stage": state.get("stage")}
                    if payload.get("note"):
                        entry["note"] = payload["note"]
                    else:
                        entry.update(note="用户已确认并继续：" + (manual.get("title") or manual.get("type") or "人工交接"),
                                     implicit=True)
                    context.setdefault("human_notes", []).append(entry)
                if action == 'continue' and (str(payload.get('note') or '').strip() or payload.get('images')):
                    supplement = {'id': uuid.uuid4().hex, 'note': str(payload.get('note') or '').strip(),
                                  'images': copy.deepcopy(payload.get('images') or []),
                                  'original_stage': state.get('stage'), 'side': state.get('side'),
                                  'handoff_type': manual.get('type'), 'at': _now()}
                    context.setdefault('user_supplements', []).append(supplement)
                    context['user_supplements'] = context['user_supplements'][-20:]
                    if state.get('stage') != 'demand':
                        context['pending_user_supplement'] = supplement
                        state['stage'] = 'review_supplement'
                    else:
                        context['demand_supplement_images'] = supplement['images']
                    self.store.event(task_id, 'USER_SUPPLEMENT_RECEIVED', role='runtime',
                                     message='已收到补充，将结合当前页面重新理解下一步', data=supplement)
                self._renew(task_id)
                context.pop('native_search_scope_proof', None)
                patch.update(status="QUEUED", manual_request=None, error=None)
                self.store.event(task_id, "AUTO_RESUME" if actor == "automation" else "HUMAN_RESUME",
                                 message="Autonomous recovery authorized by the user" if actor == "automation" else "Explicit user handoff",
                                 data={"action": action, "candidate_id": payload.get("candidate_id"),
                                       'product_option_id': payload.get('product_option_id'),
                                       'search_query': payload.get('search_query'), "actor": actor})
            result = self.store.update_task(task_id, patch)
            self.store.event(task_id, "TASK_STATUS", message=result["status"], data={"action": action}, status=result["status"])
            if result["status"] == "QUEUED" and task_id not in self._queue and task_id != self._active_task_id:
                self._queue.append(task_id)
            self._condition.notify_all()
        if cancel_engine:
            self.engine.cancel(task_id)
        return result

    def replay(self, task_id, request_id):
        from replay_role import prepare_replay, replay
        prepared = prepare_replay(self.store, task_id, request_id)
        task = self.store.create_task({'text': 'Offline role replay',
                                      'replay_of': {'task_id': task_id, 'request_id': request_id}})
        self.store.update_task(task['id'], {'mode': 'OFFLINE_ROLE_REPLAY'})
        self._submit_background(replay, self.store, self.engine, task_id, request_id,
                                task['id'], prepared, self._stopping.is_set, task_ids=(task_id, task['id']))
        return self.store.get_task(task['id'])

    def archive(self, task_id, ended_only=False):
        with self._condition:
            task = self.store.get_task(task_id)
            if task is None:
                raise KeyError(task_id)
            if task.get("archived_at"):
                return task
            if ended_only and task["status"] not in TERMINAL:
                raise RuntimeError("Batch cleanup only archives finished tasks")
            if task_id in self._archiving:
                raise RuntimeError("Task cleanup is already in progress")
            self._archiving.add(task_id)
            self._invalidate(task_id)
            self._queue = [item for item in self._queue if item != task_id]
            if task["status"] not in TERMINAL | {"PAUSED"}:
                context = copy.deepcopy(task.get("context") or {})
                state = context.setdefault("runtime", {})
                state["paused_status"] = task["status"]
                state["restart_requires_observation"] = True
                self.store.update_task(task_id, {"status": "PAUSED", "context": context})
                self.store.event(task_id, "TASK_STATUS", message="停止执行后归档", status="PAUSED")
        try:
            self.engine.cancel(task_id)
            # Drain the phone executor after invalidation. No delayed proposal can
            # pass _check, and any already-sent action finishes before the archive.
            with self._device_lock, self._condition:
                result = self.store.set_task_archived(task_id, True)
                if self._active_task_id == task_id:
                    self._active_task_id = None
                    self._owner("NONE", task_id)
                self._condition.notify_all()
                return result
        finally:
            with self._condition:
                self._archiving.discard(task_id)

    def restore(self, task_id):
        with self._condition:
            if task_id in self._archiving:
                raise RuntimeError("Wait for task cleanup to finish")
            return self.store.set_task_archived(task_id, False)

    def archive_ended(self):
        archived, skipped = [], []
        for task in self.store.list_tasks():
            if task["status"] in TERMINAL:
                try:
                    archived.append(self.archive(task["id"], ended_only=True)["id"])
                except RuntimeError:
                    skipped.append(task["id"])
        return {"archived_ids": archived, "skipped_ids": skipped}

    def delete_task_data(self, task_id, screenshots=False, names=None, all_images=False):
        """Only delete stopped, idle tasks; never race a writer or phone action."""
        with self._device_lock, self._condition:
            task = self.store.get_task(task_id)
            if task is None:
                raise KeyError(task_id)
            if task['status'] not in TERMINAL | {'PAUSED'}:
                raise RuntimeError('请先结束任务，再删除截图或记录')
            if (task_id in self._archiving or getattr(self, '_running_task_id', None) == task_id
                    or any(not ids or task_id in ids for ids in getattr(self, '_background_tasks', {}).values())
                    or any(key[0] == task_id for key in getattr(self, '_reading_jobs', set()))):
                raise RuntimeError('任务正在结束或整理结果，请稍后重试删除')
            self._archiving.add(task_id)
            self._invalidate(task_id)
            self._queue = [item for item in self._queue if item != task_id]
            try:
                self.engine.cancel(task_id)
                with self.store._lock:
                    if not screenshots:
                        try:
                            import guided_preferences
                        except ImportError:
                            pass
                        else:
                            guided_preferences.forget(self.store.data_dir, task_id)
                    result = (self.store.delete_screenshots(task_id, names, all_images) if screenshots
                              else self.store.delete_task(task_id))
                if self._active_task_id == task_id:
                    self._active_task_id = None
                    self._owner('NONE', task_id)
                self._condition.notify_all()
                return result
            finally:
                self._archiving.discard(task_id)

    def status(self):
        with self._condition:
            specs = list(ROLE_SPECS.values()) if isinstance(ROLE_SPECS, dict) else ROLE_SPECS
            roles = []
            for spec in specs:
                item = dict(spec)
                role_id = item.get("id", item.get("role"))
                item.update(self._role_states.get(role_id, {"state": "IDLE", "active_calls": 0}))
                roles.append(item)
            device = copy.deepcopy(self._device_status)
            active = self._active_task_id
            queued = list(self._queue)
        if hasattr(self.device, 'observer_status'):
            device['page_observer'] = self.device.observer_status()
        return {"engine": self.engine.status(), "device": device, "active_task_id": active,
                'execution_profile': self.execution_profile,
                'pc_ocr': {'available': self.text_reader.executable.is_file()} if isinstance(self.text_reader, PCTextReader) else {'available': True},
                "roles": roles, "queued_task_ids": queued, "closed": self._stopping.is_set()}

    def role_specs(self, task_id=None):
        profile = self.execution_profile
        if task_id:
            task = self.store.get_task(task_id)
            if not task:
                raise KeyError(task_id)
            profile = (task.get('context', {}).get('runtime') or {}).get('execution_profile')
            if not profile and task.get('experiment'):
                path = self.store.data_dir / 'tasks' / task_id / 'experiment.json'
                try:
                    profile = json.loads(path.read_text()).get('config', {}).get('execution_profile', 'legacy')
                except (OSError, ValueError):
                    profile = 'legacy'
            profile = profile or self.execution_profile
        return ROLE_SPECS if profile == 'pc_fused_v1' else LEGACY_ROLE_SPECS

    def _probe_loop(self):
        while not self._stopping.is_set():
            self._probe_devices()
            self._stopping.wait(5)

    def _probe_devices(self):
        with self._probe_lock:
            try:
                devices = self.device.devices()
                usable = [item for item in devices if item.get("state") == "device"
                          and ":" not in item.get("serial", "") and not item.get("serial", "").startswith("emulator-")]
                preferred = getattr(self.device, "default_serial", None)
                selected = next((item for item in usable if item["serial"] == preferred), None) if preferred else (usable[0] if len(usable) == 1 else None)
                error = None if selected else ("Authorize one USB device, or set DEALPILOT_SERIAL when several are connected")
                values = {"available": selected is not None, "connected": selected is not None,
                          "devices": devices, "serial": selected["serial"] if selected else None,
                          "state": "connected" if selected else "unavailable", "error": error}
            except Exception as exc:
                values = {"available": False, "connected": False, "state": "unavailable", "devices": [],
                          "serial": None, "error": str(exc)}
            with self._condition:
                self._device_status.update(values, checked_at=_now())
            return values

    @staticmethod
    def _native_search_url(platform, query):
        return adb_transport.native_search_url(platform, query)

    def _serial(self):
        with self._condition:
            serial = self._device_status.get("serial")
        if not serial:
            serial = self._probe_devices().get("serial")
        if not serial:
            raise RuntimeError(self._device_status.get("error") or "No authorized USB ADB device is available")
        return serial

    def observe(self, task_id=None):
        task_id = task_id or self._active_task_id
        if task_id is None:
            raise RuntimeError("Create a task before requesting task-scoped phone evidence")
        task = self.store.get_task(task_id)
        if task is None:
            raise KeyError(task_id)
        if task.get('mode', 'LIVE_WORKFLOW') != 'LIVE_WORKFLOW':
            raise RuntimeError('Offline runs use frozen evidence and cannot observe a phone')
        if task.get("archived_at"):
            raise RuntimeError("Restore the task before observing the phone")
        serial = self._serial()
        original_serial = (task.get("context", {}).get("runtime") or {}).get("serial")
        if original_serial and serial != original_serial:
            raise RuntimeError("The USB device differs from this task's original phone; create a new task")
        with self._device_lock:
            # A pending manual screenshot may acquire the executor only after a
            # concurrent delete. Recheck before the device recreates its folder.
            current = self.store.get_task(task_id)
            if current is None:
                raise KeyError(task_id)
            if current.get('archived_at') or task_id in self._archiving:
                raise RuntimeError('当前任务不可取证')
            if current.get('evidence_deleted') != task.get('evidence_deleted'):
                raise RuntimeError('截图已清理，已取消此前的取证请求；需要时请重新发起')
            return self._capture(task_id, serial, surface="manual_observation", tree=False)

    @timed('observation', 'capture')
    def _capture(self, task_id, serial, surface="unknown", tree=False, generation=None):
        if generation is not None:
            self._check(task_id, generation)
        started = time.monotonic()
        observation = self.device.observe(task_id, serial, tree=tree, surface=surface)
        duration = round((time.monotonic() - started) * 1000, 3)
        self.store.event(task_id, "OBSERVE", message=surface, data=observation, duration_ms=duration,
                         status="OK" if observation.get("ok") else "FAILED")
        if not observation.get("ok"):
            raise RuntimeError("Fresh phone observation failed: %s" % observation.get("detail", observation.get("error", "unknown")))
        with self._condition:
            if generation is not None:
                self._check(task_id, generation)
            task = self.store.get_task(task_id)
            context = copy.deepcopy(task.get("context") or {})
            context["latest_observation"] = observation
            self.store.update_task(task_id, {"context": context})
        return observation

    def _save(self, task_id, context, generation, **patch):
        with self._condition:
            self._check(task_id, generation)
            context.setdefault('runtime', {})['execution_profile'] = self.execution_profile
            latest = self.store.get_task(task_id).get("context") or {}
            # Background-only fields must survive a foreground checkpoint.
            for key in ("async_promotions", "experience_proposals", "recognitions", "latest_observation"):
                if key in latest:
                    context[key] = latest[key]
            patch["context"] = copy.deepcopy(context)
            return self.store.update_task(task_id, patch)

    def _human(self, task_id, context, generation, kind, title, instructions, next_stage, options=None):
        with self._condition:
            self._check(task_id, generation)
            state = context.setdefault("runtime", {})
            state["stage"] = next_stage
            self._owner("HUMAN", task_id, state.get("serial"))
            manual = {"type": kind, "title": title, "instructions": instructions,
                      "options": options or [], "platform": self.store.get_task(task_id).get("platform")}
            if kind == 'choose_product_goal':
                manual['research_id'] = context['current_product_options']['id']
            if kind == 'platform_verification' and next_stage == 'cart' and state.get('cart_step') == 'quote_review':
                draft = context.get(str(state.get('side', '')).lower() + '_cart_quote_draft') or {}
                if isinstance(draft.get('review_feedback'), dict):
                    manual['review_feedback'] = copy.deepcopy(draft['review_feedback'])
            phase = "CHOOSE" if kind == "choose_candidate" else ("USER_CART" if kind == "select_spec_and_add" else self.store.get_task(task_id).get("phase"))
            self._save(task_id, context, generation, status="HUMAN_WAIT", phase=phase, manual_request=manual)
            self._invalidate(task_id)
            self.store.event(task_id, "HUMAN_WAIT", message=title, data=manual, status="HUMAN_WAIT")
        raise _Interrupted()

    def _work(self):
        while not self._stopping.is_set():
            with self._condition:
                task_id = self._active_task_id
                task = self.store.get_task(task_id) if task_id else None
                if task and (task["status"] in TERMINAL or task.get("archived_at")):
                    self._active_task_id = task_id = None
                    self._owner("NONE")
                if task_id is None:
                    while self._queue:
                        candidate = self._queue.pop(0)
                        pending = self.store.get_task(candidate)
                        if pending and pending["status"] == "QUEUED" and not pending.get("archived_at") and candidate not in self._archiving:
                            self._active_task_id = task_id = candidate
                            break
                task = self.store.get_task(task_id) if task_id else None
                if task is None or task["status"] in {"PAUSED", "HUMAN_WAIT"}:
                    self._condition.wait(timeout=0.5)
                    continue
                flag = self._flag(task_id)
                generation = flag["generation"]
                if task["status"] == "QUEUED":
                    self.store.update_task(task_id, {"status": "RUNNING"})
                    self.store.event(task_id, "TASK_STATUS", message="RUNNING", status="RUNNING")
                self._running_task_id = task_id
            try:
                self._run(task_id, generation)
            except _Interrupted:
                pass
            except Exception as exc:
                with self._condition:
                    try:
                        self._check(task_id, generation)
                    except _Interrupted:
                        continue
                    self._owner("HUMAN", task_id)
                    self.store.update_task(task_id, {"status": "ERROR", "error": str(exc), "manual_request": None})
                    self.store.event(task_id, "ERROR", message=str(exc), status="ERROR")
                self._diagnose_async(task_id, str(exc))
            finally:
                with self._condition:
                    self._running_task_id = None
                    self._condition.notify_all()

    def close(self):
        if self._stopping.is_set():
            return
        self._stopping.set()
        with self._condition:
            task_ids = set(self._flags)
            if self._active_task_id:
                task_ids.add(self._active_task_id)
            for task_id in task_ids:
                self._invalidate(task_id)
            self._owner("NONE")
            self._condition.notify_all()
        for task_id in task_ids:
            self.engine.cancel(task_id)
        self._worker.join(timeout=5)
        self._probe_thread.join(timeout=4)
        with self._condition:
            pending = list(self._background_futures)
        if pending:
            concurrent.futures.wait(pending, timeout=5)
        self._background.shutdown(wait=False, cancel_futures=True)
        self.text_reader.close()

    def _submit_background(self, function, *args, task_ids=()):
        with self._condition:
            future = self._background.submit(function, *args)
            self._background_futures.add(future)
            self._background_tasks[future] = set(task_ids)

        def finished(done):
            with self._condition:
                self._background_futures.discard(done)
                self._background_tasks.pop(done, None)
        future.add_done_callback(finished)
        return future

    @timed('runtime', 'role_handoff', task_index=1, role_index=0)
    @timed('role', 'dispatch', task_index=1, role_index=0, soft_budget_ms=5000)
    def _call(self, role, task_id, generation, payload, observations=None):
        structured_ranking = role == 'product_matcher' and payload.get('subtask') == 'rank_candidates'
        if not structured_ranking:
            for observation in observations or []:
                if isinstance(observation, dict) and observation.get('native_state') and not observation.get('screenshot_path'):
                    self._ensure_visual(task_id, generation, observation)
        with self._condition:
            self._check(task_id, generation)
            flag = self._flag(task_id)
            cancellation = flag["cancelled"]
            state = self._role_states.setdefault(role, {})
            state.update(state="RUNNING", task_id=task_id, active_calls=state.get("active_calls", 0) + 1)
        prepare_started = time.monotonic()
        # Candidate ranking compares the extracted fields. Independent visual
        # review receives the screenshots; uploading them twice adds no evidence.
        structured_ranking = role == 'product_matcher' and payload.get('subtask') == 'rank_candidates'
        images = []
        refs = []
        for observation in observations or []:
            if not isinstance(observation, dict):
                continue
            path = observation.get("screenshot_path") or observation.get("path")
            if path and path not in images and not structured_ranking:
                images.append(str(path))
            ref = observation.get("observation_id") or observation.get("screenshot_url") or observation.get("url")
            if ref:
                refs.append(ref)
        task = self.store.get_task(task_id)
        task_context = task.get('context') or {}
        side = (task_context.get('runtime') or {}).get('side', task.get('side'))
        notes = [copy.deepcopy(note) for note in task_context.get('human_notes', []) if note.get('side') == side]
        choice = max((i for i, note in enumerate(notes) if note.get('type') == 'choose_candidate'), default=-1)
        notes = [note for i, note in enumerate(notes) if note.get('type') in {'clarify', 'direct_keyword_search'}
                 or (i >= choice and note.get('type') in {'choose_candidate', 'select_spec_and_add', 'platform_verification'})]
        request = {"task_input": task["input"], "phase": task.get("phase"), "side": task.get("side"),
                   "platform": task.get("platform"), "input_refs": refs,
                   "interaction_policy": task_context.get("interaction_policy", {}),
                   "human_clarifications": notes,
                   "selected_candidate": task_context.get(str(side).lower() + '_selected_candidate'), **payload}
        if role == 'page_info':
            # A listing is an identity expectation, never evidence for the new
            # screenshot. Exclude its historical IDs, coordinates and judgments.
            for key in ('selected_candidate', 'chosen_candidate'):
                if isinstance(request.get(key), dict):
                    request[key] = {k: v for k, v in request[key].items()
                                    if k in {'title', 'shop', 'visible_attributes', 'attributes'}}
        if role == 'page_info' and payload.get('subtask') == 'READ_OFFERS':
            request = {key: request[key] for key in ('subtask', 'phase', 'side', 'platform', 'input_refs', 'product',
                                                    'human_clarifications')
                       if key in request}
        request = scope_cart_request(role, request, task_context)
        if task_context.get('user_guidance'):
            request['user_guidance'] = task_context['user_guidance']
        if self.fused and role in {'navigator', 'page_info'} and observations:
            ocr = self.text_reader.read(observations[0])
            if ocr:
                request['pc_ocr'] = {k: ocr[k] for k in ('engine', 'observation_id', 'image_sha256')}
                request['pc_ocr']['engine_version'] = ocr.get('engine_version')
                request['pc_ocr'].update(records=ocr['records'][:100], truncated=len(ocr['records']) > 100)
                self.store.event(task_id, 'PC_OCR', role='runtime', message='PC 本地读取文字位置，作为图像判断的辅助证据',
                                 duration_ms=ocr.get('duration_ms'), data={'cache_hit': ocr.get('cache_hit'),
                                 'records': len(ocr['records']), 'observation_id': observations[0].get('observation_id')})
        offer_proof = None
        if role == 'page_info' and payload.get('subtask') == 'READ_OFFERS' and len(observations or []) == 1:
            current = observations[0]
            panel = offer_panel(current, self.text_reader.read(current))
            if panel and panel.get('landmarks'):
                offer_proof = {**panel, 'observation_id': current.get('observation_id')}
                request['current_page_evidence'] = copy.deepcopy(offer_proof)
        if role in {'navigator', 'page_operator'}:
            request['navigation_feedback'] = {k: v for k, v in (task_context.get('navigation_feedback') or {}).items()
                                              if k != 'observation'}
            if isinstance(request.get('selected_candidate'), dict):
                request['selected_candidate'] = {key: value for key, value in request['selected_candidate'].items()
                                                 if key not in {'x', 'y', 'x2', 'y2', 'location'}}
        if structured_ranking:
            request['evidence_mode'] = 'structured_candidates_with_independent_visual_review'
        elif observations:
            request["observations"] = [native_navigation.model_evidence(o) if o.get('native_state') else o for o in observations]
            first = observations[0]
            if first.get("width"):
                request["image_size"] = {"width": first["width"], "height": first["height"]}
        prepared_ms = (time.monotonic() - prepare_started) * 1000
        try:
            for attempt in range(2):
                try:
                    response = self.engine.call(role, task_id, request, images=images or None,
                                                cancelled=lambda: cancellation.is_set() or self._stopping.is_set())
                    break
                except EngineError as error:
                    self._check(task_id, generation)
                    if is_retry_limit(error):
                        current = copy.deepcopy(self.store.get_task(task_id).get('context') or {})
                        original = (current.get('pending_user_supplement') or {}).get('original_stage')
                        self._human(task_id, current, generation, 'platform_verification', '本步骤已达到 2 次重试上限',
                                    str(error), original or current['runtime']['stage'])
                    transient = re.search(r'timeout|timed out|超时|时间预算|disconnect|connection reset|HTTP (?:502|503|504)', str(error), re.I)
                    # All independent workers are read-only; even the operator
                    # only proposes a guarded action. Retry the model request,
                    # never the already-sent device action or a human handoff.
                    if (attempt or not transient or payload.get('web_search') or payload.get('subtask') == 'resolve_current_product'
                            or getattr(self.engine, 'bounded_role_deadlines', False)):
                        raise
                    self.store.event(task_id, 'ROLE_RETRY', role=role, message='只读角色临时调用失败，限重试一次',
                                     data={'attempt': 2, 'input_refs': refs, 'subtask': payload.get('subtask'),
                                           'reason': str(error), 'phone_action_replayed': False})
            validation_started = time.monotonic()
            with self._condition:
                self._check(task_id, generation)
            if not isinstance(response, dict) or not isinstance(response.get("data"), dict):
                raise RuntimeError("%s returned no structured result" % role)
            if response.get("status") == "FAILED":
                raise RuntimeError("%s failed: %s" % (role, response.get("summary", "unknown")))
            if offer_proof:
                response = self._apply_offer_page_proof(task_id, response, offer_proof, refs)
            self.store.event(task_id, 'ROLE_HANDOFF', role=role, message='输入组装与结果校验耗时',
                             data={'subtask': payload.get('subtask'), 'input_refs': refs,
                                   'input_bytes': len(json.dumps(request, ensure_ascii=False).encode('utf-8')),
                                   'handoff_prepare_ms': round(prepared_ms, 3),
                                   'result_validation_ms': round((time.monotonic() - validation_started) * 1000, 3)})
            if role == 'evidence_reviewer':
                result = response['data']
                self.store.event(task_id, 'ROLE_REVIEW_DECISION', role=role, message=response.get('summary', ''),
                                 data={'subtask': payload.get('subtask'), 'blocking': bool(result.get('blocking')),
                                       'verdict': result.get('verdict'), 'issues': result.get('issues') or [],
                                       'input_refs': refs, 'correction_confirmed': False})
            return response
        finally:
            with self._condition:
                state = self._role_states[role]
                state["active_calls"] = max(0, state.get("active_calls", 1) - 1)
                state["state"] = "RUNNING" if state["active_calls"] else "IDLE"

    def _apply_offer_page_proof(self, task_id, response, proof, refs):
        """Local controls prove the layer; the model supplies its visible terms."""
        model_page = (response.get('data') or {}).get('page') or {}
        if (response.get('status') not in {'SUCCESS', 'PARTIAL'} or not proof
                or proof.get('observation_id') not in refs or not proof.get('landmarks')
                or proof.get('page_type') != 'OFFER_PANEL' or not proof.get('page_loaded')
                or model_page.get('page_type') in {'LOGIN', 'VERIFICATION'}
                or any(o.get('blocking') and o.get('type') not in {
                    'PANEL', 'OFFER_PANEL', 'DISCOUNT_PANEL', 'PROMOTION_PANEL'} for o in model_page.get('overlays', []))):
            return response
        corrected = copy.deepcopy(response)
        corrected['data']['page'] = {k: copy.deepcopy(proof[k]) for k in ('platform', 'page_type', 'page_loaded', 'overlays')}
        if corrected['data']['page'] != model_page:
            self.store.event(task_id, 'PAGE_FACTS_RECONCILED', role='runtime',
                message='当前图已核实优惠弹层，保留关闭控件与层级证据，优惠读取结果不覆盖页面判断',
                data={'observation_id': proof['observation_id'], 'model_page': model_page,
                      'verified_page': corrected['data']['page'], 'source': proof.get('evidence_source')})
        return corrected

    def _parallel(self, task_id, generation, requests, observations=None):
        futures = [self._submit_background(self._call, role, task_id, generation, payload, observations, task_ids=(task_id,))
                   for role, payload in requests]
        return [future.result() for future in futures]

    def _ensure_visual(self, task_id, generation, observation):
        with self._device_lock:
            self._check(task_id, generation)
            if observation.get('screenshot_path') or not hasattr(self.device, 'ensure_visual'):
                return
            old_id = observation.get('observation_id')
            fresh = self.device.ensure_visual(task_id, observation['serial'], observation)
            if not fresh.get('ok'):
                raise RuntimeError('Visual evidence acquisition failed: %s' % fresh.get('error'))
            observation.clear()
            observation.update(fresh)
            self._check(task_id, generation)
            self.store.event(task_id, 'VISUAL_FALLBACK', role='runtime',
                             message='按需补充原始截图，保留新页面状态和证据编号', data=fresh)
            with self._condition:
                context = copy.deepcopy(self.store.get_task(task_id).get('context') or {})
                if (context.get('latest_observation') or {}).get('observation_id') == old_id:
                    context['latest_observation'] = copy.deepcopy(fresh)
                    self.store.update_task(task_id, {'context': context})

    def _navigation_budget(self, task_id):
        return span(self.store, task_id, 'navigation', 'step', soft_budget_ms=5000)

    @timed('navigation', 'goal', soft_budget_ms=5000)
    def _drive(self, *args, **kwargs):
        return super()._drive(*args, **kwargs)

    def _local_operation(self, task_id, context, observation, recognized, facts):
        if (context['runtime'].get('returning_unavailable_candidate')
                or self._promotion_scope(context) in context.get('skipped_promotion_scopes', [])):
            recognized = {**recognized, 'promotion_claim': None, 'verified_free_red_packet': False}
            if context['runtime'].get('returning_unavailable_candidate'):
                facts = {**(facts or {}), 'navigation_intent': 'RETURN_RESULTS'}
        delivery = context.get('pending_text_delivery') or {}
        if (self.fused and delivery.get('observation_id') == observation.get('observation_id')
                and recognized.get('page_type') == 'SEARCH_INPUT' and recognized.get('search_scope') == 'GLOBAL'):
            recognized = {**recognized, 'search_text_delivery': delivery}
        data = native_navigation.operation(observation, recognized, facts or {}, context)
        source = 'android_accessibility'
        if data is None:
            data = native_navigation.visual_operation(observation, recognized, facts or {})
            source = recognized.get('evidence_source') if recognized.get('evidence_source') == 'pc_control_regions' else 'current_visual_landmarks'
            if data and data.get('action'):
                anchor = visual_action_anchor(observation, data['action'], context.get('visual_action_anchors', []))
                if anchor:
                    data['action'].update(x=anchor['x'], y=anchor['y'])
                    source = 'verified_icon_region'
        if data is not None:
            state = observation.get('native_state') or {}
            self.store.event(task_id, 'LOCAL_OPERATION', role='runtime',
                             message='当前结构化页面支持本地动作，效果仍需后续证据验证',
                             data={'observation_id': observation.get('observation_id'), 'local_fast_path': True,
                                   'state_version': state.get('stateVersion'), 'event_sequence': state.get('eventSequence'),
                                   'observer_epoch': state.get('observerEpoch'), 'operation': data.get('action', {}).get('type'),
                                   'goal_reached': data.get('goal_reached'), 'evidence_source': source,
                                   'profile_id': recognized.get('profile_id'),
                                   'x': data.get('action', {}).get('x'), 'y': data.get('action', {}).get('y')})
        return data

    @staticmethod
    def _observation_platform(observation, platform):
        return native_navigation.PLATFORMS.get(observation.get('package')) == platform

    _same_page_surface = staticmethod(same_surface)

    @staticmethod
    def _input_controls_unchanged(before, after, page, allow_field_resize=False):
        if not same_surface(before, after):
            return False
        if all((o.get('native_state') or {}).get('protocol') == 1 for o in (before, after)):
            old = native_navigation.search_input_controls(before)
            new = native_navigation.search_input_controls(after)
            if not old or not new:
                return False
            field, current = old['field'], new['field']
            if any(field.get(k) != current.get(k) for k in ('resource_id', 'class', 'editable')):
                return False
            if allow_field_resize:
                # Typing reveals/hides the clear icon. Only the right edge of
                # this same input may resize, inside the fixed header controls.
                a, b = field['bounds'], current['bounds']
                if (any(abs(a[i] - b[i]) > 12 for i in (0, 1, 3))
                        or b[2] - b[0] < after['width'] * .30
                        or (b[1] < new['submit']['bounds'][3] and b[3] > new['submit']['bounds'][1]
                            and b[2] > new['submit']['bounds'][0])):
                    return False
            elif max(abs(a - b) for a, b in zip(field['bounds'], current['bounds'])) > 12:
                return False
            # The field value may change after our acknowledged input. Its
            # unchanged value is checked separately before dispatching input.
            return all((rebound := resolve_target(old[k], after)) and rebound.get('id') == new[k].get('id')
                       and not target_obscured(after, new[k]) for k in ('back', 'submit')) and not target_obscured(after, current)
        boxes = page.get('matched_regions') or []
        if len(boxes) < 2:
            points = [p for p in page.get('landmarks', []) if re.search(r'返回|搜索按钮|^搜索$', p.get('label', ''))]
            boxes = [[max(0, p['x'] - 20), max(0, p['y'] - 20), min(before['width'], p['x'] + 21), min(before['height'], p['y'] + 21)] for p in points[:2]]
        return len(boxes) >= 2 and all(region_unchanged(before, after, box) for box in boxes[:2])

    # Fallback identity/footer bands (fractions of height) when page_info did
    # not return reusable bounds: main image + title/price, and the action bar.
    DETAIL_FALLBACK_BANDS = ((0.08, 0.55), (0.90, 1.0))

    def _same_detail_regions(self, context, observation):
        """Locally prove the restored page is the same product detail as before the offer panel."""
        side = context['runtime']['side'].lower()
        candidate_id = (context.get(side + '_selected_candidate') or {}).get('id')
        proofs = [proof for proof in context.get('local_page_regions', [])
                  if proof.get('side') == side and proof.get('candidate_id') == candidate_id]
        if any(same_surface(proof['observation'], observation) and len(proof['regions']) >= 2
               and all(region_similar(proof['observation'], observation, box) for box in proof['regions'])
               for proof in proofs):
            return True
        if proofs:
            return False  # Learned regions exist and disagree; never fall back to a coarser guess.
        progress = context.get(side + '_detail_offer_progress') or {}
        entry = progress.get('entry_observation')
        if progress.get('candidate_id') != candidate_id or not entry or not entry.get('screenshot_path'):
            return False
        width, height = entry.get('width'), entry.get('height')
        if not (isinstance(width, int) and isinstance(height, int)) or not same_surface(entry, observation):
            return False
        bands = [[0, int(height * top), width, int(height * bottom)] for top, bottom in self.DETAIL_FALLBACK_BANDS]
        return all(region_similar(entry, observation, box) for box in bands)

    def _matching_detail_proof(self, context, observation):
        side = context.get('runtime', {}).get('side', '').lower()
        candidate_id = (context.get(side + '_selected_candidate') or {}).get('id')
        if not candidate_id:
            return None
        for proof in reversed(context.get('local_page_regions', [])):
            before = proof['observation']
            if (proof.get('side') != side or proof.get('candidate_id') != candidate_id
                    or before.get('serial') != observation.get('serial')
                    or before.get('task_id') != observation.get('task_id')
                    or not same_surface(before, observation) or len(proof['regions']) != 2
                    or not self._page_matches(proof['page'], 'PRODUCT_DETAIL', context.get(side + '_platform'))):
                continue
            if not region_unchanged(before, observation, proof['regions'][0]):
                continue
            if 'footer_action_bounds' not in proof:
                proof['footer_action_bounds'] = detail_footer_bounds(before, proof['regions'][1], self.text_reader.read(before))
            if region_unchanged(before, observation, proof['footer_action_bounds']):
                return proof
        return None

    def _record_page(self, task_id, context, generation, observation, page):
        self._check(task_id, generation)
        page = copy.deepcopy(page)
        delivery = context.get('pending_text_delivery') or {}
        if (delivery.get('observation_id') == observation.get('observation_id')
                and page.get('page_type') == 'SEARCH_INPUT' and page.get('search_scope') == 'GLOBAL'):
            page['search_text_delivery'] = delivery
        if (page.get('page_type') == 'SEARCH_INPUT' and page.get('search_scope') == 'GLOBAL'
                and page.get('page_loaded') and not any(o.get('blocking') for o in page.get('overlays', []))
                and (observation.get('native_state') or {}).get('protocol') == 1
                and native_navigation.search_input_controls(observation)):
            context['native_search_input_proof'] = {'side': context['runtime'].get('side'),
                'observation': {k: observation[k] for k in ('package', 'serial', 'width', 'height', 'foreground',
                    'native_state', 'targets', 'screenshot_path', 'observation_id') if k in observation}}
        latest = self.store.get_task(task_id).get('context') or {}
        cache = copy.deepcopy(latest.get('recognitions') or {})
        cache[observation.get('observation_id')] = page
        while len(cache) > 24:
            cache.pop(next(iter(cache)))
        self.store.update_task(task_id, {'context': {**latest, 'recognitions': cache}})
        pending = context.get('pending_action_proof') or {}
        if pending and pending.get('result_observation_id') == observation.get('observation_id'):
            ok, reason = self._navigation_effect(pending['action'], pending['before'], page, pending['observation'], observation)
            self.store.event(task_id, 'ACTION_RESULT', role='navigator', message=reason,
                             status='VERIFIED' if ok else 'PARTIAL', data={'request_id': pending['request_id'],
                             'effect_verified': ok, 'sent': pending['sent'], 'actual_effect': page,
                             'verification_source': 'next_frame_facts'})
            if ok:
                ledger_for(self).confirm(task_id, pending['action'].get('_retry_ticket'))
                self.visual_profiles.learn_search_open(pending['action'], pending['observation'], observation, pending['before'], page)
                remember_visual_action(context, pending['action'], pending['observation'])
                if pending['action'].get('native_intent') == 'OPEN_SEARCH' and page.get('search_scope') == 'GLOBAL':
                    context['global_search_entry_proof'] = {'side': context['runtime'].get('side'),
                        'observation': {k: observation[k] for k in ('package', 'serial', 'width', 'height', 'foreground', 'native_state') if k in observation},
                        'evidence_ref': observation.get('observation_id')}
                context.pop('navigation_feedback', None)
                context['unconfirmed_navigation_targets'] = [item for item in context.get('unconfirmed_navigation_targets', [])
                    if (item.get('previous_action') or {}).get('native_intent') != pending['action'].get('native_intent')]
            elif pending.get('sent') and pending['action'].get('type') == 'tap':
                context['navigation_feedback'] = {'previous_action': pending['action'], 'actual_page': page,
                    'observation_id': observation.get('observation_id'), 'observation': observation,
                    'effect_verified': False,
                    'instruction': 'The tap was sent but the expected page did not open. Choose a different current control; do not repeat the same coordinates or the same summary label.'}
                previous_failures = context.setdefault('unconfirmed_navigation_targets', [])
                previous_failures.append({'previous_action': pending['action'], 'effect_verified': False,
                    'observation': {k: observation[k] for k in ('package', 'width', 'height', 'native_state', 'foreground') if k in observation}})
                context['unconfirmed_navigation_targets'] = previous_failures[-8:]
            context.pop('pending_action_proof', None)
        self._save(task_id, context, generation)

    def _learn_info_regions(self, task_id, context, generation, observation, data):
        boxes = []
        for key in ('identity_bounds', 'footer_bounds'):
            box = data.get(key)
            if (isinstance(box, list) and len(box) == 4 and all(type(v) is int for v in box)
                    and 0 <= box[0] < box[2] <= observation['width']
                    and 0 <= box[1] < box[3] <= observation['height']):
                boxes.append(box)
        if len(boxes) == 2 and boxes[0][3] < boxes[1][1]:
            proofs = context.setdefault('local_page_regions', [])
            side = context['runtime']['side'].lower()
            footer = detail_footer_bounds(observation, boxes[1], self.text_reader.read(observation))
            proofs.append({'observation': observation, 'page': data['page'], 'regions': boxes, 'footer_action_bounds': footer,
                           'side': side, 'candidate_id': (context.get(side + '_selected_candidate') or {}).get('id')})
            context['local_page_regions'] = proofs[-6:]
            self.store.event(task_id, 'DETAIL_REGIONS_SAVED', role='runtime',
                             message='记录商品标题与主要按钮，关闭优惠后复用详情', data={'regions': [boxes[0], footer]})

    def _rebind_fused_action(self, task_id, context, generation, action, observation, page, goal):
        if action.get('native_intent') in {'CLAIM_PROMOTION', 'CLAIM_FREE_RED_PACKET'}:
            self.store.event(task_id, 'PROMOTION_RECORD_ONLY', role='runtime',
                message='红包和优惠券仅记录，领取动作未发送', data={'sent': False})
            return None
        action['_retry_ticket'] = self._reserve_action_attempt(task_id, context, generation, action)
        fresh = self._capture(task_id, context['runtime']['serial'], 'verify_fused_target', generation=generation)
        if action.get('native_intent') not in {'CLOSE_AD', 'CLAIM_FREE_RED_PACKET', 'CLAIM_PROMOTION', 'DISMISS_FAILED_PROMOTION'}:
            fresh = self._settle_page_popups(task_id, context, generation, fresh,
                                              preserve_offer_panel=action.get('native_intent') == 'CLOSE_PANEL')
            current = self._fast_page(fresh)
            intended_panel = (action.get('native_intent') == 'CLOSE_PANEL' and (
                (current or {}).get('page_type') == 'OFFER_PANEL' or any(
                o.get('type') == 'LIMITED_TIME_SUBSIDY' for o in (current or {}).get('overlays', []))))
            if ((current or {}).get('evidence_source') == 'pc_promotional_overlay'
                    and not intended_panel
                    and any(o.get('blocking') for o in current.get('overlays', []))):
                self._record_page(task_id, context, generation, fresh, current)
                self.store.event(task_id, 'STALE_ACTION_REJECTED', role='runtime',
                                 message='当前仍有弹窗遮挡，保留业务步骤，先处理弹窗', data={'sent': False})
                return None
        if action.get('type') in {'open_app', 'open_link', 'wait'}:
            return fresh
        if self.fused and action.get('type') == 'tap' and fresh.get('screenshot_path'):
            from pc_navigation import claim_control_at_point
            if claim_control_at_point(fresh, self.text_reader.read(fresh), action.get('x'), action.get('y')):
                self.store.event(task_id, 'PROMOTION_RECORD_ONLY', role='runtime',
                    message='当前点击位置是领取按钮，仅记录，点击未发送',
                    data={'sent': False, 'reason': 'claim_control_under_point'})
                return None
        valid = same_surface(observation, fresh)
        rejection_reason = 'foreground_window_changed' if not valid else 'target_region_pixels_changed'
        failed_targets = context.get('unconfirmed_navigation_targets', []) + [context.get('navigation_feedback') or {}]
        for feedback in failed_targets:
            previous = feedback.get('previous_action') or {}
            if not (valid and action.get('type') == previous.get('type') == 'tap'
                and action.get('native_intent') == previous.get('native_intent')
                and all(type(a.get(k)) is int for a in (action, previous) for k in ('x', 'y'))
                and max(abs(action[k] - previous[k]) for k in ('x', 'y')) <= 12
                and feedback.get('effect_verified') is False
                and same_surface(feedback.get('observation') or {}, fresh)):
                continue
            self.store.event(task_id, 'STALE_ACTION_REJECTED', role='runtime',
                             message='同一点击已发送但未打开目标，停止重复点击，改按当前页面重新定位',
                             data={'sent': False, 'reason': 'repeated_unverified_target'})
            return None
        if action.get('type') == 'tap':
            x, y = action.get('x'), action.get('y')
            valid = valid and type(x) is int and type(y) is int and 0 <= x < observation['width'] and 0 <= y < observation['height']
            if valid:
                box = [max(0, x - 40), max(0, y - 40), min(observation['width'], x + 41), min(observation['height'], y + 41)]
                native_target = (action.get('target_id')
                    and all((o.get('native_state') or {}).get('protocol') == 1 for o in (observation, fresh)))
                if native_target:
                    # Tree references are local to one observation. Rebind
                    # every bound tap, including submit, before dispatch.
                    expected = next((t for t in observation.get('targets', []) if t.get('id') == action['target_id']), None)
                    if expected and not expected.get('text'):
                        semantics = descendant_labels(expected, observation)
                        if semantics:
                            expected = {**expected, 'semantic_children': semantics}
                        elif action.get('target_text'):
                            expected = {**expected, 'semantic_label': action['target_text']}
                    target = resolve_target(expected, fresh)
                    preferred = None
                    if target and expected:
                        preferred = (x + target['bounds'][0] - expected['bounds'][0],
                                     y + target['bounds'][1] - expected['bounds'][1])
                    point = unobscured_point(fresh, target['bounds'], preferred) if target else None
                    valid = bool(target and target.get('clickable') and point
                                 and expected['bounds'][0] <= x < expected['bounds'][2]
                                 and expected['bounds'][1] <= y < expected['bounds'][3])
                    rejection_reason = 'native_target_changed_or_obscured'
                    if valid:
                        action.update(target_id=target['id'], x=point[0], y=point[1])
                        is_search_open = action.get('native_intent') == 'OPEN_SEARCH'
                        current_popup = self._fast_page(fresh) if action.get('native_intent') == 'CLOSE_AD' else None
                        is_current_close = bool(current_popup and any(
                            n.get('target_id') == target['id'] and n.get('label') == '关闭广告'
                            for n in current_popup.get('landmarks', [])))
                        is_search_submit = (action.get('native_intent') == 'SUBMIT_SEARCH'
                            and page.get('page_type') == 'SEARCH_INPUT' and page.get('search_scope') == 'GLOBAL'
                            and self._input_controls_unchanged(observation, fresh, page))
                        valid = is_search_open or is_search_submit or is_current_close or region_unchanged(observation, fresh, box)
                        self.store.event(task_id, 'SEARCH_CONTROLS_REBOUND' if is_search_open else 'NATIVE_TARGET_REBOUND', role='runtime',
                            message='已按当前控件语义与边界重新绑定，未沿用旧树编号',
                            data={'local_fast_path': True, 'evidence_source': 'android_accessibility_target',
                                  'target_id': target['id']})
                elif action.get('native_intent') == 'OPEN_SEARCH' and page.get('profile_id'):
                    controls = self.visual_profiles.rebind_search_open(action, page, fresh)
                    valid = controls is not None
                    if valid:
                        page = controls
                        self.store.event(task_id, 'SEARCH_CONTROLS_REBOUND', role='runtime',
                                         message='搜索入口的固定控件已核实，忽略框内轮播文案',
                                         data={'local_fast_path': True, 'evidence_source': 'pc_control_regions'})
                else:
                    valid = region_unchanged(observation, fresh, box)
            if action.get('native_intent') == 'OPEN_DISCOUNT_PANEL':
                valid = valid and self._same_detail_regions(context, fresh)
        elif action.get('type') == 'type_text':
            scope_verified = page.get('page_type') == 'SEARCH_INPUT' and page.get('search_scope') == 'GLOBAL'
            valid = valid and scope_verified
            if not scope_verified:
                rejection_reason = 'global_search_scope_unverified'
            elif valid:
                valid = self._input_controls_unchanged(observation, fresh, page)
                rejection_reason = 'search_input_controls_changed_or_obscured'
                if action.get('native_intent') == 'TYPE_SEARCH' and action.get('target_id'):
                    expected = next((t for t in observation.get('targets', []) if t.get('id') == action['target_id']), None)
                    target = resolve_target(expected, fresh)
                    valid = bool(valid and target and target.get('editable') and not target_obscured(fresh, target))
                    if valid:
                        action.update(target_id=target['id'], x=target['center'][0], y=target['center'][1])
        elif action.get('type') == 'back':
            # Close only the currently verified panel/detail; the new frame
            # must still be verified after Android accepts the back action.
            valid = valid and ((page.get('page_loaded') and page.get('page_type') in {'OFFER_PANEL', 'PRODUCT_DETAIL', 'CART', 'SKU_PANEL'})
                or (action.get('native_intent') == 'DISMISS_FAILED_PROMOTION'
                    and any(o.get('blocking') for o in page.get('overlays', []))
                    and any(o.get('blocking') for o in (self._fast_page(fresh) or {}).get('overlays', []))))
        elif action.get('type') == 'swipe' and action.get('native_intent') == 'LOCATE_SELECTED_CANDIDATE':
            current = self._fast_page(fresh)
            valid = valid and self._page_matches(page, 'SEARCH_RESULTS', page.get('platform')) and page.get('search_scope') == 'GLOBAL'
            if current:
                valid = (valid and self._page_matches(current, 'SEARCH_RESULTS', page.get('platform'))
                         and current.get('search_scope') == 'GLOBAL'
                         and current.get('search_query') == page.get('search_query'))
            else:
                # Recommendations may refresh below the header. The last
                # verified list header must still belong to this same surface.
                valid = valid and region_unchanged(observation, fresh,
                    [0, 0, observation['width'], max(1, int(observation['height'] * .18))])
            rejection_reason = 'selected_candidate_list_changed_or_unverified'
        if not valid:
            self.store.event(task_id, 'STALE_ACTION_REJECTED', role='runtime',
                             message='目标局部校验未通过，保留新图重新定位，未重放旧位置',
                             data={'sent': False, 'reason': rejection_reason})
            return None
        self._record_page(task_id, context, generation, fresh, {**page, 'evidence_source': 'current_target_region'})
        return fresh

    @timed('page', 'popup_guard', soft_budget_ms=10000)
    def _settle_page_popups(self, task_id, context, generation, observation, preserve_offer_panel=False):
        """Shared check after entry and before input; preserve the current step."""
        if context['runtime'].get('returning_unavailable_candidate'):
            return observation
        for attempt in range(ATTEMPT_LIMIT + 1):
            self._check(task_id, generation)
            self._recover_unavailable_candidate(task_id, context, generation, observation)
            page = self._fast_page(observation)
            business_panel = (page or {}).get('page_type') == 'OFFER_PANEL'
            self._record_promotion_observation(task_id, context, generation, observation, page or {})
            if preserve_offer_panel and any(o.get('type') == 'LIMITED_TIME_SUBSIDY' for o in (page or {}).get('overlays', [])):
                return observation
            if (not page or page.get('page_type') in {'LOGIN', 'VERIFICATION'}
                    or not any(o.get('blocking') for o in page.get('overlays', []))):
                if page and context.get('pending_action_proof'):
                    self._record_page(task_id, context, generation, observation, page)
                return observation
            if attempt == ATTEMPT_LIMIT:
                self._human(task_id, context, generation, 'platform_verification', '弹窗仍需处理',
                            '弹窗处理已尝试 3 次（首次加 2 次重试），当前仍有遮挡。请补充说明或手动处理后继续核实。', context['runtime']['stage'])
            operation = self._local_operation(task_id, context, observation, page, {'navigation_intent': 'HANDLE_POPUP'})
            action = (operation or {}).get('action') or {}
            if business_panel:
                return observation
            if action.get('native_intent') != 'CLOSE_AD':
                if (page or {}).get('promotion_observation'):
                    self._human(task_id, context, generation, 'platform_verification', '请关闭当前红包或优惠券弹窗',
                        '可见内容已记录。请手动关闭遮挡的弹窗后继续，无需领取红包或优惠券。', context['runtime']['stage'])
                return observation
            self.store.event(task_id, 'PAGE_POPUP_HANDLING', role='runtime',
                             message='关闭当前遮挡弹窗，红包和优惠券仅记录',
                             data={'attempt': attempt + 1, 'operation': action['native_intent'], 'local_fast_path': True})
            fresh = self._rebind_fused_action(task_id, context, generation, action, observation, page, 'Handle the current popup')
            if fresh is None:
                observation = self.store.get_task(task_id)['context']['latest_observation']
                continue
            observation = self._execute(task_id, context, generation, action, fresh, 'Handle popup and resume the current step',
                                        defer_navigation_review=True, _allow_popup_watch=False)
            self._recover_unavailable_candidate(task_id, context, generation, observation)
        return observation

    def _record_promotion_observation(self, task_id, context, generation, observation, page):
        visible = page.get('promotion_observation')
        if not visible:
            return
        side = context['runtime']['side'].lower()
        record = {**visible, 'platform': page.get('platform'), 'side': side,
                  'candidate_id': (context.get(side + '_selected_candidate') or {}).get('id')}
        key = hashlib.sha256(json.dumps(record, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        records = context.setdefault('promotion_observations', [])
        if any(item.get('id') == key for item in records):
            return
        record.update(id=key, observation_id=observation.get('observation_id'),
                      screenshot_url=observation.get('screenshot_url'))
        records.append(record)
        context['promotion_observations'] = records[-40:]
        self.store.event(task_id, 'PROMOTION_RECORDED', role='runtime',
            message='已记录可见红包或优惠券，仅记录、不自动领取，未计入额外减免', data=record)
        self._save(task_id, context, generation)

    def _promotion_received(self, observation):
        return (self._fast_page(observation) or {}).get('promotion_received') is True

    def _record_promotion_received(self, task_id, context, generation):
        pass

    @staticmethod
    def _promotion_scope(context):
        runtime = context['runtime']
        side = runtime['side'].lower()
        return ':'.join(str(v or '') for v in (side, runtime.get('stage'),
                        (context.get(side + '_selected_candidate') or {}).get('id')))

    def _promotion_failure(self, observation):
        texts = [str(t.get('text') or '') for t in observation.get('targets', [])]
        ocr = self.text_reader.read(observation) or {}
        texts.extend(str(r.get('text') or '') for r in ocr.get('records', []))
        text = ''.join(texts)
        if re.search(r'红包|领取|优惠券', text) and re.search(
                r'失效|过期|领完|抢光|无法领取|领取失败|领取异常|领取上限|不符合.{0,6}条件|稍后再试|网络异常|系统繁忙', text):
            return '当前红包或优惠领取异常，跳过领取并继续原步骤'
        return None

    def _skip_promotion_claim(self, task_id, context, generation, observation, reason):
        scope = self._promotion_scope(context)
        skipped = context.setdefault('skipped_promotion_scopes', [])
        if scope in skipped:
            return
        skipped.append(scope)
        self.store.event(task_id, 'PROMOTION_CLAIM_SKIPPED', role='runtime', message=reason,
                         data={'scope': scope, 'observation_id': observation.get('observation_id'),
                               'received_verified': False, 'resume_stage': context['runtime']['stage']})
        self._save(task_id, context, generation)

    def _recover_unavailable_candidate(self, task_id, context, generation, observation, reason=None):
        runtime = context['runtime']
        side = runtime['side'].lower()
        if (runtime.get('returning_unavailable_candidate') or not context.get(side + '_selected_candidate')
                or runtime.get('stage') not in {'open_candidate', 'detail_offer', 'cart'}):
            return
        if reason is None:
            # Require explicit visible failure text, not an inferred lack of offers.
            texts = [str(t.get('text') or '') for t in observation.get('targets', [])]
            reason = next((t for t in texts if re.fullmatch(
                r'(?:该商品)?(?:已售罄|已下架|商品已下架|暂时无货|商品不存在|商品已失效)', t.strip())), None)
        if not reason:
            return
        runtime['returning_unavailable_candidate'] = True
        self.store.event(task_id, 'CANDIDATE_UNAVAILABLE', role='runtime', message=reason,
                         data={'observation_id': observation.get('observation_id')})
        try:
            self._drive(task_id, context, generation,
                'Return to the exact global search results. Close blocking promotion panels and return from unavailable detail. Do not claim promotions or open another product.',
                {'platform': context[side + '_platform'], 'search_query': context.get(side + '_search_query'),
                 'navigation_intent': 'RETURN_RESULTS'}, max_steps=6, stop_at_page='SEARCH_RESULTS',
                initial_observation=observation)
        finally:
            runtime.pop('returning_unavailable_candidate', None)
        for suffix in ('selected_candidate', 'candidate_analysis', 'candidate_scan', 'candidates',
                       'detail', 'detail_review', 'detail_offers', 'detail_offer_progress'):
            context.pop(side + '_' + suffix, None)
        context.pop('pending_action_proof', None)
        context.pop('page_info_cache', None)
        runtime['stage'] = 'collect_candidates'
        self._save(task_id, context, generation)
        self._collect_candidates(task_id, context, generation)

    @timed('cart', 'entry')
    def _prepare_cart_entry(self, task_id, context, generation):
        """A known cart goes directly to the combined facts reader."""
        observation = self._capture(task_id, context['runtime']['serial'], 'pc_cart_entry', generation=generation)
        page = self._fast_page(observation)
        platform = context[context['runtime']['side'].lower() + '_platform']
        # Promotional guards describe the overlay first. Keep independently
        # established cart structure for the bounded cart visibility recovery.
        cart_page = page if (page or {}).get('page_type') == 'CART' else assess_cart(observation, self.text_reader.read(observation))
        if ((cart_page or {}).get('page_type') == 'CART' and cart_page.get('platform') == platform
                or cart_activity(observation, platform)):
            observation = self._prepare_cart_observation(task_id, context, generation, observation)
            self.store.event(task_id, 'CART_ENTRY_LOCAL', role='runtime',
                             message='当前购物车直接读取商品事实，省去同图导航识别',
                             data={'observation_id': observation.get('observation_id'), 'local_fast_path': True,
                                   'navigation_model_skipped': True})
            return observation, True
        return observation, False

    @staticmethod
    def _empty_cart_body(observation):
        from PIL import Image, ImageStat
        try:
            with Image.open(observation['screenshot_path']) as image:
                body = image.convert('L').crop((0, int(image.height * .18), image.width, int(image.height * .80)))
                return ImageStat.Stat(body).stddev[0] < 4
        except (OSError, KeyError, ValueError):
            return False

    def _pause(self, task_id, seconds):
        """Wait for the phone to settle; returns True if the task was cancelled."""
        return self.clock.wait(self._flag(task_id)['cancelled'], seconds)

    @timed('cart', 'prepare_visibility', soft_budget_ms=8000)
    def _prepare_cart_observation(self, task_id, context, generation, observation):
        """At most two local recoveries and one uniquely verified dismiss tap."""
        deadline, closed = self.clock.monotonic() + 8.0, False
        platform = context[context['runtime']['side'].lower() + '_platform']
        for attempt in range(3):
            self._check(task_id, generation)
            context['latest_observation'] = observation
            ocr = self.text_reader.read(observation)
            page = native_navigation.assess(observation) or assess_cart(observation, ocr)
            if page and (page.get('platform') != platform or page.get('page_type') != 'CART'):
                return observation  # The business reader/navigation owns other pages.
            blocking = [o for o in (page or {}).get('overlays', []) if o.get('blocking')]
            if any(o.get('type') in {'LOGIN', 'VERIFICATION'} for o in blocking):
                self._human(task_id, context, generation, 'platform_verification', '购物车需要登录或验证',
                            '已到购物车，请完成当前登录或验证后继续。', 'cart')
            empty = cart_activity(observation, platform) and self._empty_cart_body(observation)
            if not blocking and not empty:
                return observation
            if attempt == 2 or self.clock.monotonic() >= deadline:
                self._human(task_id, context, generation, 'platform_verification',
                            '购物车信息仍被遮挡' if blocking else '购物车尚未加载完成',
                            '已到购物车，自动刷新后仍无法读取规格与数量。请处理当前遮挡或加载问题后继续。', 'cart')
            self.store.event(task_id, 'CART_VISIBILITY_RECOVERY', role='runtime',
                             message='已到购物车，目标信息被遮挡或未加载，进行有界自动恢复',
                             data={'attempt': attempt + 1, 'reason': 'blocking_overlay' if blocking else 'empty_body',
                                   'observation_id': observation.get('observation_id'), 'local_fast_path': True})
            closes = [n for n in (page or {}).get('landmarks', []) if n.get('label') == '关闭补贴弹窗']
            if len(closes) == 1 and not closed:
                close = closes[0]
                action = {'type': 'tap', 'native_intent': 'CLOSE_AD', 'target_text': close['label'],
                          'x': close['x'], 'y': close['y'], 'expected_effect': 'Dismiss only the promotional overlay'}
                fresh = self._rebind_fused_action(task_id, context, generation, action, observation, page,
                                                'Close the current cart promotional overlay')
                if fresh is None:
                    observation = self.store.get_task(task_id)['context']['latest_observation']
                    continue
                closed = True
                observation = self._execute(task_id, context, generation, action, fresh,
                    'Dismiss the verified promotional close icon; do not claim or use an offer', defer_navigation_review=True)
            else:
                if self._pause(task_id, .35):
                    self._check(task_id, generation)
                observation = self._capture(task_id, context['runtime']['serial'], 'refresh_cart_visibility', generation=generation)
        return observation

    def _refresh_cart_observation(self, task_id, context, generation):
        observation = self._capture(task_id, context['runtime']['serial'], 'refresh_cart_facts', generation=generation)
        return self._prepare_cart_observation(task_id, context, generation, observation)

    def _fast_page(self, observation):
        task = self.store.get_task(observation['task_id']) if observation.get('task_id') else None
        context = (task or {}).get('context') or {}
        if self.fused and observation.get('screenshot_path'):
            ocr = self.text_reader.read(observation)
            panel = offer_panel(observation, ocr)
            popup = promotional_popup(observation, ocr, context.get('received_promotion_identities', []))
            if panel and (not popup or popup.get('promotion_claim')):
                return {**panel, **(popup or {}), 'page_type': 'OFFER_PANEL',
                        'landmarks': panel['landmarks'] + (popup or {}).get('landmarks', [])}
            if popup:
                return popup
        if self.fused and observation.get('observation_id') in context.get('recognitions', {}):
            return copy.deepcopy(context['recognitions'][observation['observation_id']])
        local = native_navigation.assess(observation)
        if local and local.get('page_type') == 'HOME' and local.get('search_scope') == 'UNKNOWN':
            profile = self.visual_profiles.recognize(observation)
            if profile and profile.get('page_type') == 'HOME':
                local = {**local, **profile}
        if local is None:
            local = self.visual_profiles.recognize(observation)
        if local is None and context.get('runtime', {}).get('stage') == 'open_candidate':
            side = context['runtime']['side'].lower()
            selected = context.get(side + '_selected_candidate') or {}
            if candidate_target(observation, selected):
                frames = (context.get(side + '_candidate_analysis') or {}).get('observations') or []
                for before in reversed(frames):
                    recorded = context.get('recognitions', {}).get(before.get('observation_id')) or {}
                    if (recorded.get('page_type') == 'SEARCH_RESULTS' and recorded.get('search_scope') == 'GLOBAL'
                            and label(recorded.get('search_query')) == label(context.get(side + '_search_query'))
                            and same_surface(before, observation) and region_unchanged(before, observation,
                                [0, int(observation['height'] * .055), observation['width'], int(observation['height'] * .16)])):
                        local = {**recorded, 'landmarks': [], 'evidence_source': 'current_card_and_verified_list_header'}
                        break
        if local and local.get('page_type') == 'SEARCH_INPUT' and local.get('search_scope') == 'UNKNOWN':
            proof = context.get('native_search_input_proof') or {}
            before = proof.get('observation') or {}
            pending = context.get('pending_action_proof') or {}
            entered_global_home = (pending.get('result_observation_id') == observation.get('observation_id')
                and (pending.get('action') or {}).get('native_intent') == 'OPEN_SEARCH'
                and (pending.get('before') or {}).get('page_type') == 'HOME'
                and (pending.get('before') or {}).get('search_scope') == 'GLOBAL'
                and native_navigation.search_input_controls(observation))
            if entered_global_home:
                local = {**local, 'search_scope': 'GLOBAL', 'evidence_source': 'verified_home_search_transition'}
            elif (context.get('runtime', {}).get('stage') == 'side_start'
                    and proof.get('side') == context.get('runtime', {}).get('side')
                    and self._input_controls_unchanged(before, observation, {}, allow_field_resize=True)):
                local = {**local, 'search_scope': 'GLOBAL', 'evidence_source': 'verified_native_search_controls'}
            else:
                local = None
        if local and local.get('page_type') == 'SEARCH_RESULTS' and local.get('search_scope') == 'UNKNOWN':
            proof = context.get('search_dispatch_proof') or {}
            if (context.get('runtime', {}).get('stage') == 'side_start'
                    and proof.get('side') == context.get('runtime', {}).get('side')
                    and proof.get('source_scope') == 'GLOBAL' and proof.get('source_page_type') == 'SEARCH_INPUT'
                    and proof.get('query') and native_navigation.key(proof['query']) == native_navigation.key(local.get('search_query'))
                    and same_surface(proof.get('observation') or {}, observation)):
                local = {**local, 'search_scope': 'GLOBAL', 'evidence_source': 'verified_global_search_dispatch'}
        if local is not None and local.get('page_type') != 'UNKNOWN':
            return local
        if self.fused and observation.get('screenshot_path'):
            proof = self._matching_detail_proof(context, observation)
            if proof:
                return {**copy.deepcopy(proof['page']), 'evidence_source': 'pc_verified_regions'}
            ocr = self.text_reader.read(observation)
            if ocr:
                if not ocr.get('cache_hit') and observation.get('task_id'):
                    self.store.event(observation['task_id'], 'PC_OCR', role='runtime',
                        message='PC 本地文字与位置识别', duration_ms=ocr.get('duration_ms'),
                        data={'cache_hit': False, 'observation_id': observation.get('observation_id'),
                              'records': len(ocr['records']), 'engine_version': ocr.get('engine_version')})
                cart_page = assess_cart(observation, ocr)
                if cart_page:
                    return cart_page
        proof = context.get('global_search_entry_proof') or {}
        if (context.get('runtime', {}).get('stage') == 'side_start'
                and proof.get('side') == context.get('runtime', {}).get('side')
                and same_surface(proof.get('observation') or {}, observation)):
            local = self.visual_profiles.recognize(observation, allow_input=True)
        return local or context.get('recognitions', {}).get(observation.get('observation_id'))

    @timed('perception', 'recognize')
    def _recognize(self, task_id, generation, observation, goal, previous=None, action=None, text_delivery=None):
        local = self._fast_page(observation)
        if local is None and ((action or {}).get('native_intent') == 'OPEN_SEARCH' or text_delivery) and (previous or {}).get('search_scope') == 'GLOBAL':
            local = self.visual_profiles.recognize(observation, allow_input=True)
        if (local and local.get('page_type') == 'SEARCH_RESULTS' and not local.get('search_query')
                and (self.store.get_task(task_id).get('context', {}).get('runtime') or {}).get('candidate_return_pending')):
            local = None
        if action and ((action.get('native_intent') == 'OPEN_DISCOUNT_PANEL' and not page_matches(local or {}, 'OFFER_PANEL'))
                or (action.get('native_intent') == 'CLOSE_PANEL'
                    and any(item.get('blocking') for item in (previous or {}).get('overlays', []))
                    and (previous or {}).get('evidence_source') != 'android_accessibility')):
            # Some in-app panels are absent from the accessibility tree.
            # Verify this visual overlay instead of trusting the underlying nodes.
            local = None
        native = observation.get('native_state') or {}
        if (local and local.get('page_type') == 'SEARCH_RESULTS' and local.get('search_scope') == 'UNKNOWN'
                and (self.store.get_task(task_id).get('context', {}).get('runtime') or {}).get('stage') == 'side_start'):
            context = self.store.get_task(task_id).get('context') or {}
            proof = context.get('native_search_scope_proof') or {}
            if (proof.get('observer_epoch') == native.get('observerEpoch') and proof.get('window_id') == native.get('windowId')
                    and proof.get('header_signature') == native_navigation.search_header_signature(observation)
                    and proof.get('query') and native_navigation.key(proof['query']) == native_navigation.key(local.get('search_query'))
                    and time.time() * 1000 - proof.get('captured_at_ms', 0) < 120000):
                local['search_scope'] = 'GLOBAL'
                local['search_scope_evidence_ref'] = proof['evidence_ref']
            else:
                # A delivery badge or absence of "shop" does not prove global search.
                local = None
        if local is None and observation.get('native_state') and not observation.get('screenshot_path'):
            self._ensure_visual(task_id, generation, observation)
        observation_id = observation.get("observation_id")
        with self._condition:
            self._check(task_id, generation)
            context = self.store.get_task(task_id).get("context") or {}
            cached = context.get("recognitions", {}).get(observation_id)
            if cached and not text_delivery:
                return copy.deepcopy(cached)
            if cached:
                local = copy.deepcopy(cached)
        if local is None and self.fused:
            result = self._call('navigator', task_id, generation,
                {'subtask': 'observe_only', 'goal': goal, 'facts': {}, 'expected_page': None,
                 'instruction': 'Only observe this frame. Return action.type=none; the business reader owns the next decision.'}, [observation])
            local = result['data']['page']
        data = local if local is not None else self._call("page_recognizer", task_id, generation,
                          {"goal": goal, "subtask": "recognize_action_result" if action else "recognize_current_page",
                           "previous_recognition": previous, "previous_action": action,
                           "expected_effect": (action or {}).get("expected_effect")}, [observation])["data"]
        if (text_delivery and data.get('page_type') == 'SEARCH_INPUT' and data.get('search_scope') == 'GLOBAL'
                and data.get('page_loaded') and data.get('platform') == (previous or {}).get('platform')):
            data = {**data, 'search_text_delivery': text_delivery}
        if local is not None:
            self.store.event(task_id, 'PAGE_STATE_RECOGNIZED', role='runtime', message=data['page_type'],
                             data={'observation_id': observation_id, 'evidence_source': local.get('evidence_source', 'android_accessibility'),
                                   'state_version': local.get('state_version'), 'local_fast_path': True,
                                   'profile_id': local.get('profile_id'), 'profile_path': local.get('profile_path'),
                                   'matched_regions': local.get('matched_regions')})
        if observation_id:
            with self._condition:
                self._check(task_id, generation)
                context = copy.deepcopy(self.store.get_task(task_id).get("context") or {})
                cache = context.setdefault("recognitions", {})
                cache[observation_id] = data
                if (observation.get('native_state') and data.get('page_type') == 'SEARCH_RESULTS'
                        and data.get('search_scope') == 'GLOBAL' and data.get('search_query')
                        and data.get('page_loaded') and not any(item.get('blocking') for item in data.get('overlays', [])) and local is None):
                    context['native_search_scope_proof'] = {
                        'observer_epoch': observation['native_state'].get('observerEpoch'),
                        'window_id': observation['native_state'].get('windowId'),
                        'header_signature': native_navigation.search_header_signature(observation),
                        'query': data['search_query'], 'evidence_ref': observation_id,
                        'captured_at_ms': observation.get('captured_at_ms')}
                while len(cache) > 24:
                    cache.pop(next(iter(cache)))
                self.store.update_task(task_id, {"context": context})
        return data

    @staticmethod
    def _pixels_changed(before, after):
        old_state, new_state = before.get('native_state') or {}, after.get('native_state') or {}
        if old_state.get('observerEpoch') and old_state.get('observerEpoch') == new_state.get('observerEpoch'):
            return old_state.get('signature') != new_state.get('signature')
        try:
            paths = [Path(item["screenshot_path"]) for item in (before, after)]
            return hashlib.sha256(paths[0].read_bytes()).digest() != hashlib.sha256(paths[1].read_bytes()).digest()
        except (KeyError, OSError):
            return None

    @staticmethod
    def _navigation_effect(action, before, after, old_observation, fresh):
        """Only claim effects represented by the recognizer's grounded fields."""
        if not after.get("page_loaded"):
            return None, "The new page is not confirmed loaded"
        kind = action.get("type")
        search_parser = getattr(adb_transport, "parse_native_search_url", None)
        search = search_parser(action.get("url")) if kind == "open_link" and search_parser else None
        if search:
            query = after.get("search_query")
            expected_query = " ".join(search["query"].split()).casefold()
            actual_query = " ".join(str(query or "").split()).casefold()
            if (after.get("platform") == search["platform"] and after.get("page_type") == "SEARCH_RESULTS"
                    and after.get("search_scope") == "GLOBAL" and actual_query == expected_query):
                return True, "The native search results visibly match the exact current query"
            return None, "The native search query and loaded global results are not independently established"
        if kind == "wait":
            return True, "The bounded wait completed and a loaded page was observed"
        if kind == "type_text":
            query = after.get("search_query")
            if query is not None and " ".join(query.split()) == " ".join(str(action.get("text", "")).split()):
                return True, "The current search field contains the exact requested text"
            delivery = after.get('search_text_delivery') or {}
            if (after.get('page_type') == 'SEARCH_INPUT' and after.get('search_scope') == 'GLOBAL'
                    and delivery.get('acknowledged') and delivery.get('observation_id')
                    and delivery['observation_id'] == fresh.get('observation_id')
                    and delivery.get('query') == action.get('text')):
                return True, 'Input component acknowledged text; submit next and verify the resulting search, without requiring full text to fit on screen'
            return None, "The entered search text is not independently visible"
        expected = str(action.get("expected_effect") or "").lower()
        if action.get('native_intent') == 'OPEN_HOME' and page_matches(after, 'HOME'):
            search_labels = {'搜索框', '搜索栏', '全局搜索框', '搜索商品', '搜索宝贝'}
            old_labels = {native_navigation.key(n.get('label')) for n in before.get('landmarks', [])}
            new_labels = {native_navigation.key(n.get('label')) for n in after.get('landmarks', [])}
            if (new_labels - old_labels) & search_labels:
                return True, 'Fresh home-page evidence exposes the global search entry'
        if (action.get('native_intent') == 'CLOSE_AD' and any(item.get('blocking') for item in before.get('overlays', []))
                and not any(item.get('blocking') for item in after.get('overlays', [])) and after.get('page_type') != 'UNKNOWN'):
            return True, 'Fresh evidence confirms that the blocking popup is gone'
        expected_page = {'CLOSE_PANEL': 'PRODUCT_DETAIL', 'OPEN_DISCOUNT_PANEL': 'OFFER_PANEL',
                         'RETURN_RESULTS': 'SEARCH_RESULTS', 'OPEN_SELECTED_CANDIDATE': 'PRODUCT_DETAIL',
                         'OPEN_SEARCH': 'SEARCH_INPUT', 'SUBMIT_SEARCH': 'SEARCH_RESULTS',
                         'OPEN_CART': 'CART'}.get(action.get('native_intent'))
        patterns = [
            ("SEARCH_RESULTS", r"搜索结果|商品结果|search results|product results|results (?:page|list)"),
            ("SEARCH_INPUT", r"搜索框|搜索输入|搜索页|search (?:input|field|box)|键盘|keyboard"),
            ("OFFER_PANEL", r"优惠.{0,12}(?:面板|明细|弹层)|折扣.{0,12}(?:面板|详情)|discount.{0,12}(?:panel|details)|offer panel"),
            ("PRODUCT_DETAIL", r"商品详情|详情页|product detail|item detail"),
            ("CART", r"购物车|shopping cart|cart page"),
            ("HOME", r"首页|home page|homepage"),
        ]
        for page, pattern in patterns:
            if expected_page is None and re.search(pattern, expected):
                expected_page = page
                break
        if kind == "open_link":
            expected_page = expected_page or "PRODUCT_DETAIL"
        if kind == "open_app" and action.get("platform") == after.get("platform") and after.get("page_type") not in {"LAUNCHER", "UNKNOWN"}:
            if expected_page is None or after.get("page_type") == expected_page:
                return True, "The requested native shopping platform is visible"
        if expected_page and page_matches(after, expected_page) and not page_matches(before, expected_page):
            return True, "The expected page transition is visible: " + expected_page
        if kind == "swipe" and before.get("page_type") == after.get("page_type") and Runtime._pixels_changed(old_observation, fresh):
            old = {item.get("label"): item for item in before.get("landmarks", []) if item.get("label")}
            new = {item.get("label"): item for item in after.get("landmarks", []) if item.get("label")}
            dy = (action.get("y2") or 0) - (action.get("y") or 0)
            dx = (action.get("x2") or 0) - (action.get("x") or 0)
            axis, direction = ("y", dy) if abs(dy) >= abs(dx) else ("x", dx)
            for label in old.keys() & new.keys():
                delta = new[label].get(axis, 0) - old[label].get(axis, 0)
                if direction and delta * direction > 0 and abs(delta) >= 12:
                    return True, "A visible landmark moved in the requested swipe direction"
            if old.keys() - new.keys() and new.keys() - old.keys():
                return True, "The same page shows new visible landmarks after the swipe"
        return None, "The expected semantic effect is not established by the new recognition"

    def _fresh_for_action(self, task_id, context, generation, observation, surface):
        age = time.time() * 1000 - observation.get("captured_at_ms", time.time() * 1000)
        if age > max(1000, getattr(self.device, 'max_observation_age_ms', 60000) - 15000):
            observation = self._capture(task_id, context["runtime"]["serial"], surface, generation=generation)
            context["latest_observation"] = observation
        return observation

    def _candidate_results_lost(self, task_id, context, generation):
        """After a restart or resume, check the phone still shows this side's results.

        Only runs when the task was restored (``restart_requires_observation``).
        Returns True when the current frame is another app/launcher or a known
        non-results page, so the workflow first returns to the result list.
        """
        state = context['runtime']
        if not state.pop('restart_requires_observation', False):
            return False
        side = state['side'].lower()
        observation = self._capture(task_id, state['serial'], 'verify_restored_candidate_list', generation=generation)
        context['latest_observation'] = observation
        platform = native_navigation.PLATFORMS.get(observation.get('package'))
        page = self._fast_page(observation) if platform == context.get(side + '_platform') else None
        lost = platform != context.get(side + '_platform') or bool(page and page.get('page_type') != 'SEARCH_RESULTS')
        self._save(task_id, context, generation)
        if lost:
            self.store.event(task_id, 'CANDIDATE_LIST_LOST', role='runtime',
                             message='恢复后手机不在本平台搜索结果页，先返回结果列表再打开所选商品',
                             data={'package': observation.get('package'), 'page_type': (page or {}).get('page_type'),
                                   'observation_id': observation.get('observation_id'), 'phone_action_replayed': False})
        return lost

    def _open_recorded_candidate(self, task_id, context, generation, candidate):
        """Use the saved viewport/region, but bind the tap to current evidence."""
        location = candidate.get('location') or {}
        if not location:
            return None
        side = context['runtime']['side'].lower()
        observation = self._capture(task_id, context['runtime']['serial'], 'locate_recorded_candidate', generation=generation)
        context['latest_observation'] = observation
        hint = self._candidate_location_hint(context, side, candidate)
        index, last = hint['candidate_viewport_index'], hint['last_collected_viewport_index']
        scrolls = min(3, last - index) if index is not None else 0
        expected_package = native_navigation.PLATFORMS.get(observation.get('package'))
        if expected_package != context[side + '_platform']:
            return None
        for attempt in range(scrolls + 1):
            self._check(task_id, generation)
            page = self._fast_page(observation)
            if page and (any(o.get('blocking') for o in page.get('overlays', [])) or page.get('page_type') != 'SEARCH_RESULTS'):
                return None
            query = (page or {}).get('search_query')
            if query and label(query) != label(location.get('search_query')):
                return None
            target = candidate_target(observation, candidate) if page else None
            if target is None and candidate.get('screenshot_path') and observation.get('native_state'):
                self._ensure_visual(task_id, generation, observation)
                page = self._fast_page(observation)
                if (native_navigation.PLATFORMS.get(observation.get('package')) != context[side + '_platform']
                        or not page or page.get('page_type') != 'SEARCH_RESULTS'
                        or any(o.get('blocking') for o in page.get('overlays', []))):
                    return None
                if page.get('search_query') and label(page['search_query']) != label(location.get('search_query')):
                    return None
            action = None
            if target:
                action = {'type': 'tap', 'target_id': target['id'], 'x': target['center'][0], 'y': target['center'][1],
                          'target_text': candidate['title'], 'native_intent': 'OPEN_SELECTED_CANDIDATE',
                          'expected_effect': 'The chosen product detail is loaded'}
            elif (observation.get('screenshot_path')
                  and (location.get('width'), location.get('height')) == (observation['width'], observation['height'])
                  and type(location.get('x')) is int and type(location.get('y')) is int):
                x, y = location['x'], location['y']
                dx, dy = max(32, observation['width'] // 6), max(32, observation['height'] // 12)
                box = (max(0, x - dx), max(0, y - dy), min(observation['width'], x + dx), min(observation['height'], y + dy))
                if region_unchanged(candidate, observation, box):
                    action = {'type': 'tap', 'x': x, 'y': y, 'target_text': candidate['title'],
                              'expected_effect': 'The chosen product detail is loaded'}
            if action:
                self.store.event(task_id, 'CANDIDATE_LOCATION_HIT', role='runtime', message='当前候选与记录的位置/身份相符，直接打开详情',
                                 data={'candidate_id': candidate['id'], 'viewport_index': index,
                                       'observation_id': observation['observation_id'], 'relocation_scrolls': attempt})
                if self.fused:
                    action['native_intent'] = 'OPEN_SELECTED_CANDIDATE'
                fresh = self._execute(task_id, context, generation, action, observation, 'Open the confirmed recorded candidate',
                                      defer_navigation_review=self.fused)
                if self.fused:
                    return fresh  # DETAIL_OFFER_ENTRY verifies the actual listing.
                recognized = self._recognize(task_id, generation, fresh, 'Verify recorded candidate navigation')
                return fresh if recognized.get('page_type') == 'PRODUCT_DETAIL' and recognized.get('page_loaded') else None
            if attempt == scrolls or not page or page.get('page_type') != 'SEARCH_RESULTS':
                break
            observation = self._execute(task_id, context, generation,
                {'type': 'swipe', 'x': observation['width'] // 2, 'x2': observation['width'] // 2,
                 'y': int(observation['height'] * .38), 'y2': int(observation['height'] * .80),
                 'duration_ms': 400, 'target_text': '返回已记录的候选位置',
                 'expected_effect': 'Relocate the chosen card using fresh list evidence'},
                observation, 'Return toward the recorded candidate viewport', defer_candidate_review=True)
        self.store.event(task_id, 'CANDIDATE_LOCATION_MISS', role='runtime', message='位置已变化，转当前画面定位，不重放旧坐标',
                         data={'candidate_id': candidate['id'], 'observation_id': observation['observation_id']})
        return None

    @timed('page', 'wait_loaded')
    def _wait_loaded(self, task_id, context, generation, observation, recognized, goal, previous=None, action=None):
        for attempt in range(2):
            if recognized.get('page_loaded') or recognized.get('page_type') in {'LOGIN', 'VERIFICATION'}:
                break
            self._check(task_id, generation)
            started = self.clock.monotonic()
            self._pause(task_id, .6 * (attempt + 1))
            self._check(task_id, generation)
            self.store.event(task_id, 'PAGE_WAIT', message='加载画面重新观察，仅等待不重放动作',
                             duration_ms=round((self.clock.monotonic() - started) * 1000, 3),
                             data={'attempt': attempt + 1, 'previous_observation_id': observation.get('observation_id')})
            observation = self._capture(task_id, context['runtime']['serial'], 'wait_loaded', generation=generation)
            context['latest_observation'] = observation
            recognized = self._recognize(task_id, generation, observation, goal, previous=previous, action=action)
        return observation, recognized

    @timed('action', 'execute_and_verify', soft_budget_ms=5000)
    def _execute(self, task_id, context, generation, action, observation, goal, action_facts=None, defer_candidate_review=False, defer_cart_review=False, defer_navigation_review=False, _allow_search_refresh=True, _allow_popup_watch=True):
        """Send one guarded phone action and return the fresh observation.

        Phases: mode guards -> pre-send freshness -> send/settle/capture ->
        deferred bookkeeping or verified effect. Each phase may stop early with
        fresh evidence; no phase ever replays a possibly sent action.
        """
        action = copy.deepcopy(action)
        ticket = action.pop('_retry_ticket', None)
        if not ledger_for(self).claim(task_id, ticket):
            ticket = self._reserve_action_attempt(task_id, context, generation, action)
            ledger_for(self).claim(task_id, ticket)
        action['_retry_ticket'] = ticket
        bound_target = self._execution_guards(context, generation, action, observation, defer_candidate_review,
                                              defer_cart_review, defer_navigation_review)
        stop, action, observation, before = self._refresh_before_send(
            task_id, context, generation, action, observation, goal, action_facts,
            defer_candidate_review, defer_cart_review, defer_navigation_review)
        if stop is not None:
            return stop
        proposal = self._proposal(action, observation)
        if bound_target:
            context.pop('pending_cart_target_tap', None)
            self._save(task_id, context, generation)
        self.store.event(task_id, "ACTION_PROPOSED", "page_operator", message=goal,
                         data={"proposal": proposal, "expected_effect": action.get("expected_effect"),
                               "screenshot_url": observation.get("screenshot_url")})
        stop, result, fresh = self._send_and_capture(
            task_id, context, generation, action, observation, goal, action_facts, proposal, before, bound_target,
            defer_candidate_review, defer_navigation_review, _allow_search_refresh, _allow_popup_watch)
        if stop is not None:
            return stop
        if (self.fused and _allow_popup_watch and action.get('type') in {'tap', 'back', 'open_app', 'open_link'}
                and action.get('native_intent') != 'OPEN_DISCOUNT_PANEL'):
            fresh = self._settle_page_popups(task_id, context, generation, fresh)
        context["latest_observation"] = fresh
        if defer_navigation_review:
            return self._defer_navigation_proof(task_id, context, generation, action, action_facts, observation,
                                                fresh, before, proposal, result)
        if defer_cart_review:
            self.store.event(task_id, 'CART_SELECTION_PENDING', role='runtime',
                             message='勾选回执已保存，等待新购物车证据核实',
                             data={'request_id': proposal['request_id'], 'observation_id': fresh.get('observation_id'),
                                   'effect_verified': None, 'next_role': 'page_info' if self.fused else 'product_extractor'})
            return fresh
        if defer_candidate_review:
            self.store.event(task_id, 'CANDIDATE_FRAME_PENDING', role='runtime',
                             message='翻屏已发送，新图交商品提取核实，不宣称滚动成功',
                             data={'request_id': proposal['request_id'], 'observation_id': fresh.get('observation_id'),
                                   'effect_verified': None, 'next_role': 'product_extractor'})
            return fresh
        return self._verify_action_effect(task_id, context, generation, action, observation, fresh, goal,
                                          before, proposal, result)

    def _execution_guards(self, context, generation, action, observation, defer_candidate_review, defer_cart_review,
                          defer_navigation_review):
        """Reject unsupported deferred modes; return whether a bound cart checkbox is targeted."""
        if action.get("type") == "none":
            raise RuntimeError("No phone action was proposed")
        if defer_candidate_review and (action.get('type') != 'swipe' or context['runtime'].get('stage') not in {'collect_candidates', 'open_candidate'}):
            raise RuntimeError('Deferred candidate review is limited to candidate list swipes')
        binding = context.get('pending_cart_target_tap') or {}
        bound_target = (self.fused and action.get('native_intent') == 'SELECT_CART_TARGET'
                        and context['runtime'].get('cart_step') == 'select'
                        and binding.get('observation_id') == observation.get('observation_id')
                        and binding.get('generation') == generation and binding.get('side') == context['runtime'].get('side')
                        and (binding.get('x'), binding.get('y')) == (action.get('x'), action.get('y')))
        if defer_cart_review and (action.get('type') != 'tap' or context['runtime'].get('stage') != 'cart'
                                  or not (action.get('native_intent') == 'CLEAR_CART_SELECTION' or bound_target)):
            raise RuntimeError('Deferred cart review is limited to the guarded select-all reset control or a bound target checkbox')
        if defer_navigation_review and (not self.fused or action.get('type') not in {'tap', 'back', 'swipe', 'open_app', 'open_link', 'type_text'}):
            raise RuntimeError('Deferred navigation requires the PC fused workflow and a guarded device action')
        return bound_target

    def _refresh_before_send(self, task_id, context, generation, action, observation, goal, action_facts,
                             defer_candidate_review, defer_cart_review, defer_navigation_review):
        """Make sure the action is grounded in non-expired evidence.

        Returns ``(stop, action, observation, before)``. ``stop`` is an
        observation to return immediately (nothing was sent) or ``None``.
        """
        if defer_navigation_review and time.time() * 1000 - observation.get('captured_at_ms', 0) > 55000:
            return self._capture(task_id, context['runtime']['serial'], 'refresh_fused_action', generation=generation), action, observation, None
        if defer_cart_review and time.time() * 1000 - observation.get('captured_at_ms', 0) > getattr(self.device, 'max_observation_age_ms', 60000) - 5000:
            # A refreshed image must go back through the local control check.
            # Never turn a deferred reset into a newly model-proposed action.
            fresh = self._capture(task_id, context['runtime']['serial'], 'refresh_cart_reset_control', generation=generation)
            context['latest_observation'] = fresh
            self.store.event(task_id, 'STALE_ACTION_REJECTED', role='runtime',
                             message='勾选控件证据已过期，刷新后重新核实，未发送旧动作',
                             data={'sent': False, 'effect_verified': None})
            return fresh, action, observation, None
        before = ((self._fast_page(observation) or {'page_type': 'UNKNOWN', 'platform': 'UNKNOWN'}) if defer_navigation_review else
                  {'page_type': 'UNKNOWN', 'platform': 'UNKNOWN'} if action.get('type') == 'open_app' or defer_candidate_review or defer_cart_review
                  else self._recognize(task_id, generation, observation, goal))
        returning_to_candidates = (context['runtime'].get('candidate_return_pending')
                                   and (action_facts or {}).get('navigation_intent') == 'RETURN_RESULTS'
                                   and action.get('type') == 'back')
        if (context['runtime'].get('stage') == 'open_candidate' and page_matches(before, 'PRODUCT_DETAIL')
                and not returning_to_candidates):
            self.store.event(task_id, 'NAVIGATION_STOP', role='page_operator', message='已到商品详情，停止后续导航')
            return observation, action, observation, before
        limit = getattr(self.device, 'max_observation_age_ms', 60000)
        if observation.get('native_state') and time.time() * 1000 - observation.get('captured_at_ms', 0) > limit - 5000:
            old_observation = observation
            observation = self._capture(task_id, context['runtime']['serial'], 'refresh_native_action_state', generation=generation)
            context['latest_observation'] = observation
            new_state = observation.get('native_state') or {}
            if not same_surface(old_observation, observation):
                self.store.event(task_id, 'STALE_ACTION_REJECTED', role='runtime', message='页面已变化，保留新证据并在下一步重新决策',
                                 data={'sent': False, 'effect_verified': None, 'local_fast_path': True})
                return observation, action, observation, before
            if action.get('type') in {'tap', 'type_text'} and hasattr(self.device, '_target'):
                expected = self.device._target(action['type'], action, old_observation)
                target = resolve_target(expected, observation)
                if target:
                    action = {**action, 'target_id': target['id'], 'x': target['center'][0], 'y': target['center'][1]}
                else:
                    self._ensure_visual(task_id, generation, observation)
                    return observation, action, observation, before
            self.store.event(task_id, 'NATIVE_ACTION_REBOUND', role='runtime',
                             message='目标区域已重新核实，忽略无关区域变化，未调用模型重算坐标',
                             data={'state_version': new_state.get('stateVersion'), 'local_fast_path': True})
        if time.time() * 1000 - observation.get('captured_at_ms', 0) > limit - 5000:
            previous_id = observation.get('observation_id')
            observation = self._capture(task_id, context['runtime']['serial'], 'refresh_expired_proposal', generation=generation)
            context['latest_observation'] = observation
            if defer_candidate_review:
                # Recompute a bounded list scroll from the new physical image.
                # No target coordinates survive the old observation.
                action = {**action, 'x': observation['width'] // 2, 'x2': observation['width'] // 2,
                          'y': int(observation['height'] * .80), 'y2': int(observation['height'] * .38)}
            elif action.get('type') not in {'open_app', 'open_link', 'wait'}:
                # Coordinates and editor focus cannot be carried to another image.
                # Ask the operator to ground the same local goal in this new image.
                revised = self._call('page_operator', task_id, generation,
                    {'subtask': 'refresh_expired_proposal', 'goal': goal,
                     'previous_proposal': action, 'previous_page_for_reference_only': before,
                     'facts': {'demand': context.get('demand'),
                               'search_query': context.get(context['runtime'].get('side', 'SOURCE').lower() + '_search_query'),
                               **copy.deepcopy(action_facts or {})},
                     'instruction': 'Read the new image. Re-ground one safe action for this goal; never reuse old coordinates or assume input focus.',
                     'forbidden': ['select_sku', 'add_to_cart', 'checkout', 'pay', 'coupon', 'membership', 'trade_in']},
                    [observation])['data']
                if revised.get('goal_reached'):
                    return observation, action, observation, before
                if revised.get('requires_user') or revised.get('action', {}).get('type') in {None, 'none'}:
                    self._human(task_id, context, generation, 'platform_verification', '新画面尚无法确定动作',
                                revised.get('user_instruction') or '已保留进度，没有发送旧图动作。', context['runtime']['stage'])
                action = revised['action']
            self.store.event(task_id, 'PROPOSAL_REFRESHED', role='page_operator', message='模型等待后刷新动作证据',
                             data={'previous_observation_id': previous_id, 'observation_id': observation.get('observation_id'),
                                   'coordinates_reproposed': action.get('type') not in {'open_app', 'open_link', 'wait'}})
        return None, action, observation, before

    @staticmethod
    def _proposal(action, observation):
        proposal = {key: value for key, value in action.items() if value is not None and not key.startswith('_')}
        proposal["action"] = proposal.pop("type")
        if proposal["action"] == "swipe":
            proposal["x1"], proposal["y1"] = proposal.pop("x", None), proposal.pop("y", None)
        proposal["request_id"] = uuid.uuid4().hex
        proposal["observation_id"] = observation.get("observation_id")
        return proposal

    def _reserve_action_attempt(self, task_id, context, generation, action):
        self._check(task_id, generation)
        try:
            ticket = ledger_for(self).reserve(task_id, action_scope(context, action))
        except RetryLimit as error:
            self.store.event(task_id, 'RETRY_LIMIT_REACHED', role='runtime', message=str(error),
                             data={'limit': ATTEMPT_LIMIT, 'scope': action_scope(context, action)})
            self._human(task_id, context, generation, 'platform_verification', '本步骤已达到 2 次重试上限',
                        str(error), context['runtime']['stage'])
        self.store.event(task_id, 'ATTEMPT_RESERVED', role='runtime', message='本步骤第 %s / 3 次尝试' % ticket['attempt'],
                         data={'scope': action_scope(context, action), 'attempt': ticket['attempt'], 'limit': ATTEMPT_LIMIT})
        return ticket

    def _send_and_capture(self, task_id, context, generation, action, observation, goal, action_facts, proposal, before,
                          bound_target, defer_candidate_review, defer_navigation_review, allow_search_refresh,
                          allow_popup_watch):
        """Send once under the device lock, wait for the UI to settle, capture.

        Returns ``(stop, result, fresh)``; ``stop`` short-circuits ``_execute``.
        """
        with self._device_lock:
            with self._condition:
                self._check(task_id, generation)
            result = self.device.execute(task_id, context["runtime"]["serial"], proposal, observation, owner="AGENT")
            if result.get("sent"):
                context['runtime']['sent_action_sequence'] = context['runtime'].get('sent_action_sequence', 0) + 1
                if bound_target:
                    context['cart_target_tap_receipt'] = {'observation_id': observation.get('observation_id'),
                                                         'request_id': proposal['request_id'], 'sent': True}
                if action.get('type') == 'open_link' and action_facts and action.get('url') == action_facts.get('native_search_url'):
                    side = context['runtime'].get('side', 'SOURCE').lower()
                    context[side + '_native_search_dispatched'] = action['url']
                self.store.event(task_id, "ACTION_SENT", "page_operator", message=proposal["action"], data={**result, "request_id": proposal["request_id"]},
                                 duration_ms=result.get("adb_ms"), status=result.get("status"))
            self.store.event(task_id, "ACTION_RESULT", "page_operator", message="Transport result; effect requires fresh evidence",
                             data={**result, "request_id": proposal["request_id"], "effect_verified": False},
                             duration_ms=result.get("duration_ms"), status=result.get("status"))
            self._check(task_id, generation)
            # Even uncertain delivery may have clicked. All evidence paths,
            # including the error path, wait before taking a new observation.
            if result.get('sent') and action.get('type') == 'tap':
                started_wait = self.clock.monotonic()
                if self._pause(task_id, 1.0):
                    self._check(task_id, generation)
                self.store.event(task_id, 'POST_CLICK_WAIT', role='runtime', message='点击后固定等待1秒再取证',
                                 duration_ms=(self.clock.monotonic() - started_wait) * 1000,
                                 data={'request_id': proposal['request_id'], 'post_click_wait_ms': 1000})
            if not result.get("ok"):
                stop = self._handle_unconfirmed_action(task_id, context, generation, action, observation, goal,
                                                       action_facts, proposal, before, result, defer_navigation_review,
                                                       allow_search_refresh, allow_popup_watch)
                if stop is not None:
                    return stop, result, None
            fresh = None
            try:
                # Android acknowledges input before its transition animation
                # finishes. Avoid sending a half-transition frame to a model.
                opened = context['runtime'].setdefault('opened_platforms', [])
                first_open = action.get('type') == 'open_app' and action.get('platform') not in opened
                if first_open or action.get('type') in {'back', 'open_app', 'open_link', 'swipe', 'type_text'}:
                    pause_seconds = (.25 if action.get('type') == 'type_text'
                                     and action.get('native_intent') == 'TYPE_SEARCH'
                                     and (observation.get('native_state') or {}).get('protocol') == 1 else 1.0)
                    wait_started = self.clock.monotonic()
                    if self._pause(task_id, pause_seconds):
                        self._check(task_id, generation)
                    if first_open:
                        opened.append(action.get('platform'))
                        self.store.event(task_id, 'APP_OPEN_WAIT', role='runtime', message='进入平台后固定等待1秒再取证',
                                         duration_ms=(self.clock.monotonic() - wait_started) * 1000,
                                         data={'platform': action.get('platform'), 'required_wait_ms': 1000})
                fresh = self._capture(task_id, context["runtime"]["serial"], goal, generation=generation)
            except _Interrupted:
                raise
            except Exception as exc:
                self._recover_action(task_id, context, generation, proposal, str(exc))
        return None, result, fresh

    def _handle_unconfirmed_action(self, task_id, context, generation, action, observation, goal, action_facts, proposal,
                                   before, result, defer_navigation_review, allow_search_refresh, allow_popup_watch):
        """Transport did not confirm the action: retry only provably unsent input, else stop for a human."""
        if (allow_search_refresh and defer_navigation_review and not result.get('sent')
                and result.get('error') == 'foreground_changed' and action.get('type') == 'type_text'
                and action.get('native_intent') == 'TYPE_SEARCH'
                and before.get('page_type') == 'SEARCH_INPUT' and before.get('search_scope') == 'GLOBAL'):
            fresh = self._capture(task_id, context['runtime']['serial'], 'refresh_unsent_search_input', generation=generation)
            context['latest_observation'] = fresh
            if self._input_controls_unchanged(observation, fresh, before):
                self._record_page(task_id, context, generation, fresh, {**before,
                    'evidence_source': 'refreshed_search_controls'})
                self.store.event(task_id, 'SEARCH_INPUT_RECOVERED', role='runtime',
                                 message='输入未发送，当前搜索页与关键控件已重新核实，继续一次输入',
                                 data={'request_id': proposal['request_id'], 'sent': False, 'local_fast_path': True,
                                       'error': result.get('error'), 'effect_verified': None})
                return self._execute(task_id, context, generation, action, fresh, goal,
                                     action_facts=action_facts, defer_navigation_review=True,
                                     _allow_search_refresh=False, _allow_popup_watch=allow_popup_watch)
        if (not result.get('sent') and observation.get('native_state') and result.get('error') in
                {'page_state_changed', 'target_changed', 'target_bounds_mismatch', 'target_obscured', 'target_not_ready', 'observer_disconnected', 'native_target_not_found', 'visual_target_changed'}):
            fresh = self._capture(task_id, context['runtime']['serial'], 'refresh_rejected_native_action', generation=generation)
            context['latest_observation'] = fresh
            self.store.event(task_id, 'STALE_ACTION_REJECTED', role='runtime', message='执行前拦截旧动作，按新状态继续规划',
                             data={'sent': False, 'effect_verified': None, 'error': result.get('error')})
            return fresh
        try:
            context["latest_observation"] = self._capture(task_id, context["runtime"]["serial"],
                                                           "after_unconfirmed_action", generation=generation)
        except RuntimeError as exc:
            context["last_observation_error"] = str(exc)
        if result.get("error") == "requires_manual_input" and action.get("type") == "type_text":
            title = "请手动输入搜索词"
            instructions = "中文输入组件暂不可用。请在手机当前搜索框输入“%s”并提交搜索，完成后点击继续。" % action.get("text", "")
        elif result.get('error') == 'input_point_obscured':
            title = '系统悬浮按钮遮挡了当前入口'
            instructions = '本次点击未发送。请将蓝色无障碍悬浮按钮移到空白处后继续，运行器将重新定位当前入口。'
        else:
            title = "手机动作未被证实" if result.get("sent") else "手机动作未发送"
            instructions = ("动作可能已发送，运行器不会重放。" if result.get("sent") else "本次校验拦截了动作，未发送手机输入。")
            instructions += "请检查当前页面并确认后继续。%s" % result.get("detail", result.get("error", ""))
        self._human(task_id, context, generation, "platform_verification", title, instructions,
                    context["runtime"]["stage"])

    def _defer_navigation_proof(self, task_id, context, generation, action, action_facts, observation, fresh, before,
                                proposal, result):
        """Fused fast path: store receipts/proofs; the next stage verifies the effect."""
        context['pending_action_proof'] = {'action': action, 'before': before, 'observation': observation,
                                          'result_observation_id': fresh.get('observation_id'),
                                          'request_id': proposal['request_id'], 'sent': bool(result.get('sent'))}
        if (action.get('native_intent') == 'OPEN_SEARCH' and before.get('page_type') == 'HOME'
                and before.get('search_scope') == 'GLOBAL' and not any(o.get('blocking') for o in before.get('overlays', []))
                and all(observation.get(k) == fresh.get(k) for k in ('serial', 'package', 'width', 'height'))
                and fresh.get('input_allowed') is not False):
            # Opening search normally changes Activity/window. The fresh
            # input profile validates both controls in that new window.
            editor = self.visual_profiles.recognize(fresh, allow_input=True)
            if editor is None and native_navigation.search_input_controls(fresh):
                editor = {**native_navigation.assess(fresh), 'search_scope': 'GLOBAL',
                          'evidence_source': 'verified_native_home_search_transition'}
            if editor and editor.get('page_type') == 'SEARCH_INPUT':
                self._record_page(task_id, context, generation, fresh, editor)
        if (action.get('type') == 'type_text' and before.get('page_type') == 'SEARCH_INPUT'
                and before.get('search_scope') == 'GLOBAL' and same_surface(observation, fresh)
                and result.get('system_accepted')):
            context['pending_text_delivery'] = {'observation_id': fresh.get('observation_id'), 'query': action['text'],
                                               'acknowledged': True}
            if self._input_controls_unchanged(observation, fresh, before, allow_field_resize=True):
                current_input = native_navigation.assess(fresh) or {}
                self._record_page(task_id, context, generation, fresh, {**before,
                    'search_query': current_input.get('search_query', before.get('search_query')),
                    'search_text_delivery': context['pending_text_delivery'], 'evidence_source': 'input_ack_and_current_controls'})
        native_search = action.get('type') == 'open_link' and action_facts and action.get('url') == action_facts.get('native_search_url')
        if action.get('native_intent') == 'SUBMIT_SEARCH' or native_search:
            context['search_dispatch_proof'] = {'side': context['runtime']['side'],
                'query': (action_facts or {}).get('search_query'), 'request_id': proposal['request_id'],
                'source_scope': before.get('search_scope'), 'source_page_type': before.get('page_type'),
                'observation': {k: fresh[k] for k in ('package', 'serial', 'width', 'height', 'foreground', 'native_state') if k in fresh}}
        self._save(task_id, context, generation)
        pending = bool(context.get('pending_action_proof'))
        self.store.event(task_id, 'NAVIGATION_EVIDENCE_PENDING' if pending else 'NAVIGATION_LOCAL_VERIFIED', role='navigator',
                         message='新图等待下一阶段核实' if pending else '当前关键控件与输入回执已核实页面变化',
                         data={'request_id': proposal['request_id'], 'observation_id': fresh.get('observation_id'), 'effect_verified': None if pending else True})
        return fresh

    def _verify_action_effect(self, task_id, context, generation, action, observation, fresh, goal, before, proposal, result):
        """Recognize the new page and decide whether the action achieved its effect."""
        after = None
        try:
            delivery = None
            if (action.get('type') == 'type_text' and result.get('ok') and result.get('sent')
                    and result.get('system_accepted') and before.get('page_type') == 'SEARCH_INPUT'
                    and before.get('search_scope') == 'GLOBAL' and same_surface(observation, fresh)):
                delivery = {'acknowledged': True, 'query': action['text'], 'observation_id': fresh.get('observation_id'),
                            'input_method': result.get('input_method'), 'request_id': proposal['request_id'],
                            'verification': 'input_acknowledged_full_text_visibility_not_required'}
            after = self._recognize(task_id, generation, fresh, goal, previous=before, action=action, text_delivery=delivery)
            fresh, after = self._wait_loaded(task_id, context, generation, fresh, after, goal, previous=before, action=action)
        except _Interrupted:
            raise
        except Exception as exc:
            self._recover_action(task_id, context, generation, proposal, str(exc))
        supported, actual_effect = self._navigation_effect(action, before, after, observation, fresh)
        context['latest_observation'] = fresh
        if supported is True:
            ledger_for(self).confirm(task_id, action.get('_retry_ticket'))
            self._remember_verified_action(task_id, context, generation, action, observation, fresh, before, after)
        self.store.event(task_id, "ACTION_RESULT", "page_recognizer", message=actual_effect,
                         data={"request_id": proposal["request_id"], "sent": bool(result.get("sent")),
                               "system_accepted": bool(result.get("system_accepted")), "effect_verified": supported,
                               "actual_effect": after, "screenshot_url": fresh.get("screenshot_url")},
                         status="VERIFIED" if supported is True else "PARTIAL")
        if supported is not True:
            return self._handle_unverified_effect(task_id, context, generation, action, observation, fresh,
                                                  before, after, proposal)
        context['runtime']['navigation_recoveries'] = 0
        context.pop('navigation_feedback', None)
        return fresh

    def _remember_verified_action(self, task_id, context, generation, action, observation, fresh, before, after):
        if (action.get('native_intent') == 'OPEN_SEARCH' and before.get('search_scope') == 'GLOBAL'
                and after.get('page_type') == 'SEARCH_INPUT' and after.get('search_scope') == 'GLOBAL'):
            context['global_search_entry_proof'] = {'side': context['runtime'].get('side'),
                'observation': {k: fresh[k] for k in ('package', 'serial', 'width', 'height', 'foreground', 'native_state') if k in fresh},
                'evidence_ref': fresh.get('observation_id')}
            self._save(task_id, context, generation)
        profiles = self.visual_profiles.learn_search_open(action, observation, fresh, before, after)
        if profiles:
            self.store.event(task_id, 'PC_CONTROL_PROFILE_SAVED', role='runtime',
                             message='搜索固定位置和关键控件区域已保存，后续任务直接复用', data={'profile_ids': profiles})
        anchor = remember_visual_action(context, action, observation)
        if anchor:
            self.store.event(task_id, 'VISUAL_TARGET_RECORDED', role='runtime',
                             message='常规动作已验证，记录图标位置供局部区域复用',
                             data={'intent': anchor['intent'], 'x': anchor['x'], 'y': anchor['y'], 'bounds': anchor['bounds']})

    def _handle_unverified_effect(self, task_id, context, generation, action, observation, fresh, before, after, proposal):
        """Keep fresh evidence, allow bounded replanning, otherwise hand off. Never replay."""
        # A list relocation need not prove the final chosen product is
        # open. Preserve fresh list facts without claiming the movement
        # succeeded, then let the bounded navigator locate the card.
        return_to_top = (action.get('type') == 'tap' and re.search(
            r'返回顶部|回到顶部|back to top|scroll to top', str(action.get('target_text') or ''), re.I))
        if (context['runtime'].get('stage') == 'open_candidate'
                and before.get('page_type') == after.get('page_type') == 'SEARCH_RESULTS'
                and before.get('platform') == after.get('platform')
                and after.get('page_loaded') and self._pixels_changed(observation, fresh) is True
                and (action.get('type') == 'swipe' or return_to_top)):
            context['navigation_feedback'] = {'previous_action': action, 'actual_page': after,
                'observation_id': fresh.get('observation_id'), 'effect_verified': None,
                'instruction': 'Use this fresh loaded results page to locate the chosen card. The previous relocation effect is unconfirmed; do not replay it or reuse old coordinates.'}
            self._save(task_id, context, generation)
            self.store.event(task_id, 'CANDIDATE_LOCATION_PENDING', role='page_recognizer',
                             message='列表新图已保存，定位目标留待下一步核实，不宣称移动已成功',
                             data={'request_id': proposal['request_id'], 'observation_id': fresh.get('observation_id'),
                                   'effect_verified': None, 'phone_action_replayed': False})
            return fresh
        if (context['runtime'].get('stage') == 'cart' and before.get('page_type') == 'CART'
                and after.get('page_type') == 'CART' and after.get('page_loaded')):
            # A same-page checkbox/quantity change is not a navigation
            # transition. The cart extractor must verify the actual state.
            self.store.event(task_id, 'CART_STATE_PENDING', role='page_recognizer',
                             message='购物车控件效果留待新图提取核实',
                             data={'request_id': proposal['request_id'], 'observation_id': fresh.get('observation_id'),
                                   'effect_verified': None})
            return fresh
        context['navigation_feedback'] = {'previous_action': action, 'actual_page': after,
            'observation_id': fresh.get('observation_id'), 'effect_verified': None,
            'instruction': 'The last target did not establish the goal. Use the fresh image to choose a different safe target; do not repeat the previous coordinates. A product title may be clickable when its image was not.'}
        recoveries = context['runtime'].get('navigation_recoveries', 0)
        native_navigation_allowed = (observation.get('native_state') and action.get('native_intent') in
                                     {'OPEN_SEARCH', 'TYPE_SEARCH', 'SUBMIT_SEARCH', 'OPEN_SELECTED_CANDIDATE',
                                      'OPEN_DISCOUNT_PANEL', 'CLOSE_PANEL', 'CLOSE_AD', 'OPEN_CART', 'RETURN_RESULTS'})
        if (((context.get('interaction_policy') or {}).get('autonomous_navigation') or native_navigation_allowed)
                and after.get('page_loaded') and after.get('page_type') not in {'LOGIN', 'VERIFICATION'}
                and action.get('type') in {'tap', 'swipe', 'back', 'open_app'} and recoveries < 2):
            context['runtime']['navigation_recoveries'] = recoveries + 1
            self._save(task_id, context, generation)
            self.store.event(task_id, 'NAVIGATION_REPLAN', role='page_operator',
                             message='当前页面已重新识别，按新证据规划不同目标',
                             data={'request_id': proposal['request_id'], 'attempt': recoveries + 1,
                                   'observation_id': fresh.get('observation_id'), 'action_replayed': False})
            return fresh
        self._human(task_id, context, generation, "platform_verification", "请确认刚才的页面变化",
                    "已重新截图，但页面事实不能确认预期效果。请检查页面；不会重复发送刚才的动作。确认后继续。",
                    context["runtime"]["stage"])
        context['runtime']['navigation_recoveries'] = 0
        context.pop('navigation_feedback', None)
        return fresh

    def _remember_cart_checkbox(self, task_id, context, generation, observation, page, cart):
        if not self.fused:
            return
        side = context['runtime']['side'].lower()
        key = side + '_cart_checkbox_anchor'
        context.pop(key, None)
        anchor = remember_checkbox(observation, page, cart, context.get(side + '_platform'))
        if anchor and type(cart.get('quantity')) is int and cart['quantity'] == self._expected_cart_quantity(task_id):
            anchor.update(side=context['runtime']['side'], generation=generation, quantity=cart['quantity'],
                          candidate_id=(context.get(side + '_selected_candidate') or {}).get('id'))
            context[key] = anchor
            self.store.event(task_id, 'CART_TARGET_POSITION_SAVED', role='runtime',
                             message='记录明确的目标行勾选框与商品局部区域，不使用商品图片坐标',
                             data={'observation_id': observation.get('observation_id'), 'x': anchor['x'], 'y': anchor['y'],
                                   'regions': anchor['regions'], 'side': anchor['side']})
        self._save(task_id, context, generation)

    def _select_recorded_cart_target(self, task_id, context, generation, cart):
        if not self.fused or context['runtime'].get('cart_step') != 'select':
            return None
        side = context['runtime']['side'].lower()
        anchor = context.pop(side + '_cart_checkbox_anchor', None)
        if anchor is None:
            return None
        # Consume before input. Pause, uncertain delivery and resume cannot
        # toggle the same saved checkbox a second time.
        self._save(task_id, context, generation)
        if (anchor['side'] != context['runtime']['side'] or anchor['generation'] != generation
                or anchor['candidate_id'] != (context.get(side + '_selected_candidate') or {}).get('id')
                or anchor['quantity'] != self._expected_cart_quantity(task_id) or anchor['identity'] != cart_identity(cart)
                or not cart.get('target_found') or type(cart.get('quantity')) is not int or cart['quantity'] != anchor['quantity']
                or type(cart.get('selected_count')) is not int or cart['selected_count'] != 0
                or type(cart.get('total_minor')) is not int or cart['total_minor'] != 0):
            self.store.event(task_id, 'CART_TARGET_POSITION_MISS', role='runtime',
                             message='目标行或本次勾选范围已变化，交导航重新定位', data={'reason': 'selection_scope_changed'})
            return None
        fresh = self._capture(task_id, context['runtime']['serial'], 'verify_recorded_cart_checkbox', generation=generation)
        fresh = self._prepare_cart_observation(task_id, context, generation, fresh)
        context['latest_observation'] = fresh
        match_started = time.monotonic()
        matched = matches_checkbox(anchor, fresh)
        match_ms = round((time.monotonic() - match_started) * 1000, 3)
        if not matched:
            self.store.event(task_id, 'CART_TARGET_POSITION_MISS', role='runtime',
                             message='勾选框或商品局部区域已变化，使用新图重新定位', data={'reason': 'local_regions_changed',
                             'observation_id': fresh.get('observation_id'), 'local_match_ms': match_ms}, duration_ms=match_ms)
            return fresh, False
        self.store.event(task_id, 'CART_TARGET_POSITION_HIT', role='runtime',
                         message='新图确认目标行与勾选框未变，直接勾选并等待新证据',
                         data={'source_observation_id': anchor['observation'].get('observation_id'),
                               'observation_id': fresh.get('observation_id'), 'x': anchor['x'], 'y': anchor['y'],
                               'regions': anchor['regions'], 'navigation_model_skipped': True,
                               'local_match_ms': match_ms, 'match_method': 'local_neutral_shade_and_geometry'}, duration_ms=match_ms)
        context['pending_cart_target_tap'] = {'observation_id': fresh.get('observation_id'), 'generation': generation,
                                             'side': context['runtime']['side'], 'x': anchor['x'], 'y': anchor['y']}
        context.pop('cart_target_tap_receipt', None)
        self._save(task_id, context, generation)
        result = self._execute(task_id, context, generation,
            {'type': 'tap', 'native_intent': 'SELECT_CART_TARGET', 'x': anchor['x'], 'y': anchor['y'],
             'target_text': '目标商品行勾选框（仅勾选本次目标）',
             'expected_effect': 'Only the target row becomes selected; re-read cart facts and independently review total'},
            fresh, 'Select the locally verified target cart checkbox', defer_cart_review=True)
        context.pop('pending_cart_target_tap', None)
        receipt = context.pop('cart_target_tap_receipt', None) or {}
        self._save(task_id, context, generation)
        return result, bool(receipt.get('sent') and receipt.get('observation_id') == fresh.get('observation_id'))

    def _clear_cart_selection(self, task_id, context, generation, observation, cart):
        """Reset a current select-all control in at most two verified toggles."""
        if not observation or not observation.get('screenshot_path'):
            return None
        side = context['runtime']['side'].lower()
        platform = context.get(side + '_platform')
        page = (self.store.get_task(task_id).get('context') or {}).get('recognitions', {}).get(observation.get('observation_id')) or {}
        if page.get('page_type') != 'CART' or page.get('platform') != platform:
            return None
        controls = [n for n in page.get('landmarks', [])
                    if re.fullmatch(r'(?:底部)?全选(?:框|勾选框|复选框)?(?:[（(].*[）)])?', n.get('label', ''))
                    and type(n.get('x')) is int and type(n.get('y')) is int
                    and 0 <= n['x'] < observation['width'] * .25
                    and observation['height'] * .8 < n['y'] < observation['height']]
        if len(controls) != 1:
            return None
        point = controls[0]
        x, y = point['x'], point['y']
        reference = observation
        for attempt in range(2):
            fresh = self._capture(task_id, context['runtime']['serial'], 'verify_cart_reset_control', generation=generation)
            if fresh.get('native_state') and not fresh.get('screenshot_path'):
                self._ensure_visual(task_id, generation, fresh)
            box = [max(0, x - 32), max(0, y - 32), min(reference['width'], x + 33), min(reference['height'], y + 33)]
            if not same_surface(reference, fresh) or not region_unchanged(reference, fresh, box):
                self.store.event(task_id, 'CART_RESET_CONTROL_CHANGED', role='runtime',
                                 message='全选控件区域已变化，停止复用位置并保留新画面', data={'attempt': attempt + 1})
                return None if attempt == 0 else self._cart_reset_handoff(task_id, context, generation)
            self.store.event(task_id, 'CART_RESET_CONTROL_HIT', role='runtime',
                             message='当前全选控件区域相符，执行一次切换并核实实际勾选',
                             data={'attempt': attempt + 1, 'x': x, 'y': y, 'bounds': box})
            reference = self._execute(task_id, context, generation,
                {'type': 'tap', 'native_intent': 'CLEAR_CART_SELECTION', 'x': x, 'y': y,
                 'target_text': '购物车底部全选勾选框（清空勾选准备）',
                 'expected_effect': 'Cart selection changes; verify zero selected rows from the new image'},
                fresh, 'Reset cart selection using the current select-all checkbox; no checkout', defer_cart_review=True)
            reference, _, observed = self._extract_cart(task_id, context, generation, reference, 'verify_zero_selected_rows')
            context['latest_observation'] = reference
            self._save(task_id, context, generation)
            if observed.get('selected_count') == 0 and observed.get('total_minor') == 0:
                self.store.event(task_id, 'CART_SELECTION_CLEARED', role='runtime',
                                 message='新购物车证据确认零勾选且合计为零',
                                 data={'attempts': attempt + 1, 'observation_id': reference.get('observation_id')})
                return reference, observed
            if type(observed.get('selected_count')) is not int or observed['selected_count'] <= 0:
                return self._cart_reset_handoff(task_id, context, generation)
        return self._cart_reset_handoff(task_id, context, generation)

    def _cart_reset_handoff(self, task_id, context, generation):
        self._human(task_id, context, generation, 'platform_verification', '购物车勾选仍需确认',
                    '已在最多两次控件操作后重新读取，仍未证实零勾选。可能还有其他分组或不可见商品。请手动取消剩余勾选并继续；不会继续翻页搜索或把当前混合合计作为目标报价。', 'cart')

    def _recover_action(self, task_id, context, generation, proposal, reason):
        self._check(task_id, generation)
        context["last_unverified_action"] = {"request_id": proposal["request_id"], "reason": reason,
                                               "effect_verified": None, "at": _now()}
        self.store.event(task_id, "ACTION_RESULT", "page_recognizer", message="Post-action evidence unavailable",
                         data=context["last_unverified_action"], status="PARTIAL")
        self._human(task_id, context, generation, "platform_verification", "动作后证据暂不可用",
                    "动作已获系统接受，但新截图或页面识别未完成；请检查当前手机后继续，运行器不会重放该动作。%s" % reason,
                    context["runtime"]["stage"])


    def _run(self, task_id, generation):
        while True:
            with self._condition:
                self._check(task_id, generation)
                task = self.store.get_task(task_id)
                context = copy.deepcopy(task.get("context") or {})
                state = context.setdefault("runtime", {"stage": "demand", "side": "SOURCE"})
                stage = state.get("stage", "demand")
            if stage == "demand":
                with span(self.store, task_id, 'workflow', stage):
                    self._demand(task_id, context, generation)
                continue
            if stage == 'finish_platform':
                self._finish_platform(task_id, context, generation)
                return
            serial = self._serial()
            if state.get("serial") and state["serial"] != serial:
                raise RuntimeError("The task's USB device changed; historical phone evidence cannot be substituted")
            state["serial"] = serial
            with self._condition:
                self._check(task_id, generation)
                self._owner("AGENT", task_id, serial)
            handlers = {'side_start': self._side_start, 'collect_candidates': self._collect_candidates,
                        'open_candidate': self._open_candidate, 'detail_offer': self._detail_offer,
                        'cart': self._cart, 'compare': self._compare, 'platform_review': self._platform_review,
                        'review_supplement': self._review_supplement}
            if stage not in handlers:
                raise RuntimeError('Unknown persisted runtime stage: %s' % stage)
            with span(self.store, task_id, 'workflow', stage):
                handlers[stage](task_id, context, generation)
            if stage == 'compare':
                return

    def _review_supplement(self, task_id, context, generation):
        supplement = context.get('pending_user_supplement') or {}
        original = supplement.get('original_stage')
        observation = self._capture(task_id, context['runtime']['serial'], 'understand_user_supplement', generation=generation)
        page = self._fast_page(observation) or {}
        references = [{**item, 'screenshot_path': item['path'], 'observation_id': 'upload-%s-%s' % (supplement['id'], index),
                       'provenance': 'USER_REFERENCE_NOT_LIVE_SCREEN'} for index, item in enumerate(supplement.get('images') or [])]
        side = context['runtime']['side'].lower()
        response = self._call('demand', task_id, generation, {
            'subtask': 'interpret_supplement', 'supplement': supplement,
            'original_stage': original, 'live_observation': observation.get('observation_id'),
            'current_page': page, 'selected_product': context.get(side + '_selected_candidate'),
            'actual_source_selection': context.get('source_selection'),
            'retry_history': list(ledger_for(self).snapshot(task_id).values()),
            'instruction': 'Read-only interpretation. Uploaded images are references, never live-page proof.'},
            [observation] + references)
        interpreted = response['data']
        self.store.event(task_id, 'USER_SUPPLEMENT_UNDERSTOOD', role='demand', message=interpreted['understanding'],
                         data={'supplement_id': supplement['id'], 'interpretation': interpreted,
                               'observation_id': observation.get('observation_id'), 'retry_counts_reset': False})
        context.pop('pending_user_supplement', None)
        if not page:
            page = self._recognize(task_id, generation, observation, 'Observe current page for supplementary guidance')
        route = route_supplement(original, interpreted, page, context.get(side + '_platform'))
        if response.get('conflicts') or response.get('status') not in {'SUCCESS', 'PARTIAL'}:
            route = None
        if route is None:
            self._human(task_id, context, generation, 'platform_verification', '补充已理解，下一步仍需确认',
                        interpreted.get('question') or '当前页面不足以继续。请回到本次商品或补充需要完成的操作。', original)
        context['user_guidance'] = {**interpreted, 'supplement_id': supplement['id'],
                                    'side': context['runtime']['side'], 'stage': route}
        context['runtime']['stage'] = route
        context['runtime'].pop('restart_requires_observation', None)
        context['runtime'].pop('candidate_return_pending', None)
        if route == 'cart':
            context['runtime']['cart_step'] = 'open'
            context.pop(side + '_cart_target', None)
            context.pop(side + '_cart_checkbox_anchor', None)
            context.pop('page_info_cache', None)
        if route == 'detail_offer':
            context.setdefault(side + '_detail_offer_progress', {})['resume_requires_capture'] = True
        self._save(task_id, context, generation)
        if route == 'detail_offer' and original == 'open_candidate':
            context['runtime'].pop('restart_requires_observation', None)
            context['runtime'].pop('candidate_return_pending', None)
            self._read_detail(task_id, context, generation, observation, context.get(side + '_selected_candidate'))
        self._save(task_id, context, generation)













    def _finish(self, task_id, context, generation, result):
        context["runtime"]["stage"] = "done"
        self._save(task_id, context, generation, status="COMPLETED", phase="DONE", result=result, manual_request=None, error=None)
        self.store.event(task_id, "TASK_STATUS", message=result["summary"], status="COMPLETED")
        self._owner("NONE", task_id)
        self._diagnose_async(task_id, None)


