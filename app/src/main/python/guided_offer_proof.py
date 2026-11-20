"""Offer facts must be supported by visible pixels, not an occluded accessibility tree."""
import re
import unicodedata
from decimal import Decimal
import guided_pages as pages
from dealpilot_algorithm.offers import normalize_offer, parse_amounts


def canonical(text):
    return re.sub(r'[^\w%¥]+', '', unicodedata.normalize('NFKC', str(text or '')).casefold().replace('￥', '¥'))


def region_proof(row, records):
    """Bind independent OCR fragments to ONE image region, never whole-page numbers."""
    bounds, fragments = row.get('evidence_bounds'), row.get('source_fragments')
    if not isinstance(bounds, list) or len(bounds) != 4 or not all(type(v) is int for v in bounds):
        return None
    l, t, r, b = bounds
    if l < 0 or t < 0 or r <= l or b <= t or not isinstance(fragments, list) or not 1 <= len(fragments) <= 20:
        return None
    local = []
    for item in records:
        box = item.get('bounds', [])
        if len(box) == 4 and l-4 <= box[0] and t-4 <= box[1] and box[2] <= r+4 and box[3] <= b+4:
            local.append(item.get('text', ''))
    if not local or any(not isinstance(s, str) or not canonical(s) or
                        not any(canonical(s) in canonical(line) for line in local) for s in fragments):
        return None
    if len({a['value'] for line in local for a in parse_amounts(line) if a['role'] == 'DISCOUNT'}) > 1:
        return None
    text = '；'.join(dict.fromkeys(fragments))
    # Different monetary claims in adjacent offers cannot support one combined offer.
    amounts = parse_amounts(text)
    if len({a['value'] for a in amounts if a['role'] == 'DISCOUNT'}) > 1:
        return None
    return text


def display_price(row, records, ref):
    text = region_proof(row or {}, records)
    amount, label = (row or {}).get('amount_minor'), (row or {}).get('label')
    if not text or type(amount) is not int or amount < 0 or not label or canonical(label) not in canonical(text):
        return None
    if not re.search(r'优惠后|券后|到手价|预估价', label):
        return None
    numbers = {int(Decimal(s.replace(',', '')) * 100) for s in re.findall(r'\d+(?:,\d{3})*(?:\.\d{1,2})?', text)}
    if numbers != {amount}:
        return None
    return {'amount_minor': amount, 'label': label, 'basis': 'detail_display', 'cart_verified': False,
            'source_text': text, 'evidence_ref': ref, 'evidence_bounds': row['evidence_bounds']}


def read_offers(native, records, model, ref):
    lines = [r.get('text', '').strip() for r in records if r.get('text', '').strip()]
    # OCR can split one line into adjacent fragments. Do not support a claim by
    # looking for its numbers independently across the whole page.
    visible = [canonical(''.join(lines[i:i+n])) for i in range(len(lines)) for n in (1, 2, 3)]
    def supported(text):
        text = canonical(text)
        return bool(text) and any(text in line for line in visible)
    candidates = [(o, 'native') for o in native.get('offers', [])]
    candidates += [({**o, 'text': o.get('source_text', '')}, 'model')
                   for o in model if o.get('evidence_ref') == ref]
    accepted, issues = {}, []
    for row, source in candidates:
        raw = str(row.get('text') or '').strip()
        if not raw or not pages.TERM.search(raw):
            continue
        regional = region_proof(row, records) if source == 'model' else None
        if not supported(raw) and not regional:
            issues.append({'source': source, 'text': raw[:200], 'reason': 'image_text_unavailable' if not lines else 'not_visible_in_saved_image', 'ref': ref})
            continue
        proof = regional or raw
        structured, codes = normalize_offer({**row, 'source_text': proof, 'state': 'UNKNOWN', 'applied': 'UNKNOWN', 'stacking': 'UNKNOWN'})
        amounts = parse_amounts(proof)
        for field, role in (('amount_minor', 'DISCOUNT'), ('threshold_minor', 'THRESHOLD'), ('percent_off', 'RATE')):
            values = {a['value'] for a in amounts if a['role'] == role}
            if field == 'threshold_minor' and re.search(r'无(?:使用)?门槛', proof):
                values.add(0)
            value = structured.get(field)
            if value is not None and value not in values:
                structured[field] = None
                codes.append(field + '_unsupported')
            elif value is None and len(values) == 1:
                structured[field] = next(iter(values))
        application = pages.offer_application(proof)
        if structured['state'] in {'EXPIRED', 'SOLD_OUT'}:
            application = 'observed'
        elif application == 'applied':
            structured.update(state='AUTO_APPLIED', applied='APPLIED')
        elif application == 'conditional':
            structured['applied'] = 'CONDITIONAL'
        structured.update(text=proof, application=application, checks=codes,
                          verification='image_verified', evidence_ref=ref)
        accepted.setdefault(canonical(proof), structured)
    observed = pages.panel_terms({}, records)
    for row in observed:
        if not any(canonical(row['text']) in key for key in accepted):
            # A lone OCR reading remains a candidate; it cannot become a price fact.
            issues.append({'source': 'ocr', 'text': row['text'], 'reason': 'needs_independent_confirmation', 'ref': ref})
    empty = any(pages.EMPTY_OFFERS.fullmatch(s) for s in lines)
    return {'offers': list(accepted.values()), 'issues': issues}, empty
