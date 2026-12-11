"""Conservative presentation identity for already admitted offer evidence.

This module never verifies a candidate, computes savings or promotes application
state. A summary joins a detail only when it has one compatible interpretation.
"""
import copy
import hashlib
import json
import re
import unicodedata
from .offers import parse_amounts
from .benefit_semantics import reward_text, EARNED


def canonical(value):
    text = unicodedata.normalize('NFKC', str(value or '')).replace('鋪', '铺')
    # Decimal/date boundaries carry meaning: 1.5 must not equal 15, nor
    # 2026.1.23 equal 2026.12.3. Ordinary prose punctuation may vary.
    separators = {'.':'dot', ',':'comma', ':':'colon', '/':'slash', '-':'dash'}
    text = re.sub(r'(?<=\d)([.,:/-])(?=\d)', lambda match: separators[match[1]], text)
    return re.sub(r'[^\w%]+', '', text).casefold()


def _refs(row):
    return sorted({ref for ref in [row.get('evidence_ref'), *(row.get('evidence_refs') or [])]
                   if isinstance(ref, str) and ref})


def _parts(row):
    values = []
    for source in [row, *(row.get('source_variants') or [])]:
        if isinstance(source, dict):
            values += list(source.get('source_fragments') or [])
            values += [source.get('condition'), source.get('source_text') or source.get('text')]
    return [part.strip() for value in values if isinstance(value, str)
            for part in re.split(r'[；;。\n]', value.replace('鋪', '铺')) if part.strip()]


_NUMBER = r'\d+(?:[.,]\d+)*'
_MONEY = re.compile(r'(?:[¥￥]\s*' + _NUMBER + r'|(?:每满|满)' + _NUMBER +
                    r'(?:元)?(?:可用|减' + _NUMBER + r'(?:元)?)?|(?:立减|减|优惠)' + _NUMBER + r'元?)')
_COUPON = re.compile(r'(?:店铺|平台|会员|品类|全品类|支付|白条|新人)?(?:优惠券|券)|店铺优惠|以下优惠')
_STATUS = re.compile(r'^(?:已[享亨]优惠|已领取|已领|领取|立即领取|领券|可领取|去领取|已使用|已抵扣)$')
_REWARD = re.compile(r'(?:最高(?:可)?返|预计(?:可)?(?:得)?|预估(?:可)?(?:得)?|可返|返还|返|奖励|赠送|获赠|可得|获得)\s*'
                     + _NUMBER + r'\s*(?:天猫积分|积分|京豆|淘金币)')


def _restrictions(row):
    """Retain substantive qualifications; ignore a coupon's amount/name chrome."""
    result = set()
    for part in _parts(row):
        if _STATUS.fullmatch(part):
            continue
        part = _MONEY.sub('', part)
        if row.get('benefit_type') == 'points':
            part = _REWARD.sub('', part)
        part = _COUPON.sub('', part)
        part = re.sub(r'已[享亨]优惠|已领取|立即领取|领取', '', part)
        part = part.replace('不可叠加使用', '不可叠加').replace('不得叠加使用', '不可叠加')
        part = re.sub(r'^[\s,，:：()（）]+|[\s,，:：()（）]+$', '', part)
        if canonical(part):
            result.add(canonical(part))
    # Full text commonly repeats the same fragments in one line.
    return {part for part in result if not any(part != other and part in other for other in result)}


def _compatible_text(left, right):
    a, b = _restrictions(left), _restrictions(right)
    if not a or not b:
        return True
    # Word order / punctuation may differ between summary and expanded detail.
    def contained(part, other):
        return part in other and not any(prefix + part in other for prefix in ('不', '未', '非'))
    return (all(any(contained(part, other) for other in b) for part in a) or
            all(any(contained(part, other) for other in a) for part in b))


