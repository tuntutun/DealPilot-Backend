"""Small, reviewed rule corpus. Retrieval is advisory, never proof of eligibility."""
from datetime import date


# review_until is our freshness deadline, NOT a platform rule's expiry date.
RULES = [{
    'id': 'jd.beans.redemption.20261201', 'platform': 'JD',
    'topics': ['京豆'], 'point_unit': '京豆', 'source_type': 'official_help',
    'title': '京豆使用说明', 'url': 'https://help.jd.com/user/issue/167-4215.html',
    'checked_at': '2026-12-01', 'review_until': '2026-12-31',
    'effective_from': None, 'effective_to': None,
    'scope': '平台通用说明；不证明本账号、本商品或本订单适用',
    'text': '京豆按100:1抵扣现金金额，也可兑换权益。实物订单有品类排除，含政府补贴、政府消费券补贴商品；可用数量、比例及账号条件以结算页面为准。购后返豆与当前已有京豆分别看待。',
    'rate_minor_per_point': 1,
}]


def retrieve(platform, query, observed_at=None, rules=None):
    """Exact platform/topic + reviewed date filtering, with explicit abstention.

    Use the observation date when replaying historical evidence. Do not import
    later rules into an older transaction. Personal screenshots never enter RULES.
    """
    try:
        on = date.fromisoformat(str(observed_at)[:10]) if observed_at else date.today()
    except ValueError:
        return []
    found = []
    for rule in RULES if rules is None else rules:
        if rule['platform'] != platform or not any(term in query for term in rule['topics']):
            continue
        if not (date.fromisoformat(rule['checked_at']) <= on <= date.fromisoformat(rule['review_until'])):
            continue
        if rule.get('effective_from') and on < date.fromisoformat(rule['effective_from']):
            continue
        if rule.get('effective_to') and on > date.fromisoformat(rule['effective_to']):
            continue
        found.append(dict(rule))
    return found[:6]
