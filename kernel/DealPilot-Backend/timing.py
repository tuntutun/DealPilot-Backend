"""Measured spans. Device/runtime code never performs network telemetry writes."""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from functools import wraps
import time
import threading
import uuid

_parent = ContextVar('dealpilot_span', default='')


@contextmanager
def span(store, task_id, module, stage, role='', request_id='', status_getter=None, soft_budget_ms=None):
    started_at = datetime.now(timezone.utc).isoformat(timespec='milliseconds')
    started = time.perf_counter_ns()
    span_id, parent_id = uuid.uuid4().hex, _parent.get()
    token = _parent.set(span_id)
    status = 'OK'
    reported = threading.Event()
    report_lock = threading.Lock()

    def report_slow():
        # A performance budget is observational. It never cancels a worker,
        # changes task ownership, retries input, or turns a task into ERROR.
        with report_lock:
            if reported.is_set():
                return
            reported.set()
        elapsed = (time.perf_counter_ns() - started) / 1_000_000
        try:
            store.event(task_id, 'SLOW_STEP', role=role, step_id=request_id or span_id,
                        duration_ms=elapsed, status='SLOW',
                        message='步骤超过性能目标，记录耗时并继续当前流程',
                        data={'span_id': span_id, 'module': module, 'stage': stage,
                              'budget_ms': soft_budget_ms, 'continues': True,
                              'exceeded_by_ms': max(0, elapsed - soft_budget_ms)})
        except Exception:
            # Reporting cannot interrupt an in-flight device/model operation.
            pass

    timer = None
    if soft_budget_ms is not None and soft_budget_ms > 0:
        timer = threading.Timer(soft_budget_ms / 1000, report_slow)
        timer.daemon = True
        timer.start()
    try:
        yield span_id
        if status_getter:
            status = status_getter()
    except BaseException as error:
        status = 'INTERRUPTED' if type(error).__name__ in {'_Interrupted', 'KeyboardInterrupt'} else 'FAILED'
        raise
    finally:
        duration_ms = (time.perf_counter_ns() - started) / 1_000_000
        if timer:
            timer.cancel()
            if duration_ms > soft_budget_ms:
                report_slow()
        ended_at = datetime.now(timezone.utc).isoformat(timespec='milliseconds')
        _parent.reset(token)
        store.event(task_id, 'STAGE_SPAN', role=role, step_id=request_id or span_id,
                    duration_ms=duration_ms, status=status,
                    data={'span_id': span_id, 'parent_span_id': parent_id,
                          'module': module, 'stage': stage, 'request_id': request_id,
                          'budget_ms': soft_budget_ms, 'budget_exceeded': bool(soft_budget_ms and duration_ms > soft_budget_ms),
                          'started_at': started_at, 'ended_at': ended_at, 'clock': 'monotonic'})


def timed(module, stage, task_index=0, role_index=None, soft_budget_ms=None):
    def decorate(function):
        @wraps(function)
        def measured(self, *args, **kwargs):
            task_id = args[task_index] if len(args) > task_index else kwargs.get('task_id')
            role = args[role_index] if role_index is not None and len(args) > role_index else kwargs.get('role', '')
            with span(self.store, task_id, module, stage, role=role, soft_budget_ms=soft_budget_ms):
                return function(self, *args, **kwargs)
        return measured
    return decorate
