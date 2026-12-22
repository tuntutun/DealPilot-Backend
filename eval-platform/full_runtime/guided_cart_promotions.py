"""Record threshold reductions (满减) visible on the cart as structured facts.

Facts come from the saved cart image. A native accessibility node can only
corroborate a line that is also visible in that image; it never adds one. No
amount here is subtracted from the observed basket total.
"""
import re
import unicodedata
from decimal import Decimal

from guided_offer_regions import valid_records

MONEY = r'(\d+(?:\.\d{1,2})?)'
RULE = re.compile(r'(每)?满\s*[¥￥]?\s*' + MONEY + r'\s*(元|件)?\s*[,，]?\s*(?:可|立|再|享)?减\s*[¥￥]?\s*' + MONEY)
APPLIED = re.compile(r'(?:满减已减|已减|共[减減]|优惠减|已优惠|已省|共优惠|合计优惠|总优惠)\s*[:：]?\s*[¥￥]?\s*' + MONEY)
GAP = re.compile(r'(?:还差|再买|再购|再凑|再购满)\s*[¥￥]?\s*' + MONEY + r'\s*(元|件)?[^。；;\n]{0,22}?(?:可再减|可减|多减|再减|再省|立减|减)\s*[¥￥]?\s*' + MONEY)
CONTEXT = re.compile(r'满减|每满|满\s*[¥￥]?\d|凑单|还差')
APPLIED_STATE = re.compile(r'已满足|已享|已参与|已减|已优惠|共减|满减已减')
EXCLUDE = re.compile(r'开通|会员专享|以旧换新|运费|包邮')


def _minor(value):
    return int(Decimal(value) * 100)


def canonical(text):
    return re.sub(r'[^\w.%¥]+', '', unicodedata.normalize('NFKC', str(text or '')).casefold().replace('￥', '¥'))


def lines(records, split_columns=True):
    """Join OCR fragments that share one visual row, left to right."""
    rows = []
    for record in sorted(valid_records(records), key=lambda r: (r['bounds'][1], r['bounds'][0])):
        l, t, r, b = record['bounds']
        middle = (t + b) / 2
        row = next((row for row in rows if row['top'] <= middle <= row['bottom']
                    and abs((row['bottom'] - row['top']) - (b - t)) <= max(b - t, row['bottom'] - row['top'])), None)
        if row is None:
            rows.append({'top': t, 'bottom': b, 'parts': [record]})
        else:
            row['parts'].append(record)
            row['top'], row['bottom'] = min(row['top'], t), max(row['bottom'], b)
    result = []
    for row in rows:
        parts = sorted(row['parts'], key=lambda r: r['bounds'][0])
        text, previous, current = '', None, []
        for part in parts:
            height = part['bounds'][3] - part['bounds'][1]
            if split_columns and previous is not None and part['bounds'][0] - previous[2] > height * 3:
                # A wide gap separates unrelated columns on the same row.
                result.append({'text': text, 'bounds': _box(current)})
                text, current = '', []
            text += part['text'].strip()
            current.append(part)
            previous = part['bounds']
        if text:
            result.append({'text': text, 'bounds': _box(current)})
    return result


def _box(parts):
    return [min(p['bounds'][0] for p in parts), min(p['bounds'][1] for p in parts),
            max(p['bounds'][2] for p in parts), max(p['bounds'][3] for p in parts)]


def _corroboration(text, native):
    key = canonical(text)
    # A short native label such as "满减" cannot vouch for a whole line.
    numbers = re.findall(r'\d+(?:\.\d+)?', key)
    agree = any((key in n or (len(n) >= 4 and n in key))
                and (not numbers or re.findall(r'\d+(?:\.\d+)?', n) == numbers)
                for n in native if n)
    return 'image_and_tree' if agree else 'image_only'


def _kind(text):
    if re.search(r'券', text):
        return 'THRESHOLD_COUPON'
    if re.search(r'跨店|津贴|品类满减|平台满减', text):
        return 'CROSS_STORE_THRESHOLD'
    if re.search(r'店铺|本店|店内', text):
        return 'STORE_THRESHOLD'
    return 'THRESHOLD'


