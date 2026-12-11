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


def jd_search_input(observation):
    """JD's current search editor: an id-less EditText and a "搜索 按钮" control.

    Recorded 2026-11-27 (0.5.79): the shared kernel read this page as UNKNOWN, so the
    search waited 15 s for an input page that was already open and then stopped.
    """
    if observation.get('package') != 'com.jingdong.app.mall' or not nav.usable(observation):
        return None
    top = [n for n in observation.get('targets', []) if nav.top(n, observation) and n.get('enabled', True)]
    fields = [n for n in top if n.get('editable')]
    # 0.5.91: before anything is typed the "搜索 按钮" control is not clickable; the
    # page is still the input page.
    labelled = [n for n in top if not n.get('editable') and re.fullmatch(r'搜索(?:按钮)?', _label(n))]
    # The visible label may be a non-clickable child of the search button.
    # Resolve the same bounded clickable ancestor used by native navigation.
    live, dead = {}, False
    for label in labelled:
        target = nav._clickable(label, observation)
        if target and target.get('enabled', True) and nav.top(target, observation):
            live[target['id']] = target
        elif target:
            dead = True
    live = list(live.values())
    submits = live or labelled
    backs = [n for n in top if re.fullmatch(r'返回(?:上一页|按钮)?', _label(n))]
    if len(fields) != 1 or len(submits) != 1 or not backs:
        return None
    # submit_dead: the button exists but is disabled or covered. A label with no
    # clickable ancestor at all is not dead: 0.5.100's "搜索 按钮" stayed
    # clickable=false after typing and is tapped by its own coordinates.
    return {'field': fields[0], 'submit': submits[0], 'submit_live': bool(live), 'submit_dead': dead and not live}


def jd_search_results(observation):
    """JD's 2026-12 results page: a "<词> 搜索栏内容 <词>" caption over product rows.

    0.5.91 read it as UNKNOWN (its sort bar is not in the tree), so a submitted
    search stopped with "搜索已提交，但尚未读到对应结果".
    """
    if observation.get('package') != 'com.jingdong.app.mall' or not nav.usable(observation):
        return None
    nodes = observation.get('targets', [])
    if any(n.get('editable') and nav.top(n, observation) for n in nodes):
        return None
    # "删除搜索栏内容" is the clear button beside the caption, not a caption.
    captions = [n for n in nodes if nav.top(n, observation)
                and re.match(r'\s*[^\s].*?\s*搜索栏内容', n.get('text') or '')
                and not (n.get('text') or '').strip().startswith('删除')]
    rows = sum(1 for n in nodes if _label(n) in {'加购物车', '加入购物车'} or re.search(r'[¥￥]\s*\d|\d+(?:\.\d+)?元', n.get('text') or ''))
    if len(captions) != 1 or rows < 2:
        return None
    query = captions[0]['text'].split('搜索栏内容')[0].strip()
    return {'caption': captions[0], 'query': query} if query else None


