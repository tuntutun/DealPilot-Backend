"""Offer terms: rule checks applied after a model has read the offer panel.

The design follows two open-source projects; no code is copied from either:
- PriceLens (MIT, (c) 2026 Mo, https://github.com/wuliao00/PriceLens): every number in an
  offer sentence plays one role (discount, threshold, final, list or drop); a number whose
  role cannot be told is left empty instead of being treated as a discount; state words
  have a priority (sold out / expired > applied / claimed > member / region > claimable);
  offers with a different scope are never merged.
- Q-calculator (Apache-2.0, (c) 2022 CyrilFeng, https://github.com/CyrilFeng/Q-calculator):
  offers belong to a stacking group (shared or exclusive).

All functions are pure: no device, model or store access. They never compute a difference
between platforms and never subtract an unrealized offer from an observed cart total.
"""
import re

KINDS = ('SHOP_COUPON', 'PLATFORM_COUPON', 'STORE_THRESHOLD', 'CROSS_STORE_THRESHOLD',
         'DIRECT_DISCOUNT', 'PERCENT_DISCOUNT', 'SUBSIDY', 'RED_PACKET', 'COINS', 'MEMBER',
         'PAYMENT', 'TRADE_IN', 'GIFT', 'SHIPPING', 'OTHER')
SCOPES = ('ITEM', 'SHOP', 'CROSS_SHOP', 'CATEGORY', 'PLATFORM', 'MEMBER', 'UNKNOWN')
STATES = ('AUTO_APPLIED', 'CLAIMED', 'CLAIMABLE', 'MEMBER_ONLY', 'REGION_LIMITED',
          'EXPIRED', 'SOLD_OUT', 'UNKNOWN')
STACKING = ('STACKABLE', 'EXCLUSIVE', 'UNKNOWN')
APPLIED = ('APPLIED', 'CONDITIONAL', 'UNKNOWN')

# Kinds whose saving depends on payment, trade-in or a subsidy check at checkout. The
# program never treats them as realized, whatever the model says.
ALWAYS_CONDITIONAL_KINDS = frozenset(('PAYMENT', 'TRADE_IN', 'SUBSIDY'))
CONDITIONAL_STATES = frozenset(('CLAIMABLE', 'MEMBER_ONLY', 'REGION_LIMITED'))
UNAVAILABLE_STATES = frozenset(('EXPIRED', 'SOLD_OUT'))

# ---------------------------------------------------------------- text and numbers

_FULL_WIDTH = {ord(c): ord(c) - 0xFEE0 for c in '０１２３４５６７８９．，：％'}
_FULL_WIDTH.update({ord('￥'): ord('¥'), 0x3000: ord(' '), 0x200B: None, 0x200C: None,
                    0x200D: None, 0xFEFF: None})


def normalize_text(text):
    return str(text or '').translate(_FULL_WIDTH).strip()


_NUMBER = re.compile(r'(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)')
_SEPARATORS = '，,。；;|/、（）()【】[]!！?？\n'
_WINDOW = 8

# Role keywords looked up before a number. The keyword that ends closest to the number
# wins; on a tie the longer keyword wins ("直降" beats "降", "领后价" beats "领后").
_PREFIX_ROLES = (
    ('GAP', ('再买', '还差', '再凑', '差')),
    ('THRESHOLD', ('每满', '满', '门槛', '满额')),
    ('FINAL', ('券后价', '券后', '领后价', '到手价', '到手', '实付', '实付低至', '预估', '折后',
               '补贴后', '国补后', '低至', '入会到手价', '活动到手价')),
    ('LIST', ('原价', '划线价', '日常价', '标价', '吊牌价', '售价', '活动价', '京东价', '降价前售价',
              '价格', '秒杀价')),
    ('DROP', ('降幅', '降价', '比原价', '便宜', '跌', '低于上次')),
    ('DISCOUNT', ('减', '立减', '直降', '立省', '省', '可减', '再减', '抵扣', '抵', '补贴', '国补',
                  '礼金', '红包', '券', '优惠', '至高减', '最高减', '已减', '返现', '减免')),
)
_SUFFIX_FINAL = ('到手价', '领后价', '券后价', '入会到手价')
_NON_MONEY_UNITS = ('京豆', '金币', '淘金币', '积分', '期', '件', '个', '天', '小时', 'GB', 'G', 'TB',
                    '万', 'mAh', 'W', '寸', '英寸', 'ml', 'kg', '支', '瓶', '袋')