def _same_visible_coupon_with_scope_disagreement(left, right):
    """A model's ITEM/SHOP disagreement cannot duplicate a fully identical card.

    Require the visible section, coupon label, amount, threshold, expiry and
    qualifications to agree. Neither scope wins; both are retained as uncertain.
    """
    if ({left.get('scope'), right.get('scope')} != {'ITEM', 'SHOP'}
            or left.get('kind') != 'SHOP_COUPON' or right.get('kind') != 'SHOP_COUPON'
            or left.get('verification') != 'image_verified' or right.get('verification') != 'image_verified'):
        return False
    if any(left.get(k) is None or left.get(k) != right.get(k) for k in ('amount_minor', 'threshold_minor')):
        return False
    if not left.get('label') or canonical(left['label']) != canonical(right.get('label')):
        return False
    for row in (left, right):
        text = str(row.get('source_text') or row.get('text') or '')
        if (not row.get('source_fragments') or not row.get('condition')
                or not re.search(r'店[铺鋪]优惠', text) or not re.search(r'限领\d+张', text)
                or not re.search(r'有效期至\d', text)):
            return False
    a, b = _restrictions(left), _restrictions(right)
    return bool(a and a == b)


def _member_card_terms(row):
    """Full same-card terms, excluding only the section heading and button chrome."""
    if (row.get('kind') != 'SHOP_COUPON' or row.get('state') != 'MEMBER_ONLY'
            or row.get('verification') != 'image_verified' or row.get('scope') != 'SHOP'
            or not row.get('condition') or not row.get('source_fragments')):
        return None
    parts = _parts(row) + [part for variant in row.get('source_variants') or [] for part in _parts(variant)]
    # Read the actual card name, not the model's varying label/type.
    names = {canonical(part) for part in parts
             if re.fullmatch(r'会员店铺优惠[專专]?券[（(]限领\d+张[）)]', part)}
    if len(names) != 1 or not any(re.fullmatch(r'入会后可[享亨]', part) for part in parts):
        return None
    terms = set()
    for part in parts:
        if (_STATUS.fullmatch(part) or part == '入会'
                or re.fullmatch(r'店铺优惠(?:以下|此处)优惠(?:不可|不能|不支持)叠加使用', part)):
            continue
        terms.add(canonical(part))
    return names, terms


def _same_visible_member_card(left, right):
    """Two readings of one overlapping saved card may have different model names."""
    a, b = _member_card_terms(left), _member_card_terms(right)
    if a is None or a != b or not left.get('evidence_ref') or left.get('evidence_ref') != right.get('evidence_ref'):
        return False
    for key in ('platform', 'product', 'shop', 'scope', 'offer_id', 'benefit_type', 'amount_minor', 'threshold_minor', 'percent_off'):
        if left.get(key) != right.get(key):
            return False
    if any(type(left.get(key)) is not int or left[key] < 0 for key in ('amount_minor', 'threshold_minor')):
        return False
    for key in ('stacking', 'available'):
        x, y = left.get(key), right.get(key)
        if x not in (None, '', 'UNKNOWN') and y not in (None, '', 'UNKNOWN') and x != y:
            return False
    boxes = [row.get('evidence_bounds') for row in (left, right)]
    if any((row.get('coordinate_space') or 'pixels') != 'pixels' for row in (left, right)):
        return False
    if any(not isinstance(box, list) or len(box) != 4 or not all(type(v) is int for v in box)
           or not (0 <= box[0] < box[2] and 0 <= box[1] < box[3]) for box in boxes):
        return False
    x, y = boxes
    overlap = max(0, min(x[2], y[2])-max(x[0], y[0])) * max(0, min(x[3], y[3])-max(x[1], y[1]))
    return overlap >= .5 * max((x[2]-x[0])*(x[3]-x[1]), (y[2]-y[0])*(y[3]-y[1]))


