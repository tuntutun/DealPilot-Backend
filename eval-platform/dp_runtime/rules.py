"""Small, reviewed rule corpus. Retrieval is advisory, never proof of eligibility."""
from datetime import date


# review_until is our freshness deadline, NOT a platform rule's expiry date.
RULES = [{
    'id': 'jd.beans.redemption.20261201', 'platform': 'JD',
    'family': 'jd.beans.redemption',
    'topics': ['京豆'], 'point_unit': '京豆', 'source_type': 'official_help',
    'title': '京豆使用说明', 'url': 'https://help.jd.com/user/issue/167-4215.html',
    'checked_at': '2026-12-01', 'review_until': '2026-12-31',
    'effective_from': None, 'effective_to': None,
    'scope': '平台通用说明；不证明本账号、本商品或本订单适用',
    'text': '京豆按100:1抵扣现金金额，也可兑换权益。实物订单有品类排除，含政府补贴、政府消费券补贴商品；可用数量、比例及账号条件以结算页面为准。购后返豆与当前已有京豆分别看待。',
    'rate_minor_per_point': 1,
}, {
    'id': 'jd.beans.redemption.20261209', 'platform': 'JD',
    'family': 'jd.beans.redemption',
    'topics': ['京豆'], 'point_unit': '京豆', 'source_type': 'official_help',
    'title': '京豆使用说明', 'url': 'https://help.jd.com/user/issue/167-4215.html',
    'checked_at': '2026-12-09', 'review_until': '2027-01-08',
    'source_sha256': 'a8d83758453c5347e5280caabc288dfac614a22125efef85415c0b2794ecf595',
    'effective_from': None, 'effective_to': None,
    'scope': '平台通用说明；不证明本账号、本商品或本订单适用',
    'text': '京豆参考折算为100:1。使用需实名，实物订单用豆数量有门槛，抵扣上限随京享值等级变化；国补、政府消费券补贴及其他列明品类不适用。虚拟订单另有金额和比例限制。具体可用数量、比例及资格以结算页为准。购后预计返豆不等于本单可用余额，也不计入本单已省。',
    'rate_minor_per_point': 1,
}]


def retrieve(platform, query, observed_at=None, rules=None, diagnostics=None):
    """Exact platform/topic + reviewed date filtering, with explicit abstention.

    Use the observation date when replaying historical evidence. Do not import
    later rules into an older transaction. Personal screenshots never enter RULES.
    """
    info = {'status': 'no_rules', 'matched': 0, 'expired': 0, 'not_applicable': 0, 'rule_ids': []}
    if diagnostics is not None:
        diagnostics.update(info)
    try:
        on = date.fromisoformat(str(observed_at)[:10]) if observed_at else date.today()
    except ValueError:
        if diagnostics is not None:
            diagnostics['status'] = 'invalid_observation_date'
        return []
    candidates = []
    for rule in RULES if rules is None else rules:
        if rule['platform'] != platform or not any(term in query for term in rule['topics']):
            continue
        if date.fromisoformat(rule['checked_at']) > on:
            info['not_applicable'] += 1
            continue
        candidates.append(rule)
    # Only supersede explicitly versioned families. Unrelated or ambiguous
    # platform/unit matches remain separate for the caller to reject safely.
    newest = {}
    for rule in candidates:
        if rule.get('family'):
            key = (rule['platform'], rule['family'])
            newest[key] = max(newest.get(key, ''), rule['checked_at'])
    found = []
    for rule in candidates:
        if rule.get('family') and rule['checked_at'] != newest[(rule['platform'], rule['family'])]:
            continue
        info['matched'] += 1
        if on > date.fromisoformat(rule['review_until']):
            info['expired'] += 1
            continue
        if rule.get('effective_from') and on < date.fromisoformat(rule['effective_from']):
            info['not_applicable'] += 1
            continue
        if rule.get('effective_to') and on > date.fromisoformat(rule['effective_to']):
            info['not_applicable'] += 1
            continue
        found.append(dict(rule))
    info.update(status='matched' if found else 'expired' if info['expired'] else
                'not_applicable' if info['not_applicable'] else 'no_rules',
                rule_ids=[r['id'] for r in found[:6]])
    if diagnostics is not None:
        diagnostics.update(info)
    return found[:6]


def freshness(on=None, warning_days=14, rules=None):
    """Maintenance health of the newest known revision, not shopping eligibility."""
    on = date.fromisoformat(on) if isinstance(on, str) else on or date.today()
    newest = {}
    for rule in RULES if rules is None else rules:
        if date.fromisoformat(rule['checked_at']) > on:
            continue
        key = (rule['platform'], rule.get('family') or rule['id'])
        if key not in newest or rule['checked_at'] > newest[key]['checked_at']:
            newest[key] = rule
    result = []
    for rule in newest.values():
        remaining = (date.fromisoformat(rule['review_until']) - on).days
        result.append({'id': rule['id'], 'platform': rule['platform'],
                       'review_until': rule['review_until'], 'days_remaining': remaining,
                       'status': 'expired' if remaining < 0 else
                       'due_soon' if remaining < warning_days else 'current'})
    return result