def _prefix(text, start):
    window = text[max(0, start - _WINDOW):start]
    for index in range(len(window) - 1, -1, -1):
        if window[index] in _SEPARATORS:
            window = window[index + 1:]
            break
    return window.replace('¥', '').replace(' ', '')


def _prefix_role(prefix):
    best = None  # (end, length, role)
    for role, words in _PREFIX_ROLES:
        for word in words:
            end = prefix.rfind(word)
            if end < 0:
                continue
            key = (end + len(word), len(word), role)
            if best is None or key[:2] > best[:2]:
                best = key
    return best[2] if best else None


def parse_amounts(text):
    """Return the numbers of one offer sentence with their role.

    Each item is ``{'role', 'value', 'start'}``. Money roles carry minor units (fen);
    ``RATE`` carries a percentage off (8.5折 -> 15, 15% -> 15). Numbers whose unit is not
    money (京豆, 期, GB ...) are dropped. A number whose role cannot be told is returned with
    role ``None`` and must not be used as a discount.
    """
    text = normalize_text(text)
    found = []
    for match in _NUMBER.finditer(text):
        raw, start, end = match.group(1), match.start(1), match.end(1)
        if start and text[start - 1].isascii() and text[start - 1].isalpha():
            continue  # model numbers such as X8 or RC100
        value = float(raw.replace(',', ''))
        tail = text[end:end + 6].lstrip(' ')
        rate_role = _prefix_role(_prefix(text, start)) if tail.startswith(('折', '%')) else None
        if tail.startswith('折'):
            if 0 < value < 10 and rate_role != 'DROP':
                found.append({'role': 'RATE', 'value': int(round(100 - value * 10)), 'start': start})
            continue
        if tail.startswith('%'):
            if 0 < value < 100 and rate_role != 'DROP':
                found.append({'role': 'RATE', 'value': int(round(value)), 'start': start})
            continue
        if not tail.startswith(('元', '块')) and tail.startswith(_NON_MONEY_UNITS):
            continue
        minor = int(round(value * 100))
        role = _prefix_role(_prefix(text, start))
        if role is None and tail.startswith(('元券', '券', '元无门槛', '无门槛')):
            role = 'DISCOUNT'
        if role is None:
            after = text[end:end + 10].lstrip('元，, ')
            if any(word in after[:7] for word in _SUFFIX_FINAL):
                role = 'FINAL'
        found.append({'role': role, 'value': minor, 'start': start})
    if '无门槛' in text:
        found.append({'role': 'THRESHOLD', 'value': 0, 'start': text.index('无门槛')})
    return found


# ---------------------------------------------------------------- words

# Checked in this order; the first hit wins. "已领完" is sold out, not claimed.
_STATE_WORDS = (
    ('SOLD_OUT', ('已抢光', '已抢完', '已领完', '抢光了', '已售罄', '已兑完', '库存不足')),
    ('EXPIRED', ('已过期', '已失效', '已结束', '活动结束')),
    ('AUTO_APPLIED', ('已享', '已减', '已优惠', '已使用', '已抵扣', '已省', '自动使用', '已用')),
    ('CLAIMED', ('已领取', '已领', '已获得', '已拥有')),
    ('MEMBER_ONLY', ('会员专享', '会员价', 'PLUS专享', 'PLUS会员', '88VIP', '开通会员', '入会', '会员')),
    ('REGION_LIMITED', ('限地区', '部分地区', '当前地区不可', '仅限本地', '限本地', '指定地区')),
    ('CLAIMABLE', ('立即领', '点击领', '去领', '领取', '领券', '可领', '领后')),
)