def _direct_terms(row):
    """Named direct-discount cards, with complete qualifications kept as a set."""
    if (row.get('kind') != 'DIRECT_DISCOUNT' or row.get('verification') != 'image_verified'
            or not _refs(row) or type(row.get('amount_minor')) is not int or row['amount_minor'] <= 0):
        return None
    def normalized(value):
        return str(value or '').replace('級', '级').replace('檻', '槛').replace('已亨优惠', '已享优惠')
    source = normalized(row.get('source_text') or row.get('text'))
    names = set(re.findall(r'超级立减\d+(?:\.\d+)?元|立减优惠', source))
    if len(names) != 1:
        return None
    name = next(iter(names))
    if name.startswith('超级立减'):
        amounts = parse_amounts(name)
        if not amounts or any(item['value'] != row['amount_minor'] for item in amounts):
            return False
    terms = set()
    # Do not split a decimal or thousands separator into a different amount.
    values = _parts(row)
    for value in values:
        for part in re.split(r'[；;。\n]|(?<!\d)[，,]|[，,](?!\d)', normalized(value)):
            part = part.strip()
            if (not part or part == name or _STATUS.fullmatch(part)
                    or re.fullmatch(r'(?:展开|开)?已享优惠详情(?:[Aa^↑∧])?', part)):
                continue
            if re.fullmatch(r'[¥￥]\s*\d+(?:[.,]\d+)*', part):
                amounts = parse_amounts(part)
                if not amounts or any(item['value'] != row['amount_minor'] for item in amounts):
                    return False
                continue
            terms.add(canonical(part))
    return canonical(name), frozenset(terms)


def _semantic_values(row, key, nested=None):
    values = set()
    for source in [row, *(row.get('source_variants') or [])]:
        if not isinstance(source, dict):
            continue
        source = (source.get(nested) or {}) if nested else source
        value = source.get(key)
        if isinstance(value, (str, int, float, bool)) and value not in ('', 'UNKNOWN'):
            values.add(value)
    return values


def _same_direct_card(left, right):
    a, b = _direct_terms(left), _direct_terms(right)
    if a is False or b is False:
        return False
    if a is None or b is None:
        return None
    if not left.get('platform') or not left.get('product') or not right.get('platform') or not right.get('product'):
        return None
    for key in ('platform', 'product', 'shop', 'scope', 'offer_id', 'benefit_type', 'amount_minor', 'percent_off'):
        if left.get(key) != right.get(key):
            return False
    for key in ('threshold_minor', 'stacking', 'available'):
        x, y = left.get(key), right.get(key)
        if x not in (None, '', 'UNKNOWN') and y not in (None, '', 'UNKNOWN') and x != y:
            return False
    if (left.get('available') is False) != (right.get('available') is False):
        return False
    if ({left.get('state'), right.get('state')} & {'EXPIRED', 'SOLD_OUT', 'MEMBER_ONLY'}
            and left.get('state') != right.get('state')):
        return False
    for key in ('amount_minor', 'threshold_minor', 'percent_off', 'available', 'stacking'):
        x, y = _semantic_values(left, key), _semantic_values(right, key)
        if len(x) > 1 or len(y) > 1 or x and y and x != y:
            return False
        if key == 'available' and (False in x) != (False in y):
            return False
    restricted = {'EXPIRED', 'SOLD_OUT', 'MEMBER_ONLY'}
    if _semantic_values(left, 'state') & restricted != _semantic_values(right, 'state') & restricted:
        return False
    if a[0] != b[0]:
        return False
    # An actual full card cannot absorb another full card with extra conditions.
    # A name-only summary joins only one compatible group in deduplicate_offers.
    return a[1] == b[1] or not a[1] or not b[1]


