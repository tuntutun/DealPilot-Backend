"""Durable, asynchronous ClickHouse export. SQLite events are the outbox."""
from datetime import datetime, timedelta, timezone
import hashlib
import ipaddress
import json
import math
from pathlib import Path
import re
import threading
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler

TABLES = ('dwd_agent_event', 'dwd_agent_span')
SAFE_FIELDS = {'request_id', 'span_id', 'parent_span_id', 'module', 'stage', 'clock',
               'started_at', 'ended_at', 'queue_ms', 'first_event_ms', 'first_content_ms',
               'model_ms', 'parse_ms', 'validation_ms', 'prepare_ms', 'process_ms',
               'turn_completed_ms', 'cleanup_ms', 'cleanup_terminated', 'process_exit_code',
               'handoff_prepare_ms', 'result_validation_ms', 'adb_ms', 'duration_ms',
               'observation_age_ms', 'effect_verified', 'sent', 'ok', 'status',
               'exception_type', 'error', 'operation', 'tool', 'reasoning_effort'}
SAFE_FIELDS.update({'budget_ms', 'budget_exceeded', 'exceeded_by_ms', 'continues',
                    'post_click_wait_ms', 'state_version', 'event_sequence', 'observer_epoch',
                    'evidence_source', 'local_fast_path', 'state_age_ms'})
SAFE_FIELDS.update({'navigation_model_skipped', 'local_match_ms', 'match_method', 'attempt', 'cache_hit'})


def clean_message(value):
    value = str(value or '')
    value = re.sub(r'(?i)(bearer\s+|(?:password|token|api[_-]?key)\s*[:=]\s*)[^\s,;"\']+', r'\1[REDACTED]', value)
    value = re.sub(r'\bsk-[A-Za-z0-9_-]+', '[REDACTED]', value)
    return value[:2000]


def _number(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def _date(value):
    return datetime.fromisoformat(value.replace('Z', '+00:00')).astimezone(timezone.utc)


def _timestamp(value):
    return _date(value).strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]


def rows_for_event(event, source_id):
    data = event.get('data') if isinstance(event.get('data'), dict) else {}
    context = event.get('context') if isinstance(event.get('context'), dict) else {}
    common = {'source_id': source_id, 'event_id': event['id'],
              'event_time': _timestamp(event['timestamp']), 'run_id': event.get('task_id') or '',
              'role': event.get('role') or '', 'phase': context.get('phase') or '',
              'platform': context.get('platform') or '', 'side': context.get('side') or '',
              'mode': context.get('mode') or 'UNKNOWN', 'model': context.get('model') or '',
              'algorithm_commit': context.get('algorithm_commit') or '',
              'algorithm_hash': context.get('algorithm_hash') or ''}
    safe = {key: (clean_message(value) if isinstance(value, str) else value)
            for key, value in data.items() if key in SAFE_FIELDS and type(value) in (str, int, float, bool, type(None))}
    row = {**common, 'kind': event['kind'], 'step_id': event.get('step_id') or '',
           'status': event.get('status') or '', 'duration_ms': event.get('duration_ms'),
           'message': clean_message(event.get('message')),
           'metadata_json': json.dumps(safe, ensure_ascii=False, allow_nan=False)}
    spans = []

    def add(module, stage, duration, suffix='', started_at=None, ended_at=None, parent_id='', clock='monotonic'):
        if not _number(duration):
            return
        end = _date(ended_at or event['timestamp'])
        start = _date(started_at) if started_at else end - timedelta(milliseconds=duration)
        spans.append({**common, 'span_id': data.get('span_id') if not suffix and data.get('span_id')
                      else '%s:%s:%s' % (source_id, event['id'], suffix or stage),
                      'parent_span_id': parent_id, 'request_id': data.get('request_id') or event.get('step_id') or '',
                      'module': module, 'stage': stage, 'status': event.get('status') or 'OK',
                      'started_at': _timestamp(start.isoformat()), 'ended_at': _timestamp(end.isoformat()),
                      'duration_ms': duration, 'clock': clock,
                      'boundary': 'measured' if started_at else 'duration_only_end_aligned'})

    kind = event['kind']
    if kind in {'STAGE_SPAN', 'STATE_DURATION', 'TASK_DURATION'}:
        add(data.get('module', 'unknown'), data.get('stage', 'unknown'), event.get('duration_ms'),
            started_at=data.get('started_at'), ended_at=data.get('ended_at'),
            parent_id=data.get('parent_span_id', ''), clock=data.get('clock', 'monotonic'))
    if kind == 'ROLE_END':
        add('role', 'total', event.get('duration_ms'))
        for field in ('queue_ms', 'first_event_ms', 'first_content_ms', 'prepare_ms', 'process_ms',
                      'turn_completed_ms', 'cleanup_ms', 'parse_ms', 'validation_ms'):
            add('role', field[:-3], data.get(field))
        for index, request in enumerate(data.get('transport_requests') or []):
            if isinstance(request, dict):
                for field in ('request_read_ms', 'connect_ms', 'upload_ms', 'response_headers_ms', 'header_ms', 'stream_ms', 'elapsed_ms'):
                    add('model_transport', field[:-3], request.get(field), suffix='transport_%d_%s' % (index, field))
    if kind == 'ROLE_HANDOFF':
        for field in ('handoff_prepare_ms', 'result_validation_ms'):
            add('handoff', field[:-3], data.get(field))
    if kind == 'PAGE_WAIT':
        add('page', 'loading_wait', event.get('duration_ms'))
    if kind in {'OBSERVE', 'ACTION_RESULT'} and (kind != 'ACTION_RESULT' or data.get('effect_verified') is not True):
        for index, item in enumerate(data.get('timings') or []):
            if not isinstance(item, dict):
                continue
            add('device', item.get('operation') or 'unknown', item.get('duration_ms', item.get('adb_ms')),
                suffix='device_%d' % index, started_at=item.get('started_at'), ended_at=item.get('ended_at'))
    return row, spans


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class ClickHouseSink:
    def __init__(self, config):
        self.endpoint = config['endpoint'].rstrip('/')
        url = urlsplit(self.endpoint)
        loopback = url.hostname == 'localhost'
        try:
            loopback = loopback or ipaddress.ip_address(url.hostname or '').is_loopback
        except ValueError:
            pass
        if (url.scheme not in {'http', 'https'} or not url.hostname or url.username or url.password
                or url.query or url.fragment or (url.scheme == 'http' and not loopback)):
            raise ValueError('Telemetry endpoint must use HTTPS, or loopback HTTP through an SSH tunnel')
        self.database = config.get('database', 'dealpilot')
        if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,63}', self.database):
            raise ValueError('Invalid telemetry database')
        self.username, self.password = config.get('username', 'agent_writer'), config.get('password', '')
        self.timeout = min(max(float(config.get('timeout_seconds', 10)), 1), 30)
        self.destination = hashlib.sha256((self.endpoint + '/' + self.database).encode()).hexdigest()
        self._opener = build_opener(_NoRedirect)

    def insert(self, table, rows):
        if not rows:
            return
        if table not in TABLES:
            raise ValueError('Unknown telemetry table')
        query = 'INSERT INTO %s.%s FORMAT JSONEachRow' % (self.database, table)
        url = self.endpoint + '/?' + urlencode({'query': query, 'date_time_input_format': 'best_effort',
                                               'wait_end_of_query': 1, 'async_insert': 0})
        body = ('\n'.join(json.dumps(row, ensure_ascii=False, allow_nan=False) for row in rows) + '\n').encode()
        request = Request(url, data=body, headers={'Content-Type': 'application/x-ndjson',
                          'X-ClickHouse-User': self.username, 'X-ClickHouse-Key': self.password})
        with self._opener.open(request, timeout=self.timeout) as response:
            reply = response.read(65536)
            if response.status != 200 or reply.strip():
                raise RuntimeError('ClickHouse did not acknowledge an empty successful INSERT response')