# Checked in this order; the first hit wins.
_KIND_WORDS = (
    ('TRADE_IN', ('以旧换新', '旧机', '回收')),
    ('SUBSIDY', ('国家补贴', '国补', '政府补贴', '政府消费补贴', '消费券补贴')),
    ('PAYMENT', ('支付', '白条', '花呗', '银行卡', '信用卡', '云闪付', '分期免息', '免息')),
    ('MEMBER', ('PLUS', '88VIP', '会员')),
    ('CROSS_STORE_THRESHOLD', ('跨店满减', '跨店', '购物津贴', '品类满减')),
    ('PLATFORM_COUPON', ('平台券', '品类券', '全品券', '东券', '京券', '天猫券', '淘宝券', '购物券',
                         '超市卡', '平台优惠券')),
    ('STORE_THRESHOLD', ('店铺满减', '满件', '店铺满')),
    ('SHOP_COUPON', ('店铺券', '店铺优惠券', '店铺红包券', '商家券')),
    ('RED_PACKET', ('红包', '礼金')),
    ('COINS', ('京豆', '淘金币', '金币', '积分')),
    # A coupon whose scope the text does not name stays OTHER rather than becoming a direct discount.
    ('OTHER', ('立减券', '无门槛券', '优惠券')),
    ('DIRECT_DISCOUNT', ('直降', '立减', '单品优惠', '限时优惠', '百亿补贴', '官方补贴', '超级补贴',
                         '限时补贴')),
    ('PERCENT_DISCOUNT', ('折',)),
    ('GIFT', ('满赠', '赠品', '赠送', '买赠', '换购')),
    ('SHIPPING', ('包邮', '运费')),
)
_KIND_SCOPE = {'SHOP_COUPON': 'SHOP', 'STORE_THRESHOLD': 'SHOP', 'CROSS_STORE_THRESHOLD': 'CROSS_SHOP',
               'PLATFORM_COUPON': 'PLATFORM', 'MEMBER': 'MEMBER', 'DIRECT_DISCOUNT': 'ITEM'}
_STACKING_WORDS = (('EXCLUSIVE', ('不可叠加', '不与', '不同享', '不叠加', '互斥', '二选一')),
                   ('STACKABLE', ('可叠加', '叠加', '同享', '可同时使用')))


def _first(words_table, text, default):
    upper = text.upper()
    for value, words in words_table:
        if any(word.upper() in upper for word in words):
            return value
    return default


def state_of(text):
    return _first(_STATE_WORDS, normalize_text(text), 'UNKNOWN')


def kind_of(text):
    return _first(_KIND_WORDS, normalize_text(text), 'OTHER')


def stacking_of(text):
    return _first(_STACKING_WORDS, normalize_text(text), 'UNKNOWN')


# ---------------------------------------------------------------- review

_STATE_RANK = {state: rank for rank, (state, _) in enumerate(_STATE_WORDS)}
_SILENT = frozenset(('AMOUNT_FROM_TEXT', 'THRESHOLD_FROM_TEXT'))

MESSAGES = {
    'AMOUNT_ROLE_CONFLICT': '模型给的优惠金额在原文中是门槛、到手价、标价或降幅，已清空待核实',
    'AMOUNT_TEXT_MISMATCH': '模型给的优惠金额与原文中的减免金额不一致',
    'AMOUNT_FROM_TEXT': '优惠金额由原文补出',
    'THRESHOLD_FROM_TEXT': '使用门槛由原文补出',
    'THRESHOLD_TEXT_MISMATCH': '模型给的使用门槛与原文不一致',
    'THRESHOLD_SWAPPED': '减免金额大于使用门槛，门槛与金额可能读反',
    'STATE_FROM_TEXT': '优惠状态按原文状态词修正',
    'OFFER_UNAVAILABLE': '原文显示已抢完或已过期，不能视为已生效',
    'CONDITION_NOT_PROVEN': '该优惠需领取、会员、地区、支付、以旧换新或补贴核验，改记为条件优惠',
    'DUPLICATE_MERGED': '同一优惠重复出现，已合并',
    'APPLIED_AMOUNT_ABOVE_TOTAL': '已生效优惠金额超过购物车合计，金额可能读错',
    'THRESHOLD_NOT_MET_BY_TARGET': '仅目标商品无法达到该优惠门槛，改记为条件优惠',
    'CART_CONDITION_NOT_IN_OFFERS': '购物车价格带有条件说明，但详情优惠中没有对应记录',
}


def _int_or_none(value):
    return value if type(value) is int else None


def _choice(value, allowed, default):
    return value if value in allowed else default


