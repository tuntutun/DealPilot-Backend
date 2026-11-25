"""Offer facts must be supported by visible pixels, not an occluded accessibility tree."""
import re
import unicodedata
from decimal import Decimal
import guided_pages as pages
from dealpilot_algorithm.offers import normalize_offer, parse_amounts
import guided_offer_regions as regions


def pixel_evidence(row, dimensions=None):
    row=dict(row or {})
    if row.get('coordinate_space')=='normalized_1000':
        bounds=row.get('evidence_bounds')
        if (dimensions and isinstance(bounds,list) and len(bounds)==4
                and all(type(v) is int and 0<=v<=1000 for v in bounds)):
            w,h=dimensions['width'],dimensions['height']
            row['evidence_bounds']=[round(bounds[0]*w/1000),round(bounds[1]*h/1000),
                                    round(bounds[2]*w/1000),round(bounds[3]*h/1000)]
        else:
            row['evidence_bounds']=[]
        row['coordinate_space']='pixels'
    return row


def merge_repair(facts, extra):
    """Resolve only repaired candidates; retain unrelated valid facts and gaps."""
    repaired={canonical(o.get('source_text') or o.get('text')) for o in extra.get('offers',[]) if not o.get('checks')}
    combined={canonical(o.get('text')):o for o in facts.get('offers',[])}
    for row in extra.get('offers',[]):
        key=canonical(row.get('text'))
        if key not in combined or not row.get('checks'): combined[key]=row
    facts['offers']=list(combined.values())
    facts['candidates']=[o for o in facts.get('candidates',[]) if canonical(o.get('source_text') or o.get('text')) not in repaired]
    facts['issues']=[i for i in facts.get('issues',[]) if canonical(i.get('text')) not in repaired]
    for issue in extra.get('issues',[]):
        if issue not in facts['issues']: facts['issues'].append(issue)


def offer_page_supported(page, platform, visible_viewer):
    return (page.get('platform') == platform and page.get('page_loaded') is not False
            and (page.get('page_type') == 'OFFER_PANEL' or visible_viewer and page.get('page_type') == 'PRODUCT_DETAIL')
            and not any(o.get('blocking') and o.get('type') in {'LOGIN','VERIFICATION'} for o in page.get('overlays',[])))


def canonical(text):
    return re.sub(r'[^\w%¥]+', '', unicodedata.normalize('NFKC', str(text or '')).casefold().replace('￥', '¥'))


def region_proof(row, records):
    """Bind independent OCR fragments to ONE image region, never whole-page numbers."""
    bound = regions.resolve(row, records)
    if not bound:
        return None
    fragments = row['source_fragments']
    local = [r['text'] for r in bound['records']]
    if len({a['value'] for line in local for a in parse_amounts(line) if a['role'] == 'DISCOUNT'}) > 1:
        return None
    text = '；'.join(dict.fromkeys(fragments))
    # Different monetary claims in adjacent offers cannot support one combined offer.
    amounts = parse_amounts(text)
    if len({a['value'] for a in amounts if a['role'] == 'DISCOUNT'}) > 1:
        return None
    return text


def display_price(row, records, ref, dimensions=None):
    row = pixel_evidence(row, dimensions)
    if not row.get('evidence_bounds') or not row.get('source_fragments'):
        inferred = regions.price_region(row, records)
        if inferred:
            row.update(evidence_bounds=inferred['bounds'], source_fragments=inferred['source_fragments'])
    text = region_proof(row, records)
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