def _same_tmall_reward(left, right):
    a, b = left.get('reward') or {}, right.get('reward') or {}
    if not (left.get('benefit_type') == right.get('benefit_type') == 'points'
            and a.get('program') == b.get('program') == '天猫积分'):
        return None
    if any(row.get('benefit_type') != 'points' or row.get('verification') != 'image_verified'
           or not _refs(row) for row in (left, right)):
        return False
    for key in ('platform', 'product', 'shop', 'offer_id', 'available', 'stacking', 'state'):
        if left.get(key) != right.get(key):
            return False
    for key in ('available', 'stacking', 'state'):
        if _semantic_values(left, key) != _semantic_values(right, key):
            return False
    if not left.get('platform') or not left.get('product'):
        return False
    for row in (left, right):
        scopes = set(row.get('scope_variants') or [row.get('scope')])
        if not scopes or not scopes <= {'ITEM', 'PLATFORM'}:
            return False
    if a.get('program') != '天猫积分' or a.get('quantity') is None:
        return False
    if any(a.get(key) != b.get(key) for key in ('program', 'quantity', 'unit', 'quantity_basis', 'direction', 'status',
                                               'expiry_text', 'redemption_text')):
        return False
    if any(_semantic_values(left, key, 'reward') != _semantic_values(right, key, 'reward') for key in
           ('program', 'quantity', 'unit', 'quantity_basis', 'direction', 'status', 'expiry_text', 'redemption_text')):
        return False
    texts = [canonical(reward_text(row.get('source_text') or row.get('text'))) for row in (left, right)]
    if not texts[0] or texts[0] != texts[1]:
        return False
    # A separate qualification cannot disappear behind an identical main line.
    if not all(canonical(reward_text(row.get('condition'))) in source
               for row, source in zip((left, right), texts)):
        return False
    extras = [{canonical(reward_text(part)) for part in _parts(row)
               if canonical(reward_text(part)) not in source}
              for row, source in zip((left, right), texts)]
    return extras[0] == extras[1]


def _same_offer(left, right):
    direct = _same_direct_card(left, right)
    if direct is not None:
        return direct
    tmall = _same_tmall_reward(left, right)
    if tmall is not None:
        return tmall
    if _same_visible_member_card(left, right):
        return True
    if (left.get('kind') == right.get('kind') == 'SHOP_COUPON'
            and 'MEMBER_ONLY' in (left.get('state'), right.get('state'))):
        # Identical model names cannot bypass the same-card or membership proof.
        return False
    scope_disagreement = _same_visible_coupon_with_scope_disagreement(left, right)
    for key in ('platform', 'product', 'shop', 'scope', 'offer_id', 'benefit_type'):
        a, b = left.get(key), right.get(key)
        if a not in (None, '', 'UNKNOWN') and b not in (None, '', 'UNKNOWN') and a != b:
            if key == 'scope' and scope_disagreement:
                continue
            return False
    if left.get('kind') and right.get('kind') and left['kind'] != right['kind']:
        if not (left.get('benefit_type') == right.get('benefit_type') == 'points'):
            return False
    for key in ('amount_minor', 'threshold_minor', 'percent_off'):
        a, b = left.get(key), right.get(key)
        if a is not None and b is not None and a != b:
            return False
    def thresholds(row):
        texts = _parts(row)
        values = {amount['value'] for text in texts for amount in parse_amounts(text)
                  if amount['role'] == 'THRESHOLD'}
        if row.get('threshold_minor') is not None:
            values.add(row['threshold_minor'])
        if any(re.search(r'无(?:使用)?门槛', text) for text in texts):
            values.add(0)
        return values
    left_thresholds, right_thresholds = thresholds(left), thresholds(right)
    if left_thresholds and right_thresholds and left_thresholds != right_thresholds:
        return False
    def every(row):
        text = ' '.join(_parts(row))
        return bool(re.search(r'每满\d', text)) if re.search(r'满\d', text) else None
    if every(left) is not None and every(right) is not None and every(left) != every(right):
        return False
    a, b = left.get('reward') or {}, right.get('reward') or {}
    if left.get('benefit_type') in {'points', 'coin_redemption'}:
        for key in ('quantity', 'unit', 'quantity_basis', 'direction', 'program', 'expiry_text', 'redemption_text'):
            if a.get(key) != b.get(key):
                return False
        if a.get('status') == 'credited' or b.get('status') == 'credited':
            if a.get('status') != b.get('status'):
                return False
    if not _compatible_text(left, right):
        return False
    x, y = canonical(left.get('source_text') or left.get('text')), canonical(right.get('source_text') or right.get('text'))
    if x and y and (x == y or x in y or y in x):
        return True
    if left.get('offer_id') and left.get('offer_id') == right.get('offer_id'):
        return True
    if left.get('benefit_type') == 'points' and a.get('quantity') is not None:
        return True
    # Shared amounts alone are not identity. Require the same known kind and
    # scope, plus the same coupon name/type and compatible full qualifications.
    if left.get('kind') != right.get('kind') or left.get('scope') != right.get('scope') and not scope_disagreement:
        return False
    if scope_disagreement:
        return True
    name_a = canonical(left.get('type') or left.get('label'))
    name_b = canonical(right.get('type') or right.get('label'))
    return bool(name_a and name_a == name_b and
                (left.get('amount_minor') is not None and left.get('amount_minor') == right.get('amount_minor') or
                 a.get('quantity') is not None and a.get('quantity') == b.get('quantity')))


