"""Conservative local page facts and intent-to-node navigation.

These rules never infer product identity, eligibility, payable prices, or a
successful business effect from an input receipt. Unknown states use vision.
"""
import re
import hashlib
import json
from target_regions import candidate_target, unobscured_point
from page_facts import page_matches

PLATFORMS = {'com.taobao.taobao': 'TAOBAO_FAMILY', 'com.tmall.wireless': 'TAOBAO_FAMILY', 'com.jingdong.app.mall': 'JD'}
HAZARD = re.compile(r'领取|领券|支付|付款|结算|购买|加购|加入购物车|开通|以旧换新|活动|开心收下|subscribe|checkout', re.I)


def key(value):
    return re.sub(r'\s+', '', str(value or '')).casefold()


def usable(observation):
    state = observation.get('native_state') or {}
    return bool(state.get('protocol') == 1 and state.get('screenReady') and not state.get('nativeTaskOwnsDevice')
                and observation.get('input_allowed') and observation.get('package') in PLATFORMS)


def top(node, observation):
    return node['bounds'][1] < observation['height'] * .28


def scope(observation):
    header = [t.get('text', '') for t in observation.get('targets', []) if top(t, observation)]
    if any(re.search(r'店内搜索|搜本店|本店商品|店铺内', t) for t in header):
        return 'SHOP'
    if any(re.search(r'全站搜索|全网搜索|全站商品|全部商品搜索', t) for t in header):
        return 'GLOBAL'
    return 'UNKNOWN'