def read_offers(native, records, model, ref, dimensions=None):
    model=[pixel_evidence(row,dimensions) for row in model]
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
    accepted, issues, supported_sources = {}, [], set()
    for row, source in candidates:
        raw = str(row.get('text') or '').strip()
        if not raw or not (pages.TERM.search(raw) or pages.subsidy_claim(raw)):
            continue
        regional = region_proof(row, records) if source == 'model' else None
        if not supported(raw) and not regional:
            issues.append({'source': source, 'text': raw[:200], 'reason': 'image_text_unavailable' if not lines else 'not_visible_in_saved_image', 'ref': ref})
            continue
        proof = regional or raw
        bound = regions.resolve(row, records) if regional else None
        structured, codes = normalize_offer({**row, 'source_text': proof, 'state': 'UNKNOWN', 'applied': 'UNKNOWN', 'stacking': 'UNKNOWN'})
        amounts = parse_amounts(proof)
        if bound and row.get('kind') in {'SHOP_COUPON','PLATFORM_COUPON','DIRECT_DISCOUNT'}:
            # A currency fragment belongs to this card only when both the model
            # and independent OCR bind its coupon label to the same unique region.
            currency = {int(Decimal(re.sub(r'[¥￥\s]', '', r['text']))*100) for r in bound['records']
                        if re.fullmatch(r'[¥￥]\s*\d+(?:\.\d{1,2})?', r['text'])}
            labels = [r['text'] for r in bound['records'] if re.search(r'优惠.?券|立减',r['text'])]
            if len(currency)==1 and labels and row.get('amount_minor') in currency:
                amounts.append({'role':'DISCOUNT','value':next(iter(currency))})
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
            if structured['state'] == 'AUTO_APPLIED':
                structured['state'] = 'MEMBER_ONLY' if re.search(r'入会|会员', proof) else 'UNKNOWN'
        if bound:
            structured.update(evidence_bounds=bound['bounds'], evidence_binding=bound['binding'],
                              source_fragments=row['source_fragments'])
        structured.update(text=proof, application=application, checks=codes,
                          verification='image_verified', evidence_ref=ref)
        accepted.setdefault(canonical(proof), structured)
        if not codes:
            supported_sources.add(canonical(raw))
        else:
            issues.extend({'source':source,'text':raw[:200],'reason':code,'ref':ref} for code in codes)
    observed = pages.panel_terms({}, records)
    for row in observed:
        if not any(canonical(row['text']) in key for key in accepted):
            # A lone OCR reading remains a candidate; it cannot become a price fact.
            issues.append({'source': 'ocr', 'text': row['text'], 'reason': 'needs_independent_confirmation', 'ref': ref})
    empty = any(pages.EMPTY_OFFERS.fullmatch(s) for s in lines)
    candidates = [dict(o) for o in model if o.get('evidence_ref') == ref
                  and canonical(o.get('source_text')) not in supported_sources]
    return {'offers': list(accepted.values()), 'issues': issues, 'candidates': candidates}, empty


def detail_subsidies(native_rows, records, ref, dimensions=None):
    """Read standalone subsidy rows on the saved product page with the same pixel proof.

    Only subsidy rows are considered, so other product-page banners do not turn
    into offer issues. An OCR-only subsidy line is kept as a gap to confirm.
    """
    from guided_cart_promotions import lines as visual_lines
    # A subsidy row spreads its caption, rate, cap and claim button across the
    # width of one visual row, so it is compared with whole rows.
    rows = visual_lines(records, split_columns=False)
    facts, _ = read_offers({'offers': [r for r in native_rows if pages.subsidy_claim(r.get('text'))]},
                           rows, [], ref, dimensions)
    facts['offers'] = [o for o in facts['offers'] if pages.subsidy_claim(o.get('text'))]
    for row in facts['offers']:
        row.update(kind='SUBSIDY', source_surface='product_detail')
    accepted = [canonical(o['text']) for o in facts['offers']]
    # A whole OCR row also carries the claim button ("…15%立即领取"); it is the
    # same subsidy as the accepted row, not a second one to confirm.
    # "AMOUNT_FROM_TEXT" only says the amount was parsed from the row, which the
    # pixel check above already bound; it is not a gap for a product-page subsidy.
    facts['issues'] = [i for i in facts['issues'] if pages.subsidy_claim(i.get('text'))
                       and not str(i.get('reason', '')).endswith('_FROM_TEXT')
                       and not (i.get('source') == 'ocr' and any(a in canonical(i.get('text')) or canonical(i.get('text')) in a
                                                                 for a in accepted))]
    for line in rows:
        key = canonical(line['text'])
        if pages.subsidy_claim(line['text']) and not any(key in a or a in key for a in accepted):
            issue = {'source': 'ocr', 'text': line['text'][:200], 'reason': 'needs_independent_confirmation',
                     'ref': ref, 'surface': 'product_detail'}
            if not any(canonical(i.get('text')) == key for i in facts['issues']):
                facts['issues'].append(issue)
    return facts
