"""Offer facts must be supported by visible pixels, not an occluded accessibility tree."""
import re
import unicodedata
import guided_pages as pages


def canonical(text):
    return re.sub(r'[^\w%¥]+', '', unicodedata.normalize('NFKC', str(text or '')).casefold().replace('￥', '¥'))


def read_offers(native, records, model, ref):
    lines = [r.get('text', '').strip() for r in records if r.get('text', '').strip()]
    # OCR can split one line into adjacent fragments. Do not support a claim by
    # looking for its numbers independently across the whole page.
    visible = [canonical(''.join(lines[i:i+n])) for i in range(len(lines)) for n in (1, 2, 3)]
    def supported(text):
        text = canonical(text)
        return bool(text) and any(text in line for line in visible)
    candidates = [(o, 'native') for o in native.get('offers', [])]
    candidates += [({'text': o.get('source_text', ''), 'state': o.get('state')}, 'model')
                   for o in model if o.get('evidence_ref') == ref]
    accepted, issues = {}, []
    for row, source in candidates:
        raw = str(row.get('text') or '').strip()
        if not raw or not pages.TERM.search(raw):
            continue
        if not supported(raw):
            issues.append({'source': source, 'text': raw[:200], 'reason': 'not_visible_in_saved_image', 'ref': ref})
            continue
        # State must also be derived from the visible wording, never a model enum.
        accepted.setdefault(canonical(raw), {'text': raw[:200], 'state': '已抵扣' if pages.offer_application(raw) == 'applied'
            else '可领取' if re.search(r'可领取|领取|未领取', raw) else '适用情况待核', 'verification': 'image_verified'})
    observed = pages.panel_terms({}, records)
    for row in observed:
        if canonical(row['text']) not in accepted:
            # A lone OCR reading remains a candidate; it cannot become a price fact.
            issues.append({'source': 'ocr', 'text': row['text'], 'reason': 'needs_independent_confirmation', 'ref': ref})
    empty = any(pages.EMPTY_OFFERS.fullmatch(s) for s in lines)
    return {'offers': list(accepted.values()), 'issues': issues}, empty
