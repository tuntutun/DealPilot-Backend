"""Recognize cart footer facts independently of executable button allowlists.

These helpers only locate text for reading. Recognizing a checkout control
never authorizes clicking it, claiming its coupon, or creating an order.
"""
import re
import unicodedata


CHECKOUT = re.compile(r'[^\d()¥￥]{0,16}结算(?:\((?:(\d{1,4})(?:件)?)?\))?')
NOT_CONTROL = re.compile(r'无法|不能|不支持|取消|失败|请勿|无需|退款|说明|规则')


def normalized(text):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', str(text or ''))).lstrip('|丨¦')


def checkout_control(text):
    # Empty OCR parentheses still locate the read-only footer. They establish
    # no item count and never make this checkout control executable.
    label = normalized(text)
    return bool(CHECKOUT.fullmatch(label) and not NOT_CONTROL.search(label))


def checkout_count(text):
    label = normalized(text)
    match = CHECKOUT.fullmatch(label)
    return int(match[1]) if match and match[1] is not None and not NOT_CONTROL.search(label) else None


def checkout_records(records, height):
    from guided_offer_regions import valid_records
    rows=valid_records(r for r in (records or []) if isinstance(r,dict) and isinstance(r.get('text'),str))
    return [r for r in rows if r['bounds'][1] >= height * .73
            and checkout_control(r.get('text'))]


def checkout_note(records, height):
    labels = list(dict.fromkeys(str(r['text']).strip() for r in checkout_records(records, height)))
    if len(labels) != 1:
        return {}
    label = labels[0]
    return {'checkout_label': label, 'checkout_condition':
            '平台按钮显示“%s”；领券状态尚未核实。' % label if re.search(r'领券|领红包', label) else None}
