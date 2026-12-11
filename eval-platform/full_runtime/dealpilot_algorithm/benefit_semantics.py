"""Read stated non-cash units without turning redemptions into earned rewards."""
import re

UNIT = r'(?:天猫积分|淘金币|京豆|积分)'
NUMBER = r'(?:\d{1,3}(?:,\d{3})+|\d+)'
EARNED = re.compile(r'(?:最高(?:可)?返|预计(?:可)?(?:得)?|预估(?:可)?(?:得)?|可返|返还|返|奖励|赠送|获赠|可得|获得|已到账|已发放|到账|赠|送)\s*(' + NUMBER + r')\s*(' + UNIT + r')')
REDEMPTION_BEFORE = re.compile(r'(?<![不未可])(?:可)?(?:抵扣|使用|消耗)\s*(' + NUMBER + r')\s*(' + UNIT + r')')
REDEMPTION = re.compile(UNIT + r'.{0,24}(?:抵扣|兑换|抵现|抵\s*\d|=|＝)')


def reward_text(text):
    # Observed OCR duplication inside this specific program name, not a fuzzy
    # alias for generic points or another platform's reward program.
    return str(text or '').replace('天猫积枳分', '天猫积分')


def included_benefits(text):
    """A price composition notice is not proof that each listed benefit applied."""
    return bool(re.search(r'(?:当前|本次|券后|到手|展示).{0,20}(?:已|己)计入', text)
                and re.search(r'消费券|红包|购物券|淘金币|积分|权益', text))


def reward_details(row, text):
    condition = str(row.get('condition') or '').strip()
    content = reward_text(text + ('。' + condition if condition and condition not in text else ''))
    observations = {(int(m[1].replace(',', '')), m[2]) for m in EARNED.finditer(content)}
    quantity, unit = next(iter(observations)) if len(observations) == 1 else (None, None)
    clauses = re.split(r'[。；;\n]', content)
    redemption = next((part.strip() for part in clauses if REDEMPTION.search(part) or REDEMPTION_BEFORE.search(part)), None)
    direction = 'earned' if observations else 'redemption' if redemption and not included_benefits(content) else 'unknown'
    if direction == 'redemption':
        spent = {(int(m[1].replace(',', '')), m[2]) for m in re.finditer(
            r'(?<![\d.,])(' + NUMBER + r')\s*(' + UNIT + r')(?=.{0,16}(?:抵扣|兑换|抵现|抵\s*\d|=|＝))', content)}
        spent |= {(int(m[1].replace(',', '')), m[2]) for m in REDEMPTION_BEFORE.finditer(content)}
        quantity, unit = next(iter(spent)) if len(spent) == 1 else (None, None)
    if unit is None:
        units = set(re.findall(UNIT, content))
        unit = next(iter(units)) if len(units) == 1 else None
    basis = ('unknown' if quantity is None else 'up_to' if re.search(r'最高|至多|上限', content) else
             'estimated' if re.search(r'预计|预估', content) else 'stated')
    future = bool(re.search(r'订单完成|收货后|支付后|完成后|预计|预估|最高|可返|可得', content))
    credited = bool(re.search(r'已到账|已发放|到账成功', content))
    status = ('conditional' if direction == 'redemption' else 'credited' if credited and not future else
              'conditional' if future or condition else 'unknown')
    expiry = re.search(r'(?:有效期(?:至|为)?|有效至)[^。；;\n]{1,60}|(?:到账后|领取后)\d+天有效', content)
    return {'quantity': quantity, 'unit': unit, 'quantity_basis': basis, 'status': status,
            'direction': direction, 'program': '天猫积分' if unit in {'积分', '天猫积分'} and '天猫积分' in content else unit,
            'condition': condition or None, 'expiry_text': expiry[0] if expiry else None,
            'redemption_text': redemption, 'cash_equivalent_minor': None,
            'evidence_refs': [ref for ref in row.get('evidence_refs', []) if ref]}