def _jd_reward_body(value, row):
    """Compare one earned-bean clause without its redundant program heading.

    The detail strip can also contain a separate future-coupon badge. It is
    retained in source variants, but is not a qualification of the bean reward.
    No eligibility words, amounts or truncated suffixes are corrected here.
    """
    text=unicodedata.normalize('NFKC',str(value or '')).strip(' \n\t「」|')
    reward=row.get('reward') or {}
    matches=list(EARNED.finditer(text))
    for match in matches:
        basis=('up_to' if match[0].startswith('最高') else
               'estimated' if match[0].startswith(('预计','预估')) else 'stated')
        if ((int(match[1].replace(',','')),match[2],basis)!=
                (reward.get('quantity'),reward.get('unit'),reward.get('quantity_basis'))):return None
    if len(matches)==1:
        before,after=text[:matches[0].start()],text[matches[0].end():]
        if (re.fullmatch(r'可再享[:：]\s*(?:下单返\d+(?:\.\d+)?[折拆]券\s*)?',before)
                and not canonical(after)):
            text=text[matches[0].start():]
    text=re.sub(r'^(?:返京豆[；;，,\s]*)?(?:京东购物返(?:京)?豆[；;，,\s]*)?','',text,count=1)
    return canonical(EARNED.sub('reward',text))


def _jd_reward_anchor(row):
    reward=row.get('reward') or {}
    text=str(row.get('source_text') or row.get('text') or '')
    return bool(row.get('platform')=='JD' and row.get('product') and row.get('shop')
        and row.get('benefit_type')=='points' and row.get('verification')=='image_verified'
        and not row.get('checks') and _refs(row) and reward.get('program')=='京豆'
        and reward.get('unit')=='京豆' and reward.get('direction')=='earned'
        and type(reward.get('quantity')) is int and reward['quantity']>0
        and '订单完成后' in text and '以订单实际返豆为准' in text
        and _jd_reward_body(text,row))