def search_header_signature(observation):
    values = [{k: t.get(k) for k in ('text', 'value', 'resource_id', 'bounds', 'editable', 'checked', 'selected')}
              for t in observation.get('targets', []) if top(t, observation)]
    return hashlib.sha256(json.dumps(values, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def assess(observation):
    if not usable(observation):
        return None
    targets = observation['targets']
    labels = [key(t.get('text')) for t in targets]
    all_text = '\n'.join(labels)
    page_scope = scope(observation)
    overlays = []
    closes = [t for t in targets if key(t.get('text')) in {'关闭', '关闭广告', '跳过', '×', '✕'}]
    if closes and re.search(r'恭喜.*红包|开心收下|拆红包|领取红包|广告倒计时', all_text):
        overlays = [{'type': 'RED_PACKET' if '红包' in all_text else 'AD_PROMPT', 'blocking': True, 'z_order': 1}]
        page = 'UNKNOWN'
    elif any(t in {'登录', '立即登录', '账号登录', '手机号登录'} for t in labels) and re.search(r'验证码|密码|手机号', all_text):
        page = 'LOGIN'
    elif re.search(r'拖动滑块|完成安全验证|请完成验证|滑动验证', all_text):
        page = 'VERIFICATION'
    elif any(t in {'优惠明细', '优惠详情', '优惠说明', '优惠管理'} for t in labels) and closes:
        page = 'OFFER_PANEL'
    elif any(t.startswith('合计') for t in labels) and any(t.startswith('全选') for t in labels) and re.search(r'去?结算', all_text):
        page = 'CART'
    elif ('加入购物车' in all_text or '立即购买' in all_text) and sum(word in labels for word in ('客服', '店铺', '购物车')) >= 2:
        page = 'PRODUCT_DETAIL'
    elif sum(any(t.startswith(word) for t in labels) for word in ('综合', '销量', '筛选')) >= 2 and re.search(r'[¥￥]|\d+(?:\.\d+)?元', all_text):
        page = 'SEARCH_RESULTS'
    elif any(t.get('editable') and top(t, observation) for t in targets) and any(t in {'搜索', '搜索商品', '搜索宝贝'} for t in labels):
        page = 'SEARCH_INPUT'
    elif sum(any(re.fullmatch(pattern, t) for t in labels) for pattern in
             (r'首页(?:首页[,，]?已选中)?', r'购物车(?:\d+\+?)?',
              r'我的淘宝' if observation['package'] != 'com.jingdong.app.mall' else r'我的')) >= 2 and any(
            top(t, observation) and (t.get('editable') or 'search' in str(t.get('resource_id', '')).lower() or '搜索' in t.get('text', '')) for t in targets):
        page = 'HOME'
        if page_scope == 'UNKNOWN':
            page_scope = 'GLOBAL'
    else:
        if not any(top(t, observation) and ('search' in str(t.get('resource_id', '')).lower()
                   or key(t.get('text')) in {'搜索商品', '搜索宝贝', '搜索框', '搜索栏'}) for t in targets):
            return None
        page = 'UNKNOWN'
    editors = [t for t in targets if t.get('editable') and top(t, observation)]
    query = (editors[0].get('value') or editors[0].get('text')) if len(editors) == 1 else None
    if not query:
        visible = [t['text'].split('搜索栏内容')[0].strip() for t in targets if top(t, observation) and '搜索栏内容' in t.get('text', '')]
        query = visible[0] if len(visible) == 1 else None
    if not query:
        captions = [t for t in targets if top(t, observation) and str(t.get('resource_id', '')).endswith('/searchEdit')]
        if len(captions) == 1:
            query = captions[0].get('value') or captions[0].get('text')
    return {'page_type': page, 'platform': PLATFORMS[observation['package']], 'page_loaded': page != 'UNKNOWN',
            'overlays': overlays, 'search_query': query, 'search_scope': page_scope,
            'landmarks': [{'label': t.get('text', '')[:160], 'x': t['center'][0], 'y': t['center'][1]}
                          for t in targets if t.get('text')][:24],
            'evidence_source': 'android_accessibility', 'state_version': observation['native_state']['stateVersion']}


def _clickable(node, observation):
    by_id = {t['id']: t for t in observation['targets']}
    current = node
    for _ in range(4):
        if current.get('clickable') and not HAZARD.search(current.get('text', '')):
            return current
        parent = by_id.get(current.get('parent_id'))
        if not parent or parent['bounds'][3] - parent['bounds'][1] > observation['height'] * .35:
            break
        current = parent
    return None


def search_input_controls(observation):
    """Identify input chrome; its presence alone does not prove global scope."""
    page = assess(observation)
    if not page or page['page_type'] != 'SEARCH_INPUT' or page['search_scope'] in {'SHOP', 'LOCAL_DELIVERY'}:
        return None
    targets = [t for t in observation['targets'] if top(t, observation) and t.get('enabled', True)]
    # JD's current native editor has no resource ID, and its visible 搜索
    # text is a child of the clickable button. Bind the actual controls.
    fields = [t for t in targets if t.get('editable')]
    submit = _unique([t for t in targets if not t.get('editable') and key(t.get('text')) == '搜索'], observation)
    submits = [submit] if submit else []
    backs = [t for t in targets if t.get('clickable') and key(t.get('text')) in {'返回', '返回上一页', '返回按钮'}]
    if any(len(nodes) != 1 for nodes in (fields, submits, backs)):
        return None
    return {'field': fields[0], 'submit': submits[0], 'back': backs[0]}


def _unique(nodes, observation):
    candidates = {n['id']: ({**n, 'semantic_label': node['text']} if not n.get('text') and node.get('text') else n)
                  for node in nodes if (n := _clickable(node, observation)) is not None}
    # Nested wrappers with identical bounds represent one control, not two
    # separate search entries. Adjacent or unrelated controls remain ambiguous.
    candidates = {ref: target for ref, target in candidates.items() if not any(
        other.get('parent_id') == ref and other.get('bounds') == target.get('bounds')
        for other in candidates.values())}
    return next(iter(candidates.values())) if len(candidates) == 1 else None


def offer_entry_target(observation):
    """Bind JD's expand arrow through its current offer row, not a summary tag."""
    targets = observation.get('targets') or []
    explicit = _unique([t for t in targets if key(t.get('text')) in
                       {'优惠明细', '优惠详情', '优惠管理', '查看优惠'}], observation)
    if explicit:
        return explicit
    if PLATFORMS.get(observation.get('package')) != 'JD':
        return None
    labels = [t for t in targets if key(t.get('text')) in {'可再享', '可再享：', '可再享:'}]
    if len(labels) != 1:
        return None
    by_id = {t['id']: t for t in targets}
    row = labels[0]
    for _ in range(4):
        row = by_id.get(row.get('parent_id'))
        if not row or row['bounds'][3] - row['bounds'][1] > observation['height'] * .12:
            return None
        arrows = [t for t in targets if t.get('parent_id') == row['id'] and t.get('clickable')
                  and not t.get('text') and str(t.get('class', '')).endswith('ImageView')
                  and t['bounds'][0] > observation['width'] * .85
                  and t['bounds'][2] - t['bounds'][0] < observation['width'] * .1
                  and row['bounds'][1] <= t['center'][1] < row['bounds'][3]]
        if row.get('clickable') and len(arrows) == 1:
            return {**row, 'preferred_point': arrows[0]['center'], 'semantic_label': '优惠详情展开箭头'}
    return None


def home_search_entry(observation):
    return _unique([t for t in observation.get('targets', []) if top(t, observation) and not t.get('editable')
                    and (key(t.get('text')) in {'搜索商品', '搜索宝贝', '搜索框', '搜索栏'}
                         or 'search' in str(t.get('resource_id', '')).lower())
                    and not re.search(r'店内|相机|扫一扫|拍照|删除|历史', t.get('text', ''))], observation)


def home_search_obscured(observation):
    entry = home_search_entry(observation) if usable(observation) else None
    return bool(entry and unobscured_point(observation, entry['bounds'], entry['center']) is None)


def visual_operation(observation, page, facts):
    """PC-only common navigation from landmarks in the current screenshot."""
    platform = PLATFORMS.get(observation.get('package'))
    if (not observation.get('screenshot_path') or observation.get('input_allowed') is not True
            or not page.get('page_loaded') or not platform or page.get('platform') != platform
            or (facts.get('platform') and facts['platform'] != platform)):
        return None
    state = observation.get('native_state') or {}
    if state.get('screenReady') is False or state.get('nativeTaskOwnsDevice'):
        return None
    intent = facts.get('navigation_intent')
    def current_landmark(labels):
        found = [n for n in page.get('landmarks', []) if key(n.get('label')) in labels
                 and type(n.get('x')) is int and type(n.get('y')) is int
                 and 0 <= n['x'] < observation.get('width', 0) and 0 <= n['y'] < observation.get('height', 0)]
        return found[0] if len(found) == 1 else None

    def proposed(action):
        return {'goal_reached': False, 'requires_user': False,
                'reason': 'Current visual landmark supports one standard action; verify its result', 'action': action}

    if intent in {'CLOSE_OFFERS', 'RETURN_RESULTS'} and page_matches(page, 'OFFER_PANEL'):
        return proposed({'type': 'back', 'native_intent': 'CLOSE_PANEL', 'target_text': '返回',
                         'expected_effect': 'Return to the same product detail with the offer panel closed'})

    if any(o.get('blocking') for o in page.get('overlays', [])):
        claim = page.get('promotion_claim')
        if claim and page.get('evidence_source') == 'pc_promotional_overlay':
            return proposed({'type': 'tap', 'native_intent': 'CLAIM_PROMOTION',
                             'x': claim['x'], 'y': claim['y'], 'target_text': claim['label'],
                             'expected_effect': 'Claim this visible promotion; verify the receipt on a fresh frame'})
        if page.get('verified_free_red_packet') is True:
            claim = current_landmark({'领取免费红包'})
            if claim:
                return proposed({'type': 'tap', 'native_intent': 'CLAIM_FREE_RED_PACKET',
                                 'x': claim['x'], 'y': claim['y'], 'target_text': claim['label'],
                                 'verified_free_global_red_packet': True,
                                 'expected_effect': 'Handle the free red-packet popup; verify the result from a fresh frame'})
        closes = [n for n in page.get('landmarks', []) if re.search(r'关闭.*弹窗|弹窗.*关闭|^关闭广告$|^跳过(?:按钮)?$', n.get('label', ''))
                  and type(n.get('x')) is int and type(n.get('y')) is int
                  and 0 <= n['x'] < observation.get('width', 0) and 0 <= n['y'] < observation.get('height', 0)]
        if len(closes) == 1 and page.get('page_type') not in {'LOGIN', 'VERIFICATION'}:
            close = closes[0]
            return proposed({'type': 'tap', 'native_intent': 'CLOSE_AD', 'x': close['x'], 'y': close['y'],
                             **({'target_id': close['target_id']} if close.get('target_id') else {}),
                             'target_text': close['label'], 'expected_effect': 'Dismiss only the currently blocking promotional popup'})
        return None

    if intent == 'OPEN_CART' and not page_matches(page, 'CART') and not any(o.get('blocking') for o in page.get('overlays', [])):
        cart = current_landmark({'购物车', '购物车入口', '购物车导航'})
        if cart:
            return proposed({'type': 'tap', 'native_intent': 'OPEN_CART', 'x': cart['x'], 'y': cart['y'],
                             'target_text': cart['label'], 'expected_effect': 'Shopping cart page'})

    if intent in {'RETURN_RESULTS', 'SEARCH'} and not any(o.get('blocking') for o in page.get('overlays', [])):
        query = facts.get('search_query')
        if query and page.get('search_scope') != 'SHOP' and page.get('page_type') == 'SEARCH_INPUT':
            delivery = page.get('search_text_delivery') or {}
            delivered = delivery.get('acknowledged') and key(delivery.get('query')) == key(query)
            if key(page.get('search_query')) != key(query) and not delivered:
                return proposed({'type': 'type_text', 'native_intent': 'TYPE_SEARCH', 'text': query,
                                 'target_text': '当前搜索输入框', 'expected_effect': 'Search input field contains exact text'})
            submit = current_landmark({'搜索', '搜索按钮', '全站搜索按钮', '全局搜索按钮'})
            if submit:
                return proposed({'type': 'tap', 'native_intent': 'SUBMIT_SEARCH', 'x': submit['x'], 'y': submit['y'],
                                 'target_text': submit['label'], 'expected_effect': 'Loaded search results page'})
        if query and page_matches(page, 'HOME'):
            entry = current_landmark({'搜索框', '搜索栏', '全局搜索框', '全站搜索框', '全站搜索入口', '全局搜索入口', '搜索商品', '搜索宝贝'})
            if entry:
                return proposed({'type': 'tap', 'native_intent': 'OPEN_SEARCH', 'x': entry['x'], 'y': entry['y'],
                                 'target_text': entry['label'], 'expected_effect': 'Search input page'})
            home = current_landmark({'首页'})
            if home and ('个人中心' in page.get('description', '')
                         or any(re.search(r'我的淘宝.*(?:已选中|当前)', n.get('label', '')) for n in page.get('landmarks', []))):
                return proposed({'type': 'tap', 'native_intent': 'OPEN_HOME', 'x': home['x'], 'y': home['y'],
                                 'target_text': '首页', 'expected_effect': 'Home page with global search entry visible'})
    kind = effect = None
    if intent == 'RETURN_RESULTS' and page_matches(page, 'PRODUCT_DETAIL'):
        kind, effect = 'RETURN_RESULTS', 'Return to the previous search results page'
    if kind:
        return {'goal_reached': False, 'requires_user': False,
                'reason': 'Current visual evidence supports one standard back action; verify its result',
                'action': {'type': 'back', 'native_intent': kind, 'target_text': '返回', 'expected_effect': effect}}
    if intent != 'OPEN_OFFERS' or not page_matches(page, 'PRODUCT_DETAIL'):
        return None
    entries = [n for n in page.get('landmarks', []) if key(n.get('label')) in {'查看优惠', '优惠明细', '优惠详情'}
               and type(n.get('x')) is int and type(n.get('y')) is int
               and 0 <= n['x'] < observation.get('width', 0) and 0 <= n['y'] < observation.get('height', 0)]
    if len(entries) != 1:
        return None
    entry = entries[0]
    return {'goal_reached': False, 'requires_user': False,
            'reason': 'Unique offer entry in the current screenshot; verify its result',
            'action': {'type': 'tap', 'native_intent': 'OPEN_DISCOUNT_PANEL', 'x': entry['x'], 'y': entry['y'],
                       'target_text': entry['label'], 'expected_effect': 'Open the discount details panel'}}


def operation(observation, page, facts, context):
    if not usable(observation):
        return None
    targets = observation['targets']
    page_type = page.get('page_type')
    intent = facts.get('navigation_intent')

    def done():
        return {'goal_reached': True, 'requires_user': False, 'reason': 'Current structured evidence satisfies the local goal'}

    def action(kind, native_intent, target=None, **extra):
        previous = (context.get('navigation_feedback') or {}).get('previous_action') or {}
        if (target and kind == 'tap' and previous.get('type') == 'tap'
                and (previous.get('target_id') == target['id'] or
                     (previous.get('x'), previous.get('y')) == tuple(target['center']))):
            # The last accepted tap did not establish its effect. Let vision
            # choose a different current target instead of repeating it.
            return None
        effects = {'OPEN_SEARCH': 'search input page', 'TYPE_SEARCH': 'search input field contains exact text',
                   'SUBMIT_SEARCH': 'search results page', 'OPEN_SELECTED_CANDIDATE': 'product detail',
                   'OPEN_DISCOUNT_PANEL': 'discount details panel', 'CLOSE_PANEL': 'product detail',
                   'OPEN_CART': 'shopping cart page', 'CLOSE_AD': 'blocking popup is closed',
                   'RETURN_RESULTS': 'search results page'}
        value = {'type': kind, 'native_intent': native_intent, 'expected_effect': effects.get(native_intent, native_intent), **extra}
        if target:
            point = unobscured_point(observation, target['bounds'], target.get('preferred_point', target['center'])) if kind == 'tap' else target['center']
            if point is None:
                return None
            value.update(target_id=target['id'], target_text=target.get('text') or target.get('semantic_label', ''), x=point[0], y=point[1])
        return {'goal_reached': False, 'requires_user': False, 'action': value, 'reason': 'Unique current Android node; effect must be checked after execution'}

    def landmark_action(pattern, native_intent):
        landmarks = [n for n in page.get('landmarks', []) if re.search(pattern, n.get('label', ''))
                     and type(n.get('x')) is int and type(n.get('y')) is int
                     and 0 <= n['x'] < observation['width'] and 0 <= n['y'] < observation['height']]
        if len(landmarks) != 1 or not observation.get('screenshot_path'):
            return None
        n = landmarks[0]
        return action('tap', native_intent, x=n['x'], y=n['y'], target_text=n['label'])

    if intent == 'OPEN_OFFERS' and page_matches(page, 'OFFER_PANEL'):
        return done()
    if intent in {'CLOSE_OFFERS', 'RETURN_RESULTS'} and page_matches(page, 'OFFER_PANEL'):
        close = _unique([t for t in targets if key(t.get('text')) in {'关闭', '关闭优惠', '收起', '×', '✕'}], observation)
        return (action('tap', 'CLOSE_PANEL', close) if close else
                landmark_action(r'关闭.*优惠|优惠.*关闭', 'CLOSE_PANEL') or action('back', 'CLOSE_PANEL'))
    if any(item.get('blocking') for item in page.get('overlays', [])):
        if page.get('promotion_claim'):
            return None  # The OCR-bound claim is rechecked by the runtime.
        close = _unique([t for t in targets if key(t.get('text')) in {'关闭', '关闭广告', '跳过', '×', '✕'}], observation)
        return action('tap', 'CLOSE_AD', close) if close else None
    if page_type in {'LOGIN', 'VERIFICATION'}:
        return None
    if intent == 'RETURN_RESULTS':
        if (page_type == 'SEARCH_RESULTS' and facts.get('search_query') and key(page.get('search_query')) == key(facts.get('search_query'))
                and page.get('search_scope') not in {'SHOP', 'LOCAL_DELIVERY'}):
            return done()
        if page_matches(page, 'PRODUCT_DETAIL') or page_type == 'ACTIVITY':
            return action('back', 'RETURN_RESULTS')
        return None
    if intent == 'SEARCH':
        query = facts.get('search_query')
        if not query or page.get('search_scope') == 'SHOP':
            return None
        if (page_type == 'SEARCH_RESULTS' and page.get('search_scope') == 'GLOBAL'
                and key(page.get('search_query')) == key(query)):
            return done()
        if page_type == 'SEARCH_RESULTS':
            if key(page.get('search_query')) == key(query):
                return None  # Scope still needs vision; do not reopen a completed query.
            captions = [t for t in targets if top(t, observation) and not t.get('editable')
                        and str(t.get('resource_id', '')).endswith('/searchEdit') and t.get('text')]
            entry = _unique(captions, observation)
            if entry:
                return action('tap', 'OPEN_SEARCH', entry)
        side = context['runtime'].get('side', 'SOURCE').lower()
        url = facts.get('native_search_url')
        if url and context.get(side + '_native_search_dispatched') != url:
            return action('open_link', 'OPEN_SEARCH', url=url, platform=facts.get('platform'),
                          target_text='Open this task’s validated native global search URL')
        controls = search_input_controls(observation) if page_type == 'SEARCH_INPUT' else None
        fields = ([controls['field']] if controls else [t for t in targets if t.get('editable') and top(t, observation)
                  and ('search' in str(t.get('resource_id', '')).lower() or '搜索' in t.get('text', ''))])
        if len(fields) == 1:
            field = fields[0]
            if page.get('search_scope') != 'GLOBAL' or page_type not in {'SEARCH_INPUT', 'SEARCH_RESULTS'}:
                return None  # Ask vision for missing scope before proposing input.
            if key(field.get('value') or field.get('text')) != key(query):
                if page_type == 'SEARCH_RESULTS':
                    return action('tap', 'OPEN_SEARCH', field)
                return action('type_text', 'TYPE_SEARCH', field, text=query)
            submit = controls['submit'] if controls else _unique([t for t in targets if top(t, observation) and key(t.get('text')) == '搜索' and not t.get('editable')], observation)
            return action('tap', 'SUBMIT_SEARCH', submit) if submit else None
        entry = home_search_entry(observation)
        return action('tap', 'OPEN_SEARCH', entry) if entry else None
    if intent == 'OPEN_SELECTED':
        selected = facts.get('chosen_candidate') or facts.get('selected_candidate') or facts.get('candidate') or {}
        title, shop = key(selected.get('title')), key(selected.get('shop'))
        if page_matches(page, 'PRODUCT_DETAIL'):
            return done()
        if page_type != 'SEARCH_RESULTS' or len(title) < 5 or not shop:
            return None
        match = candidate_target(observation, selected)
        if match and not match.get('text'):
            match = {**match, 'semantic_label': selected.get('title', '')}
        return action('tap', 'OPEN_SELECTED_CANDIDATE', match) if match else None
    if intent == 'OPEN_OFFERS':
        if page_type == 'OFFER_PANEL':
            return done()
        if page_type != 'PRODUCT_DETAIL':
            return None
        entry = offer_entry_target(observation)
        if entry:
            return action('tap', 'OPEN_DISCOUNT_PANEL', entry)
        candidates = [t for t in targets if re.search(r'优惠明细|优惠详情|优惠管理|查看优惠|官方立减|国家贴息', t.get('text', ''))
                      and not HAZARD.search(t.get('text', '')) and t['bounds'][3] - t['bounds'][1] < observation['height'] * .2]
        match = _unique(candidates, observation)
        return action('tap', 'OPEN_DISCOUNT_PANEL', match) if match else landmark_action(r'查看优惠|优惠.*(?:入口|箭头)', 'OPEN_DISCOUNT_PANEL')
    if intent == 'CLOSE_OFFERS':
        if page_matches(page, 'PRODUCT_DETAIL'):
            return done()
        if page_type != 'OFFER_PANEL':
            return None
        close = _unique([t for t in targets if key(t.get('text')) in {'关闭', '关闭优惠', '收起', '×', '✕'}], observation)
        return action('tap', 'CLOSE_PANEL', close) if close else action('back', 'CLOSE_PANEL')
    if intent == 'OPEN_CART':
        if page_type == 'CART':
            return done()
        match = _unique([t for t in targets if key(t.get('text')) in {'购物车', '打开我的购物车'}], observation)
        return action('tap', 'OPEN_CART', match) if match else None
    return None


def model_evidence(observation):
    """The full native snapshot remains in the local evidence file, outside prompts."""
    fields = ('observation_id', 'captured_at_ms', 'width', 'height', 'package', 'surface',
              'screenshot_url', 'state_url', 'input_allowed', 'visual_status', 'evidence_source')
    result = {k: observation[k] for k in fields if k in observation}
    state = observation.get('native_state') or {}
    if state:
        result['page_state'] = {k: state.get(k) for k in ('observerEpoch', 'stateVersion', 'eventSequence', 'signature', 'stable', 'truncated')}
    all_targets = observation.get('targets') or []
    selected = sorted(all_targets, key=lambda t: (not t.get('editable'), not t.get('clickable')))[:80]
    result['targets'] = [{k: v for k, v in t.items() if k != 'native_target'} for t in selected]
    result['targets_truncated'] = len(selected) < len(all_targets)
    return result