class CloudExporter:
    def __init__(self, store, config=None, sink=None):
        self.store = store
        self.sink = sink or (ClickHouseSink(config) if config and config.get('endpoint') else None)
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._thread = None
        self._failures = 0
        self._last_success = None
        self._last_error = None

    @classmethod
    def from_file(cls, store, path):
        config = json.loads(Path(path).read_text()) if path and Path(path).is_file() else None
        return cls(store, config)

    def flush_once(self):
        if not self.sink:
            return 0
        with self._lock:
            after = self.store.telemetry_checkpoint(self.sink.destination)
            batch = self.store.telemetry_batch(after)
            if not batch:
                return 0
            events, spans = [], []
            for event in batch:
                row, measurements = rows_for_event(event, self.store.source_id)
                events.append(row)
                spans.extend(measurements)
            # Acknowledgement follows BOTH tables. Retried rows deduplicate by stable IDs.
            self.sink.insert(TABLES[0], events)
            self.sink.insert(TABLES[1], spans)
            self.store.telemetry_checkpoint(self.sink.destination, batch[-1]['id'])
            with self._state_lock:
                self._failures, self._last_error = 0, None
                self._last_success = datetime.now(timezone.utc).isoformat()
            return len(batch)

    def start(self):
        if self.sink and self._thread is None:
            self._thread = threading.Thread(target=self._run, name='cloud-telemetry', daemon=True)
            self._thread.start()

    def _run(self):
        while not self._stop.is_set():
            delay = 2
            try:
                if self.flush_once() == 500:
                    delay = 0.1
            except Exception as error:
                with self._state_lock:
                    self._failures += 1
                    # HTTP errors can contain endpoints or credentials: retain only type/code.
                    self._last_error = type(error).__name__ + (': HTTP %s' % error.code if hasattr(error, 'code') else '')
                    delay = min(60, 2 ** min(self._failures, 6))
            self._stop.wait(delay)

    def status(self):
        cursor = self.store.telemetry_checkpoint(self.sink.destination) if self.sink else 0
        with self.store._lock:
            row = self.store._db.execute('SELECT COUNT(*),MAX(timestamp) FROM events WHERE id>?', (cursor,)).fetchone()
            pending, latest = row[0], row[1]
        with self._state_lock:
            return {'state': 'NOT_CONFIGURED' if not self.sink else 'RETRYING' if self._last_error else
                    'UPLOADING' if pending else 'SYNCED', 'source_id': self.store.source_id,
                    'acknowledged_event_id': cursor, 'pending_events': pending,
                    'latest_pending_at': latest, 'last_success': self._last_success,
                    'last_error': self._last_error, 'consecutive_failures': self._failures}

    def close(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=(self.sink.timeout * 2 + 2))
