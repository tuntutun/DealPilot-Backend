"""Small, reviewed rule corpus. Retrieval is advisory, never proof of eligibility."""
from datetime import date


# review_until is our freshness deadline, NOT a platform rule's expiry date.
RULES = [
    {
        'id': 'jd.beans.redemption.20261201', 'platform': 'JD',
        'topics': ['京豆'], 'point_unit': '京豆', 'source_type': 'official_help',
        'title': '京豆使用说明', 'url': 'https://help.jd.com/user/issue/167-4215.html',
        'checked_at': '2026-12-01', 'review_until': '2026-12-31',
        'effective_from': None, 'effective_to': None,
        'scope': '平台通用说明；不证明本账号、本商品或本订单适用',
        'text': '京豆按100:1抵扣现金金额，也可兑换权益。实物订单有品类排除，含政府补贴、政府消费券补贴商品；可用数量、比例及账号条件以结算页面为准。购后返豆与当前已有京豆分别看待。',
        'rate_minor_per_point': 1,
    },
    {
        'id': 'jd.gov_subsidy.exclusion.20261208', 'platform': 'JD',
        'topics': ['政府补贴', '国家补贴', '国补', '以旧换新补贴'], 'source_type': 'official_help',
        'title': '京东政府补贴使用边界说明', 'url': 'https://help.jd.com/',
        'checked_at': '2026-12-08', 'review_until': '2027-03-31',
        'effective_from': None, 'effective_to': None,
        'scope': '平台通用说明；需按地区、实名、品类及支付渠道在结算页核验',
        'text': '政府补贴/国补通常受实名认证、收货地区、品类限额及指定支付方式约束，且部分商品不可与京豆或特定平台券同时抵扣；是否生效及实付减免以提交订单页核销结果为准。',
    },
    {
        'id': 'jd.plus_membership.evaluation.20261208', 'platform': 'JD',
        'topics': ['PLUS', 'Plus', 'plus会员', '省钱卡', '超级补贴'], 'source_type': 'official_help',
        'title': '京东 PLUS 会员与省钱卡评估口径', 'url': 'https://plus.jd.com/',
        'checked_at': '2026-12-08', 'review_until': '2027-03-31',
        'effective_from': None, 'effective_to': None,
        'scope': '平台通用说明；不证明当前账号已开通或本单可领用对应券',
        'text': 'PLUS 会员专属立减、超级补贴券及省钱卡需核验当前账号会员状态、券门槛、适用范围及开卡费用；缺少开卡费用、增量优惠或有效期数据时，不直接判断开卡回本或计入本单实付立减。',
    },
    {
        'id': 'jd.coupon_stacking.boundary.20261208', 'platform': 'JD',
        'topics': ['跨店满减', '满减', '店铺券', '品类券', '叠加'], 'source_type': 'official_help',
        'title': '京东优惠券与满减叠加边界', 'url': 'https://help.jd.com/',
        'checked_at': '2026-12-08', 'review_until': '2027-03-31',
        'effective_from': None, 'effective_to': None,
        'scope': '平台通用说明；叠加关系以结算页实际勾选与活动分组为准',
        'text': '跨店满减、品类券与店铺券是否支持平行叠加取决于商品所在活动分组及门槛口径，且部分特价、百亿补贴或国补商品存在排他限制；页面未明示叠加时，不可推定默认叠加。',
    },
    {
        'id': 'taobao.coins.redemption.20261208', 'platform': 'TAOBAO_FAMILY',
        'topics': ['淘金币'], 'point_unit': '淘金币', 'source_type': 'official_help',
        'title': '淘金币抵扣通用说明', 'url': 'https://helpcenter.taobao.com/',
        'checked_at': '2026-12-08', 'review_until': '2027-03-31',
        'effective_from': None, 'effective_to': None,
        'scope': '平台通用说明；不证明本账号余额充足或本商品支持指定比例抵扣',
        'text': '淘金币按100:1抵扣现金金额，单笔可用上限、抵扣比例及部分补贴或特价商品排除以结算页面为准；购后返淘金币与当前账号已有余额应分别看待，不计入本单直接省钱。',
        'rate_minor_per_point': 1,
    },
    {
        'id': 'taobao.88vip.evaluation.20261208', 'platform': 'TAOBAO_FAMILY',
        'topics': ['88VIP', '88vip', '大额券', '消费券'], 'source_type': 'official_help',
        'title': '88VIP 会员与大额消费券评估口径', 'url': 'https://helpcenter.taobao.com/',
        'checked_at': '2026-12-08', 'review_until': '2027-03-31',
        'effective_from': None, 'effective_to': None,
        'scope': '平台通用说明；不证明当前账号已开通 88VIP 或持有对应消费券',
        'text': '88VIP 95折及大额消费券受品类范围、满减门槛、领用兑换条件和会员年费约束；未核实账号会员状态及适用门槛时，仅作为条件性优惠提示，不直接扣减未确认到手价。',
    },
    {
        'id': 'taobao.gov_subsidy.exclusion.20261208', 'platform': 'TAOBAO_FAMILY',
        'topics': ['政府补贴', '国家补贴', '国补', '以旧换新补贴'], 'source_type': 'official_help',
        'title': '淘宝/天猫政府补贴使用边界说明', 'url': 'https://helpcenter.taobao.com/',
        'checked_at': '2026-12-08', 'review_until': '2027-03-31',
        'effective_from': None, 'effective_to': None,
        'scope': '平台通用说明；需按地区、实名资格与指定支付方式在提交订单页核验',
        'text': '淘宝/天猫政府补贴需核验实名身份、收货地址地区名额及指定支付渠道，部分平台消费券、淘金币或红包在国补订单中可能受限；实际减免金额以提交订单页显示为准。',
    },
    {
        'id': 'taobao.promo_stacking.boundary.20261208', 'platform': 'TAOBAO_FAMILY',
        'topics': ['官方立减', '跨店满减', '店铺券', '品类券', '猫超卡', '返猫超卡', '购物金'], 'source_type': 'official_help',
        'title': '淘宝/天猫立减、满减与返卡权益边界', 'url': 'https://helpcenter.taobao.com/',
        'checked_at': '2026-12-08', 'review_until': '2027-03-31',
        'effective_from': None, 'effective_to': None,
        'scope': '平台通用说明；叠加与返卡规则以购物车及结算页实际显示为准',
        'text': '官方立减与跨店满减通常分属不同活动机制，是否可与店铺券、品类券叠加需以结算页为准；返猫超卡、购物金赠送及确认收货后返现属于后续权益，不计入本单实付现金立减。',
    },
]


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
