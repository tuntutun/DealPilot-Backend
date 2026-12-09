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


MERGED_AMOUNT = re.compile(r'([¥￥yYvVxX]?\s*\d[\d,.]*)\s+(\S.*)')


def split_amount_caption(records, height):
    """Separate a footer amount that OCR merged into the checkout caption.

    0.5.101 JD: ML Kit read "¥271.15 | 领券结算(1)" as one line "71.15 领券结算(1)",
    dropping "¥2", so no checkout control, count or total was found. Keep the caption
    alone with its estimated share of the line and drop the clipped amount: the total
    is then reread from the image left of checkout and must agree with the image model.
    """
    out = []
    for row in records:
        match = MERGED_AMOUNT.fullmatch(str(row.get('text') or '').strip())
        if not (match and row['bounds'][1] >= height * .73 and checkout_control(match[2])):
            out.append(row)
            continue
        left, top, right, bottom = row['bounds']
        width = int(sum(.6 if '\u4e00' <= ch <= '\u9fff' else .35 for ch in match[2]) * (bottom - top))
        out.append({**row, 'text': match[2], 'bounds': [max(left, right - width), top, right, bottom],
                    'original_text': row['text'], 'split_from': 'amount_and_checkout'})
    return out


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
