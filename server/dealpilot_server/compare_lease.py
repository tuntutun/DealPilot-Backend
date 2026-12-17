"""Per-device comparison state. A worker owns one directory and serializes updates."""
import json
import math
import os
import re
from datetime import datetime, timedelta, timezone


LEASE_SECONDS = 15
PAUSE_SECONDS = 300
CHINA = timezone(timedelta(hours=8))
ID = re.compile('[0-9a-f]{32}')


def write_record(path, record):
    temp = path.with_suffix('.new')
    with temp.open('w', encoding='utf-8') as out:
        json.dump(record, out, ensure_ascii=False, allow_nan=False)
        out.flush()
        os.fsync(out.fileno())
    temp.replace(path)


def retry_after(events, now):
    """Only accepted tasks affect the rolling ten-minute and local-day limits."""
    day = datetime.fromtimestamp(now, CHINA).replace(hour=0, minute=0, second=0, microsecond=0)
    recent = sorted(t for _, t in events if now - t < 600)
    until = recent[-2] + 600 if len(recent) >= 2 else 0
    if sum(t >= day.timestamp() for _, t in events) >= 10:
        until = max(until, (day + timedelta(days=1)).timestamp())
    return max(0, math.ceil((until - now) * 1000))


def safe_checkpoint(data):
    """Accept summaries only. Never persist arbitrary pages, screenshots or handles."""
    if not isinstance(data, dict):
        raise ValueError('checkpoint')
    result = {}
    for name in ('seq', 'firstCents', 'firstAt', 'secondCents', 'secondAt', 'qty', 'candidate'):
        value = data.get(name)
        if type(value) is int and 0 <= value < 2**63:
            result[name] = value
    for name in ('step', 'name', 'reason', 'unit', 'item', 'shop'):
        value = data.get(name)
        if isinstance(value, str) and len(value) <= 180 and '://' not in value:
            result[name] = value
    specs = data.get('specs')
    if isinstance(specs, list) and len(specs) <= 8 and all(
            isinstance(s, str) and len(s) <= 120 and '://' not in s for s in specs):
        result['specs'] = specs
    return result


class ComparisonLedger:
    """Persist a lease, its budget and stop receipts atomically with admission."""

    def __init__(self, directory):
        self.path = directory / 'compare-session.json'
        previous = directory / 'compare-starts.json'
        if self.path.exists():
            self.data = json.loads(self.path.read_text())
        else:
            self.data = dict(starts=json.loads(previous.read_text()) if previous.exists() else [],
                             stopped={}, current=None)

    def commit(self, current, now, *, start=None, stop=None):
        events = [row for row in self.data['starts'] if now - row[1] < 86400]
        stopped = {key: reply for key, reply in self.data['stopped'].items() if now - reply['at'] < 86400}
        if start:
            events.append([start, now])
        if stop:
            stopped[stop['task']] = dict(at=now, reply=stop)
        data = dict(starts=events, stopped=stopped, current=current)
        write_record(self.path, data)
        self.data = data