def _offer_text(raw):
    text = raw.get('source_text')
    if text:
        return normalize_text(text)
    return normalize_text(' '.join(str(raw.get(key) or '') for key in ('label', 'type', 'condition')))


def normalize_offer(raw):
    """Normalize one offer. Returns ``(offer, codes)``; the input dict is not changed.

    Accepts both the current schema and older records that only carry
    label/type/amount_minor/condition/applied/evidence_ref.
    """
    raw = raw if isinstance(raw, dict) else {'label': str(raw)}
    offer = dict(raw)
    codes = []
    text = _offer_text(raw)
    offer['source_text'] = text
    by_role = {}
    for item in parse_amounts(text):
        by_role.setdefault(item['role'], []).append(item['value'])
    discounts = set(by_role.get('DISCOUNT', []))
    other_money = set(by_role.get('THRESHOLD', []) + by_role.get('FINAL', []) + by_role.get('LIST', [])
                      + by_role.get('DROP', []) + by_role.get('GAP', []))

    amount = _int_or_none(raw.get('amount_minor'))
    if amount is not None and amount in other_money and amount not in discounts:
        offer['amount_minor_model'] = amount
        amount = None
        codes.append('AMOUNT_ROLE_CONFLICT')
    elif amount is not None and discounts and amount not in discounts:
        codes.append('AMOUNT_TEXT_MISMATCH')
    elif amount is None and len(discounts) == 1:
        amount = next(iter(discounts))
        codes.append('AMOUNT_FROM_TEXT')
    offer['amount_minor'] = amount

    thresholds = set(by_role.get('THRESHOLD', []))
    threshold = _int_or_none(raw.get('threshold_minor'))
    if threshold is None and len(thresholds) == 1:
        threshold = next(iter(thresholds))
        codes.append('THRESHOLD_FROM_TEXT')
    elif threshold is not None and thresholds and threshold not in thresholds:
        codes.append('THRESHOLD_TEXT_MISMATCH')
    offer['threshold_minor'] = threshold
    if threshold and amount and amount > threshold:
        codes.append('THRESHOLD_SWAPPED')

    rates = set(by_role.get('RATE', []))
    rate = _int_or_none(raw.get('percent_off'))
    if rate is None and len(rates) == 1:
        rate = next(iter(rates))
    offer['percent_off'] = rate

    kind = _choice(raw.get('kind'), KINDS, 'OTHER')
    if kind == 'OTHER':
        kind = kind_of(text)
    offer['kind'] = kind

    scope = _choice(raw.get('scope'), SCOPES, 'UNKNOWN')
    offer['scope'] = _KIND_SCOPE.get(kind, scope) if scope == 'UNKNOWN' else scope

    model_state = _choice(raw.get('state'), STATES, 'UNKNOWN')
    text_state = state_of(text)
    state = model_state
    if text_state != 'UNKNOWN' and (model_state == 'UNKNOWN'
                                    or _STATE_RANK[text_state] < _STATE_RANK[model_state]):
        state = text_state
        if model_state != 'UNKNOWN':
            codes.append('STATE_FROM_TEXT')
    offer['state'] = state

    stacking = _choice(raw.get('stacking'), STACKING, 'UNKNOWN')
    offer['stacking'] = stacking if stacking != 'UNKNOWN' else stacking_of(text)

    offer['available'] = (False if state in UNAVAILABLE_STATES
                          else True if state in ('AUTO_APPLIED', 'CLAIMED') else None)
    applied = _choice(raw.get('applied'), APPLIED, 'UNKNOWN')
    if applied == 'APPLIED' and state in UNAVAILABLE_STATES:
        applied = 'UNKNOWN'
        codes.append('OFFER_UNAVAILABLE')
    elif applied == 'APPLIED' and (kind in ALWAYS_CONDITIONAL_KINDS or state in CONDITIONAL_STATES):
        applied = 'CONDITIONAL'
        codes.append('CONDITION_NOT_PROVEN')
    offer['applied'] = applied
    for key, default in (('label', text[:40]), ('type', kind), ('condition', ''), ('evidence_ref', '')):
        if offer.get(key) is None:
            offer[key] = default
    return offer, codes


