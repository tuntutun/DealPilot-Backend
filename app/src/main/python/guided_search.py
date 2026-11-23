"""Current Android search chrome, independent of rotating recommendation text."""
import re
import native_navigation as nav
from target_regions import unobscured_point


def jd_home_entry(observation):
    if observation.get('package') != 'com.jingdong.app.mall' or not nav.usable(observation):
        return None
    nodes = observation.get('targets', [])
    w, h = observation['width'], observation['height']
    header = '\n'.join(n.get('text', '') for n in nodes if nav.top(n, observation))
    if re.search(r'店内搜索|搜本店|外卖搜索|秒送搜索|小时达搜索|附近门店搜索', header):
        return None
    if any(n.get('editable') and nav.top(n, observation) for n in nodes):
        return None
    bottom = [re.sub(r'[,，\s]', '', n.get('text', '')) for n in nodes if n['bounds'][1] > h*.78]
    # A home-only widget and the bottom navigation establish global scope.
    # A page with only a generic search button does not.
    anchors = sum(any(re.fullmatch(p, label) for label in bottom) for p in
                  (r'首页(?:首页)?(?:已选中|未选中|按钮)*', r'购物车(?:\d+\+?)?(?:已选中|未选中|按钮)*',
                   r'我的(?:京东)?(?:已选中|未选中|按钮)*'))
    if anchors < 2:
        return None
    by_id = {n['id']: n for n in nodes}
    candidates = {}

    def add(n):
        l, t, r, b = n['bounds']
        if (n.get('clickable') and n.get('enabled', True) and not n.get('editable')
                and 0 <= l < r <= w and 0 <= t < b <= h*.28 and r-l >= w*.55 and b-t <= h*.10
                and not nav.HAZARD.search(n.get('text', ''))):
            candidates[n['id']] = n

    for n in nodes:
        if str(n.get('class', '')).endswith('.SearchBoxDynamic'):
            add(n)
        if nav.top(n, observation) and re.fullmatch(r'搜索(?:[,，\s]*按钮)?', n.get('text', '').strip()):
            parent = n
            for _ in range(5):
                parent = by_id.get(parent.get('parent_id'))
                if parent is None:
                    break
                add(parent)
    # Nested wrappers for one rectangle are one entry; disjoint bars are ambiguous.
    groups = {}
    for n in candidates.values():
        groups.setdefault(tuple(n['bounds']), n)
    return next(iter(groups.values())) if len(groups) == 1 else None


def assess(observation):
    base = nav.assess(observation) or {}
    if base.get('page_type') not in {None, 'UNKNOWN', 'HOME'} or base.get('overlays'):
        return base
    entry = jd_home_entry(observation)
    if entry:
        return {**base, 'page_type': 'HOME', 'platform': 'JD', 'page_loaded': True,
                'search_scope': 'GLOBAL', 'overlays': [], 'search_entry_id': entry['id'],
                'evidence_source': 'android_accessibility'}
    return base


def operation(observation, assessment, query, context):
    if assessment.get('page_type') == 'HOME':
        entry = jd_home_entry(observation)
        if entry:
            point = unobscured_point(observation, entry['bounds'], entry['center'])
            if point:
                return {'type': 'tap', 'native_intent': 'OPEN_SEARCH', 'target_id': entry['id'],
                        'target_text': entry.get('text') or '站内搜索栏', 'x': point[0], 'y': point[1]}
    return (nav.operation(observation, assessment, {'navigation_intent': 'SEARCH',
            'platform': nav.PLATFORMS.get(observation['package']), 'search_query': query}, context) or {}).get('action')


def diagnostic(observation, assessment, scope):
    state = observation.get('native_state') or {}
    return {'observation_id': observation['observation_id'], 'package': observation['package'],
            'page': assessment.get('page_type', 'UNKNOWN'), 'scope': scope,
            'input_allowed': observation.get('input_allowed'), 'target_count': len(observation.get('targets', [])),
            'truncated': state.get('truncated', False), 'windows': state.get('windows', []),
            'controls': [{k: n.get(k) for k in ('id', 'parent_id', 'text', 'resource_id', 'class', 'bounds', 'clickable', 'editable')}
                         for n in observation.get('targets', []) if nav.top(n, observation) or n['bounds'][1] > observation['height']*.78][:120]}