def _jd_reward_supported_by(anchor, row):
    """A partial observation may join a complete fact, never verify another one."""
    if row.get('benefit_type')!='points' or not _refs(row):return False
    for key in ('platform','product','shop'):
        if not anchor.get(key) or anchor.get(key)!=row.get(key):return False
    for key in ('scope','offer_id'):
        a,b=anchor.get(key),row.get(key)
        if a not in (None,'','UNKNOWN') and b not in (None,'','UNKNOWN') and a!=b:return False
    for key in ('program','unit','quantity','quantity_basis','direction','status','expiry_text','redemption_text'):
        a,b=_semantic_values(anchor,key,'reward'),_semantic_values(row,key,'reward')
        if a!=b or len(a)>1:return False
    for key in ('available','stacking','state'):
        a,b=_semantic_values(anchor,key),_semantic_values(row,key)
        if len(a)>1 or len(b)>1 or a and b and a!=b:return False
        if key=='available' and (False in a)!=(False in b):return False
        if key=='state' and a & {'EXPIRED','SOLD_OUT','MEMBER_ONLY'} != b & {'EXPIRED','SOLD_OUT','MEMBER_ONLY'}:return False
    complete=_jd_reward_body(anchor.get('source_text') or anchor.get('text'),anchor)
    body=_jd_reward_body(row.get('source_text') or row.get('text'),row)
    if not complete or not body or 'reward' not in body:return False
    # Two fully read cards with different qualifications remain separate, even
    # when one card happens to contain every word from the other.
    if _jd_reward_anchor(row) and body!=complete:return False
    for part in _parts(row):
        key=_jd_reward_body(part,row)
        if key is None or key and (key not in complete or any(prefix+key in complete for prefix in ('不','未','非'))):
            return False
    return True


def _matches_group(row, group):
    anchors=[item for item in [*group,row] if _jd_reward_anchor(item)]
    if row.get('platform')=='JD' and row.get('benefit_type')=='points' and (row.get('reward') or {}).get('program')=='京豆':
        if anchors:
            anchor=max(anchors,key=_rank)
            return all(_jd_reward_supported_by(anchor,item) for item in [*group,row])
        if any(item.get('verification')=='image_observed' for item in [*group,row]):
            # Repeated identical OCR remains one observation. Different partial
            # phrases cannot make each other a complete reward without an anchor.
            text=canonical(row.get('source_text') or row.get('text'))
            return all(text==canonical(old.get('source_text') or old.get('text')) and _same_offer(row,old)
                       for old in group)
    return all(_same_offer(row,old) for old in group)


def _rank(row):
    return (row.get('verification') == 'image_verified', not bool(row.get('checks')),
            len(canonical(row.get('condition'))), len(canonical(row.get('source_text') or row.get('text'))))


def _variant(row):
    keys = ('text', 'source_text', 'condition', 'verification', 'state', 'application',
            'application_basis', 'applied_in', 'observed_at', 'evidence_ref',
            'evidence_bounds', 'coordinate_space', 'scope', 'stacking', 'available', 'eligibility', 'claim_status')
    return {**{key: copy.deepcopy(row[key]) for key in keys if key in row}, 'evidence_refs': _refs(row)}


def display(row):
    title = str(row.get('label') or row.get('type') or row.get('text') or '优惠说明').strip()
    terms = []
    for part in _parts(row):
        if _STATUS.fullmatch(part) or canonical(part) == canonical(title):
            continue
        # Keep conditions in short clauses; source paragraphs stay in evidence.
        for clause in re.split(r'(?<!\d)[，,]|[，,](?!\d)', part):
            if re.search(r'满\d|无(?:使用)?门槛|限领|限用|仅|限时|限新|不参与|不可|不能|有效|订单完成|收货后|支付后|以.*为准|需|指定|入会后|会员专享', clause):
                clause = re.sub(r'^店铺优惠(?!券)(?:以下优惠)?', '', clause.strip())
                if re.fullmatch(r'.*优惠券[（(]限(?:领|用)[^）)]+[）)]', clause):
                    clause = re.search(r'限(?:领|用)[^）)]+', clause)[0]
                if len(clause) <= 70 and canonical(clause) not in {canonical(t) for t in terms}:
                    terms.append(clause)
    # A full condition may already contain all the short source fragments.
    terms = [term for term in terms if not any(term != other and canonical(other) in canonical(term)
                                               and len(other) < len(term) for other in terms)]
    return {'title': title, 'terms': terms}