def parse_cart_note(note):
    """Structure one cart threshold note such as "再买23.5元可减20" (information only)."""
    text = normalize_text(note)
    amounts = parse_amounts(text)

    def pick(role):
        return next((item['value'] for item in amounts if item['role'] == role), None)

    return {'text': text, 'gap_minor': pick('GAP'), 'threshold_minor': pick('THRESHOLD'),
            'discount_minor': pick('DISCOUNT'),
            'reached': bool(re.search(r'已满|已达|已享|已减', text)) and pick('GAP') is None}


_CART_CONDITION_WORDS = (
    (('SUBSIDY',), ('国补', '国家补贴', '政府补贴')),
    (('PAYMENT',), ('支付', '白条', '花呗', '银行')),
    (('TRADE_IN',), ('以旧换新',)),
    (('MEMBER',), ('PLUS', '88VIP', '会员')),
    (('SHOP_COUPON', 'PLATFORM_COUPON', 'RED_PACKET'), ('券后', '领券', '领后', '用券')),
)


def _issue(code, index, suffix=''):
    return {'code': code, 'offer_index': index, 'message': MESSAGES[code] + suffix}


def review_offers(promotion_data, quote=None, extra_cart_notes=None):
    """Normalize the recorded offers of one side and check them against its cart quote.

    ``promotion_data`` is the ``data`` part of a promotion / READ_OFFERS answer. ``quote`` is
    the side's actual cart quote (``total_minor``, ``total_text``, ``price_label``,
    ``condition_flags``). The observed cart total is never changed.
    """
    data = promotion_data if isinstance(promotion_data, dict) else {}
    offers, issues, seen = [], [], {}
    for raw in data.get('offers') or []:
        offer, codes = normalize_offer(raw)
        key = (offer['kind'], offer['amount_minor'], offer['threshold_minor'], offer['percent_off'],
               offer['scope'], offer['state'])
        if offer['amount_minor'] is not None and key in seen:
            issues.append(_issue('DUPLICATE_MERGED', seen[key]))
            continue
        index = len(offers)
        seen[key] = index
        offer['checks'] = codes
        offers.append(offer)
        issues.extend(_issue(code, index) for code in codes if code not in _SILENT)

    notes = [str(n) for n in list(data.get('cart_threshold_notes') or []) + list(extra_cart_notes or []) if n]
    cart_notes = [parse_cart_note(note) for note in dict.fromkeys(notes)]

    quote = quote if isinstance(quote, dict) else {}
    total = _int_or_none(quote.get('total_minor'))
    if total is not None and total >= 0:
        applied_sum = sum(o['amount_minor'] for o in offers if o['applied'] == 'APPLIED' and o['amount_minor'])
        for index, offer in enumerate(offers):
            if offer['applied'] != 'APPLIED':
                continue
            if offer['amount_minor'] and offer['amount_minor'] > total:
                offer['checks'].append('APPLIED_AMOUNT_ABOVE_TOTAL')
                issues.append(_issue('APPLIED_AMOUNT_ABOVE_TOTAL', index))
            if offer['threshold_minor'] and offer['threshold_minor'] > total + applied_sum:
                offer['applied'] = 'CONDITIONAL'
                offer['checks'].append('THRESHOLD_NOT_MET_BY_TARGET')
                issues.append(_issue('THRESHOLD_NOT_MET_BY_TARGET', index))
    parts = [quote.get('total_text'), quote.get('price_label')] + list(quote.get('condition_flags') or [])
    cart_text = normalize_text(' '.join(str(item) for item in parts if item)).upper()
    recorded = {offer['kind'] for offer in offers}
    recorded_claim = any(offer['state'] in ('CLAIMABLE', 'CLAIMED') for offer in offers)
    for kinds, words in _CART_CONDITION_WORDS:
        hit = next((word for word in words if word.upper() in cart_text), None)
        if hit and not (recorded & set(kinds)) and not (kinds[0] == 'SHOP_COUPON' and recorded_claim):
            issues.append(_issue('CART_CONDITION_NOT_IN_OFFERS', None, '（%s）' % hit))

    counts = {state: sum(1 for o in offers if o['applied'] == state) for state in APPLIED}
    return {'status': 'ATTENTION' if issues else 'OK', 'offers': offers, 'cart_notes': cart_notes,
            'issues': issues, 'counts': counts}