def jd_entry_point(observation, entry):
    """Tap the blank part of JD's home search bar, not a hot-word chip inside it.

    0.5.91: the bar's centre landed on a recommended word ("徕卡影像") and the page
    stayed on home; taps on the blank part between the words and 拍照购 opened input.
    """
    l, t, r, b = entry['bounds']
    inside = [n for n in observation.get('targets', []) if n is not entry and n['bounds'][0] >= l
              and n['bounds'][2] <= r and n['bounds'][1] >= t and n['bounds'][3] <= b]
    right_end = min([n['bounds'][0] for n in inside if re.fullmatch(r'拍照购|搜索(?:按钮)?', _label(n))
                     and n['bounds'][0] > (l + r) / 2] + [r])
    left_end = max([n['bounds'][2] for n in inside if n['bounds'][2] <= right_end] + [l])
    if right_end - left_end >= 40:
        return ((left_end + right_end) // 2, (t + b) // 2)
    return tuple(entry['center'])


def assess(observation):
    base = nav.assess(observation) or {}
    if base.get('page_type') not in {None, 'UNKNOWN', 'HOME'} or base.get('overlays'):
        return base
    found = jd_search_results(observation) if base.get('page_type') != 'HOME' else None
    if found:
        return {**base, 'page_type': 'SEARCH_RESULTS', 'platform': 'JD', 'page_loaded': True, 'overlays': [],
                'search_query': found['query'], 'search_scope': base.get('search_scope') or 'UNKNOWN',
                'evidence_source': 'android_accessibility'}
    controls = jd_search_input(observation) if base.get('page_type') != 'HOME' else None
    if controls:
        field = controls['field']
        return {**base, 'page_type': 'SEARCH_INPUT', 'platform': 'JD', 'page_loaded': True, 'overlays': [],
                'search_query': field.get('value') or field.get('text') or '',
                'search_scope': base.get('search_scope') or 'UNKNOWN', 'evidence_source': 'android_accessibility'}
    entry = jd_home_entry(observation)
    if entry:
        return {**base, 'page_type': 'HOME', 'platform': 'JD', 'page_loaded': True,
                'search_scope': 'GLOBAL', 'overlays': [], 'search_entry_id': entry['id'],
                'evidence_source': 'android_accessibility'}
    return base


def operation(observation, assessment, query, context):
    controls = jd_search_input(observation) if assessment.get('page_type') == 'SEARCH_INPUT' else None
    if controls:
        if assessment.get('search_scope') != 'GLOBAL':
            return None
        field, submit = controls['field'], controls['submit']
        if nav.key(field.get('value') or field.get('text')) != nav.key(query):
            return {'type': 'type_text', 'native_intent': 'TYPE_SEARCH', 'target_id': field['id'],
                    'target_text': field.get('text') or '搜索框', 'text': query,
                    'x': field['center'][0], 'y': field['center'][1]}
        # 0.5.100: JD keeps "搜索 按钮" clickable=false even after the text lands;
        # SUBMIT_SEARCH is a coordinate gesture, so tap it once the field holds the query.
        if controls['submit_dead']:
            return None
        point = unobscured_point(observation, submit['bounds'], submit['center'])
        return point and {'type': 'tap', 'native_intent': 'SUBMIT_SEARCH', 'target_id': submit['id'],
                          'target_text': submit.get('text') or '搜索', 'x': point[0], 'y': point[1]}
    if assessment.get('page_type') == 'HOME':
        entry = jd_home_entry(observation)
        if entry:
            point = unobscured_point(observation, entry['bounds'], jd_entry_point(observation, entry))
            if point:
                return {'type': 'tap', 'native_intent': 'OPEN_SEARCH', 'target_id': entry['id'],
                        'target_text': entry.get('text') or '站内搜索栏', 'x': point[0], 'y': point[1]}
    return (nav.operation(observation, assessment, {'navigation_intent': 'SEARCH',
            'platform': nav.PLATFORMS.get(observation['package']), 'search_query': query}, context) or {}).get('action')


def cart_home_entry(observation):
    """A hot JD launch can restore its cart tab in the launcher Activity.

    Bind only the cart's bottom home tab, never its local search icon. The
    adjacent cart/mine tabs and an independent cart classification are required.
    """
    import guided_pages as pages
    if (observation.get('package') != 'com.jingdong.app.mall' or not nav.usable(observation)
            or pages.page(observation) != 'CART' or blocking_popup(observation)):
        return None
    w, h = observation['width'], observation['height']
    tabs = [n for n in observation.get('targets', []) if n.get('clickable') and n.get('enabled', True)
            and (n.get('native_target') or {}).get('enabled', True)
            and not n.get('editable') and 0 <= n['bounds'][0] < n['bounds'][2] <= w
            and h*.90 <= n['bounds'][1] < n['bounds'][3] <= h*.99
            and w*.10 <= n['bounds'][2]-n['bounds'][0] <= w*.30
            and n['bounds'][3]-n['bounds'][1] <= h*.09]
    homes = [n for n in tabs if _label(n) == '首页' and n['bounds'][2] <= w*.30]
    if len(homes) != 1:
        return None
    home = homes[0]
    def beside(pattern):
        return sum(bool(re.fullmatch(pattern, _label(n))) and n['bounds'][0] >= home['bounds'][2]
                   and abs(n['bounds'][1]-home['bounds'][1]) <= h*.015
                   and abs(n['bounds'][3]-home['bounds'][3]) <= h*.015 for n in tabs) == 1
    if not (beside(r'购物车\d*\+?') and beside(r'我的(?:京东)?')):
        return None
    return home if unobscured_point(observation, home['bounds'], home['center']) else None


# Close controls a shop draws under or on a promotion popup. Recorded 2026-11-25 on
# Taobao home: a "限时福利砸中你" poplayer with a separate "关闭按钮" below it. The
# shared kernel only knew "关闭/跳过/×" next to red-packet wording, so the search-bar
# tap went into the popup's backdrop and the search stopped.
POPUP_CLOSES = {'关闭', '关闭按钮', '关闭弹窗', '关闭广告', '关闭浮层', '关闭窗口', '×', '✕', '✖', '跳过', '跳过广告'}


def system_banner(observation):
    """A system notification banner over the top of the shop (not the status bar).

    2026-11-27 (0.5.79): a heads-up notification (systemui window 0..367 px) covered
    Taobao's 搜索 button right after typing; the search stopped instead of waiting.
    """
    h = observation.get('height') or 0
    for window in (observation.get('native_state') or {}).get('windows') or []:
        b = window.get('bounds') or {}
        if (window.get('package') == 'com.android.systemui' and h and b.get('top', h) <= h * .05
                and h * .06 < b.get('bottom', 0) <= h * .35):
            return window
    return None


def _label(node):
    return re.sub(r'\s+', '', str(node.get('text') or node.get('description') or ''))


def blocking_popup(observation):
    """The close control of a modal popup over a shop page, or None.

    A popup is a large dialog body (or a shop poplayer container) in the middle of
    the screen with one small close control on or just below it. Only closing is
    offered; the popup's own buttons (领取/收下/查看) are never touched.
    """
    w, h = observation.get('width') or 0, observation.get('height') or 0
    if not w or not h:
        return None
    nodes = observation.get('targets', [])

    def size(n):
        l, t, r, b = n['bounds']
        return r - l, b - t

    closes = [n for n in nodes if n.get('clickable') and n.get('enabled', True) and _label(n) in POPUP_CLOSES
              and size(n)[0] <= w * .16 and size(n)[1] <= h * .09
              and h * .15 < (n['bounds'][1] + n['bounds'][3]) / 2 < h * .92]
    if not closes:
        return None
    bodies = [n for n in nodes if n['bounds'][1] > h * .12 and (
        'poplayer' in str(n.get('resource_id') or '').lower()
        or n.get('clickable') and size(n)[0] >= w * .5 and h * .2 <= size(n)[1] <= h * .8)]
    found = {}
    for close in closes:
        cx, cy = (close['bounds'][0] + close['bounds'][2]) / 2, (close['bounds'][1] + close['bounds'][3]) / 2
        if any(b['bounds'][0] <= cx <= b['bounds'][2] and b['bounds'][1] - h * .12 <= cy <= b['bounds'][3] + h * .12
               and b is not close for b in bodies):
            found.setdefault(tuple(close['bounds']), close)
    return next(iter(found.values())) if len(found) == 1 else None


def popup_texts(observation, close):
    """Short texts near the popup, for the event log only."""
    h = observation.get('height') or 0
    top, bottom = close['bounds'][1] - h * .5, close['bounds'][3]
    return [_label(n)[:30] for n in observation.get('targets', [])
            if _label(n) and top <= n['bounds'][1] <= bottom][:8]


def diagnostic(observation, assessment, scope):
    state = observation.get('native_state') or {}
    return {'observation_id': observation['observation_id'], 'package': observation['package'],
            'page': assessment.get('page_type', 'UNKNOWN'), 'scope': scope,
            'input_allowed': observation.get('input_allowed'), 'target_count': len(observation.get('targets', [])),
            'truncated': state.get('truncated', False), 'windows': state.get('windows', []),
            'controls': [{k: n.get(k) for k in ('id', 'parent_id', 'text', 'resource_id', 'class', 'bounds', 'clickable', 'editable')}
                         for n in observation.get('targets', []) if nav.top(n, observation) or n['bounds'][1] > observation['height']*.78][:120]}
