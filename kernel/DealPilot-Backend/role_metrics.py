"""Measured role costs and review outcomes; never infer corrections from success."""
from datetime import datetime
import math


def _percentile(values, fraction):
    return round(sorted(values)[max(0, math.ceil(len(values) * fraction) - 1)], 2) if values else None


def _ms(timestamp):
    try:
        return datetime.fromisoformat(timestamp.replace('Z', '+00:00')).timestamp() * 1000
    except (ValueError, AttributeError):
        return None


def summarize(events, specs):
    roles = {spec['id']: {'name': spec['name'], 'calls': 0, 'failed': 0, 'duration_ms': [],
             'queue_ms': [], 'handoff_prepare_ms': [], 'result_validation_ms': [],
             'review_blocks': 0, 'review_issues': 0, 'confirmed_corrections': 0,
             'review_event_ids': [], 'subtasks': {}} for spec in specs}
    intervals, started, page_wait, observation, adb, retries = [], {}, 0, 0, 0, 0
    for event in events:
        data = event.get('data') or {}
        kind, role = event.get('kind'), event.get('role')
        entry = roles.get(role)
        if kind == 'ROLE_START':
            started[event['step_id']] = _ms(event.get('timestamp'))
        elif kind == 'ROLE_END' and entry is not None:
            entry['calls'] += 1
            entry['failed'] += event.get('status') == 'FAILED'
            for field, value in [('duration_ms', event.get('duration_ms')), ('queue_ms', data.get('queue_ms'))]:
                if isinstance(value, (int, float)):
                    entry[field].append(value)
            start, end = started.get(event.get('step_id')), _ms(event.get('timestamp'))
            if start is not None and end is not None and end >= start:
                intervals.append((start, end))
        elif kind == 'ROLE_HANDOFF' and entry is not None:
            for key in ('handoff_prepare_ms', 'result_validation_ms'):
                if isinstance(data.get(key), (int, float)):
                    entry[key].append(data[key])
            subtask = data.get('subtask') or 'unspecified'
            entry['subtasks'][subtask] = entry['subtasks'].get(subtask, 0) + 1
        elif kind == 'ROLE_REVIEW_DECISION' and entry is not None:
            entry['review_blocks'] += bool(data.get('blocking'))
            entry['review_issues'] += len(data.get('issues') or [])
            entry['review_event_ids'].append(event['id'])
        elif kind == 'CORRECTION_VERIFIED' and entry is not None and data.get('before_event_id') and data.get('after_evidence_ref'):
            entry['confirmed_corrections'] += 1
        elif kind == 'PAGE_WAIT':
            page_wait += event.get('duration_ms') or 0
        elif kind == 'OBSERVE':
            observation += event.get('duration_ms') or 0
        elif kind == 'ACTION_SENT':
            adb += event.get('duration_ms') or 0
        elif kind == 'ROLE_RETRY':
            retries += 1
    merged = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    for entry in roles.values():
        durations = entry.pop('duration_ms')
        entry.update(total_ms=round(sum(durations), 2) if durations else None,
                     p50_ms=_percentile(durations, .5), p95_ms=_percentile(durations, .95))
        for key in ('queue_ms', 'handoff_prepare_ms', 'result_validation_ms'):
            values = entry.pop(key)
            entry[key] = round(sum(values), 2) if values else None
        entry['sample_state'] = 'observed' if entry['calls'] else 'not_exercised'
    return {'roles': roles, 'role_active_wall_ms': round(sum(end - start for start, end in merged), 2),
            'page_wait_ms': round(page_wait, 2), 'observation_ms': round(observation, 2),
            'adb_sent_ms': round(adb, 2), 'role_retries': retries,
            'limitations': ['角色总耗时包含模型、传输与进程开销，不能等同模型推理耗时。',
                           '并行角色耗时不能相加作为总流程耗时；active wall 按事件区间去重。',
                           '交接只测输入组装与结果校验；历史缺失值为 null。',
                           '发现问题、阻止动作与已证实纠错分别统计；没有纠错事件不代表角色无价值。']}