def deduplicate_offers(rows):
    groups = []
    for row in sorted(rows, key=lambda r: (_rank(r), canonical(r.get('source_text'))), reverse=True):
        matches = [group for group in groups if _matches_group(row, group)]
        if len(matches) == 1:
            matches[0].append(row)
        else:
            groups.append([row])
    result = []
    for group in groups:
        preferred = max(group, key=_rank)
        applied_direct = [item for item in group if _direct_terms(item)
                          and item.get('application_basis') in {'cart', 'detail_display'}]
        if applied_direct:
            # Preserve an existing image-backed application fact; an UNKNOWN
            # summary is not another conditional saving. Conflicts still lower it below.
            preferred = max(applied_direct, key=lambda item: (item['application_basis'] == 'cart', _rank(item)))
        row = copy.deepcopy(preferred)
        row['evidence_refs'] = sorted({ref for item in group for ref in _refs(item)})
        variants, regions = [], []
        for item in group:
            for variant in item.get('source_variants') or [_variant(item)]:
                if variant not in variants:
                    variants.append(copy.deepcopy(variant))
            for region in item.get('evidence_regions') or []:
                if region not in regions:
                    regions.append(copy.deepcopy(region))
            bounds, ref = item.get('evidence_bounds'), item.get('evidence_ref')
            if isinstance(bounds, list) and len(bounds) == 4 and ref:
                region = {'ref': ref, 'bounds': bounds, 'coordinate_space': item.get('coordinate_space') or 'pixels'}
                if region not in regions:
                    regions.append(copy.deepcopy(region))
        row.update(source_variants=variants, evidence_regions=regions)
        row['display'] = display(row)
        scopes = sorted({scope for item in group for scope in (item.get('scope_variants') or [item.get('scope')])
                         if scope and scope != 'UNKNOWN'})
        if len(scopes) > 1:
            row.update(scope='UNKNOWN', scope_variants=scopes, scope_conflict=True,
                       scope_binding='same_visible_reward_terms' if row.get('benefit_type') == 'points' else 'same_visible_coupon_terms')
        # Dedupe must not turn an uncertain observation into an applied saving.
        originals = [source for item in group for source in [item, *(item.get('source_variants') or [])]
                     if isinstance(source, dict)]
        explicit_conditional = any(item.get('application') == 'conditional' for item in originals)
        explicit_applied = any(item.get('application_basis') in {'cart', 'detail_display'} for item in originals)
        if row.get('benefit_type') == 'cash_discount' and explicit_conditional and explicit_applied:
            row.update(application_basis='unconfirmed', application='observed', applied='UNKNOWN', application_conflict=True)
        if row.get('reward'):
            row['reward']['evidence_refs'] = row['evidence_refs']
        identity = [row.get(k) for k in ('platform', 'shop', 'product', 'scope', 'offer_id', 'kind',
                                         'amount_minor', 'threshold_minor', 'percent_off', 'available',
                                         'stacking', 'state', 'claim_status', 'application_basis')]
        identity += [canonical(row.get('source_text')), sorted(_restrictions(row)),
                     sorted(_semantic_values(row, 'state') & {'EXPIRED', 'SOLD_OUT', 'MEMBER_ONLY'}),
                     [(row.get('reward') or {}).get(key) for key in ('quantity', 'unit', 'program', 'quantity_basis',
                         'direction', 'status', 'expiry_text', 'redemption_text')]]
        row['fact_id'] = hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()[:20]
        result.append(row)
    return result


def deduplicate_gaps(rows):
    found = {}
    for item in rows:
        key = tuple(item.get(k) for k in ('field', 'reason', 'scope', 'blocks_cart_quote'))
        key += tuple(canonical(item.get(k)) for k in ('source_text', 'message', 'condition'))
        row = found.setdefault(key, copy.deepcopy(item))
        row['evidence_refs'] = sorted(set(row.get('evidence_refs') or []) | set(_refs(item)))
    return list(found.values())