def _record(text, bounds, ref, native, region):
    rule = RULE.search(text)
    gap = GAP.search(text)
    applied = APPLIED.search(text)
    row = {'text': text[:160], 'kind': _kind(text), 'region': region,
           'rule': None, 'status': 'listed', 'applied_minor': None, 'gap': None,
           'evidence_ref': ref, 'evidence_bounds': bounds,
           'verification': _corroboration(text, native)}
    if rule:
        every, threshold, unit, reduction = rule.groups()
        row['rule'] = {'every': bool(every), 'reduction_minor': _minor(reduction),
                       'threshold_minor': None if unit == '件' else _minor(threshold),
                       'threshold_items': int(Decimal(threshold)) if unit == '件' else None}
    if gap:
        amount, unit, saving = gap.groups()
        row['gap'] = {'gap_minor': None if unit == '件' else _minor(amount),
                      'gap_items': int(Decimal(amount)) if unit == '件' else None,
                      'saving_minor': _minor(saving)}
        row['status'] = 'gap'
    elif applied or APPLIED_STATE.search(text):
        row['status'] = 'applied'
    if applied:
        row['applied_minor'] = _minor(applied.group(1))
    return row


def read(frame, records, ref, verification_records=None):
    """Return the cart's threshold reductions and its footer discount summary."""
    height = frame['height']
    native = [canonical(n.get('text')) for n in frame.get('targets', []) if n.get('text')]
    promotions, summary, seen = [], [], set()
    for line in lines(records):
        text = line['text']
        key = canonical(text)
        if not key or key in seen or EXCLUDE.search(text):
            continue
        footer = line['bounds'][1] >= height * .73
        if CONTEXT.search(text) and (RULE.search(text) or GAP.search(text) or APPLIED.search(text)):
            seen.add(key)
            promotions.append(_record(text, line['bounds'], ref, native, 'footer' if footer else 'list'))
        elif footer and APPLIED.search(text):
            seen.add(key)
            match = APPLIED.search(text)
            row={'text': text[:160], 'amount_minor': _minor(match.group(1)),
                            'evidence_ref': ref, 'evidence_bounds': line['bounds'],
                            'verification': _corroboration(text, native)}
            if verification_records is not None:
                # Full-frame ML Kit can drop a decimal in the small discount
                # caption. A fresh enlarged read must belong to this same row.
                candidates=[]
                current=[r for r in verification_records if r.get('source_frame_ref')==ref]
                for proof in valid_records(current)+lines(current):
                    b,a=proof['bounds'],line['bounds'];other=APPLIED.search(proof['text'])
                    if other and min(a[3],b[3])>max(a[1],b[1]) and min(a[2],b[2])>max(a[0],b[0]):
                        candidates.append((other.group(1),proof))
                values={value for value,proof in candidates}
                if len(values)==1:
                    value=next(iter(values));original=match.group(1)
                    if value==original or '.' not in original and '.' in value and original==value.replace('.',''):
                        row.update(amount_minor=_minor(value),verification='image_and_crop',
                            corroborating_records=[p for v,p in candidates],original_text=text)
                    else:row.update(amount_minor=None,verification='unconfirmed',reason='discount_ocr_conflict')
                elif candidates or '.' not in match.group(1) and row['verification']!='image_and_tree':
                    row.update(amount_minor=None,verification='unconfirmed',reason='discount_decimal_unconfirmed')
            summary.append(row)
    amounts = {s['amount_minor'] for s in summary if type(s['amount_minor']) is int}
    return {'promotions': promotions[:12],
            'discount_summary': summary[:4],
            # Conflicting footer figures are kept as rows but not reduced to one number.
            'discount_total_minor': next(iter(amounts)) if len(amounts) == 1 and all(type(s['amount_minor']) is int for s in summary) else None}


def attribute(found, boxes):
    """Keep only 满减 lines that belong to the selected rows or the checkout footer.

    0.6.0 (JD, 2026-12-11): the unticked 小米手环 row's "可享满500减50" was
    reported as the ticked 小佩 item's offer. A list line counts only when it
    lies inside a selected row's saved bounds; with no row bounds yet (rows are
    read in the background) it is withheld rather than guessed.
    """
    found = dict(found or {})
    rows = [b for b in boxes or [] if isinstance(b, (list, tuple)) and len(b) == 4]
    kept, withheld = [], []
    for row in found.get('promotions', []):
        box = row.get('evidence_bounds') or []
        middle = (box[1] + box[3]) / 2 if len(box) == 4 else None
        inside = middle is not None and any(top - 4 <= middle <= bottom + 4 for _, top, _, bottom in rows)
        (kept if row.get('region') == 'footer' or inside else withheld).append(row)
    found['promotions'] = kept
    if withheld:
        found['unattributed_promotions'] = withheld[:12]
    return found
