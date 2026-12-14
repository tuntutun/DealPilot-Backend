"""Phone-only shopping shortcuts. Deliberately separate from guided commerce commands."""
import json
import os
from pathlib import Path
from urllib.parse import urlsplit


# Activity URLs come from the operator, never from the workbench, the model or the clipboard.
SITES = {
    'tb': ('taobao.com', 'tmall.com'), 'jd': ('jd.com',), 'pd': ('yangkeduo.com', 'pinduoduo.com'),
    'mt': ('meituan.com',), 'dd': ('didiglobal.com', 'xiaojukeji.com'), 'hx': ('xiaojukeji.com',),
    'gd': ('amap.com',), 'fz': ('fliggy.com',), 'tc': ('ly.com',),
}
CATEGORIES = {'food': ['mt', 'tb', 'jd'], 'shop': ['tb', 'jd', 'pd'], 'flash': ['mt', 'tb'],
              'ride': ['hx', 'dd', 'gd'], 'stay': ['fz', 'dd', 'tc'], 'flight': ['dd', 'tc']}
IDS = {site + '-' + category for category, sites in CATEGORIES.items() for site in sites}
FREE_ACTIONS = ('一键领取', '一键领券', '一键领神券', '一键全领', '全部领取', '免费领取')
# Only navigate from a known home entry, then require a separate page heading and free button.
# Other categories remain off until a reviewed campaign has been supplied.
DEFAULT_ROUTES = {site + '-shop': {'page': '领券中心', 'action': '一键领取', 'entry': '领券中心'}
                  for site in ('jd', 'tb', 'pd')}


def catalog():
    filename = os.environ.get('DEALPILOT_COUPON_CATALOG')
    if not filename:
        return DEFAULT_ROUTES
    file = Path(filename)
    if file.stat().st_size > 65536:
        raise ValueError('catalog too large')
    raw = json.loads(file.read_text(encoding='utf-8'))
    if not isinstance(raw, dict) or not raw.keys() <= IDS:
        raise ValueError('unknown campaign')
    output = {}
    for key, item in raw.items():
        if not isinstance(item, dict):
            raise ValueError('invalid campaign')
        site = key.split('-')[0]
        url, page, action = item.get('url'), item.get('page'), item.get('action')
        if (not isinstance(url, str) or not 1 <= len(url) <= 2048 or '\\' in url
                or any(ord(c) < 33 for c in url)):
            raise ValueError('invalid link')
        target = urlsplit(url)
        if (target.scheme != 'https' or target.username is not None or target.port is not None
                or not any(target.hostname == d or (target.hostname or '').endswith('.' + d) for d in SITES[site])):
            raise ValueError('invalid origin')
        if not isinstance(page, str) or not 2 <= len(page.strip()) <= 40 or action not in FREE_ACTIONS or page in FREE_ACTIONS:
            raise ValueError('invalid page or action')
        output[key] = {'page': page.strip(), 'url': url, 'action': action}
    return output


def dispatch(bridge, runtime, body):
    action = body.get('action')
    if action not in ('status', 'select', 'claim', 'compare', 'orb', 'stop', 'rerun', 'visit'):
        return 400, {'error': 'invalid_action'}
    payload = {'action': action}
    if action == 'select':
        ids = body.get('ids')
        if not isinstance(ids, list) or len(ids) > len(IDS) or any(not isinstance(k, str) or k not in IDS for k in ids):
            return 400, {'error': 'invalid_range'}
        payload['ids'] = list(dict.fromkeys(ids))
    if action == 'orb':
        if not isinstance(body.get('enabled'), bool):
            return 400, {'error': 'invalid_switch'}
        payload['enabled'] = body['enabled']
    if action in ('compare', 'rerun', 'visit'):
        if body.get('site') not in ('jd', 'tb', 'pd'):
            return 400, {'error': 'invalid_shop'}
        payload['site'] = body['site']
    if action == 'rerun':
        key = body.get('id')
        if not isinstance(key, str) or not key.isdigit() or len(key) > 16:
            return 400, {'error': 'invalid_record'}
        payload['id'] = key
    if action in ('claim', 'compare', 'rerun', 'visit'):
        status = runtime.status()
        if status.get('active_task_id') or status.get('queued_task_ids'):
            return 409, {'error': 'busy', 'message': '请先暂停或结束进行中的比价任务'}
    if action not in ('stop',):
        try:
            payload['routes'] = catalog()
        except (OSError, ValueError, TypeError):
            payload['routes'] = {}
            payload['configError'] = True
    try:
        result = json.loads(str(bridge.request('quick_shopping', json.dumps(payload, ensure_ascii=False))))
        if not isinstance(result, dict) or result.get('protocol') != 1:
            return 503, {'error': 'unsupported', 'message': '请连接支持快捷购物的手机版本'}
    except (OSError, RuntimeError, ValueError, TypeError):
        return 503, {'error': 'offline', 'message': '暂时无法连接手机，请返回 DP 确认状态'}
    return (200 if result.get('ok') else 409), result
