"""Offer facts must be supported by visible pixels, not an occluded accessibility tree."""
import re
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


def amount_unconfirmed(row, issues):
    """Repeated interpretations cannot fill digits missing from the same evidence."""
    text=canonical(row.get('source_text') or row.get('text'))
    if not text:return False
    for issue in issues:
        if issue.get('reason')!='amount_explicitly_unconfirmed':continue
        if row.get('evidence_ref') and issue.get('ref') and row['evidence_ref']!=issue['ref']:continue
        a,b=row.get('evidence_bounds'),issue.get('evidence_bounds')
        if (isinstance(a,list) and len(a)==4 and isinstance(b,list) and len(b)==4
                and all(type(v) is int for v in a+b)
                and (min(a[2],b[2])<=max(a[0],b[0]) or min(a[3],b[3])<=max(a[1],b[1]))):continue
        if text in canonical(issue.get('amount_evidence_text') or issue.get('text')):return True
    return False


def needs_offer_reread(facts, discount):
    """Whether a second look at the same offer image can fix anything.

    Only model-written rows the image did not support, or an after-discount price
    the model placed wrongly. A price labelled "商品价格" stays rejected however
    often it is re-read, and OCR-observed rewards are not the model's misses. In
    the 0.5.71 run 8 of 10 offer frames were re-read and 4 re-reads found nothing.
    """
    price = (discount or {}).get('display_price') or {}
    price_fixable = (price.get('amount_minor') is not None and not facts.get('display_price')
                     and bool(DISPLAY_PRICE_LABEL.search(str(price.get('label') or ''))))
    return bool(facts.get('repairable_candidates') or price_fixable)


def merge_repair(facts, extra):
    """Resolve only repaired candidates; retain unrelated valid facts and gaps."""
    issues=[*facts.get('issues',[]),*extra.get('issues',[])]
    confirmed=[o for o in extra.get('offers',[]) if not amount_unconfirmed(o,issues)]
    repaired={canonical(o.get('source_text') or o.get('text')) for o in confirmed if not o.get('checks')}
    combined={canonical(o.get('text')):o for o in facts.get('offers',[]) if not amount_unconfirmed(o,issues)}
    for row in confirmed:
        key=canonical(row.get('text'))
        if key not in combined or not row.get('checks'): combined[key]=row
    facts['offers']=list(combined.values())
    facts['candidates']=[o for o in facts.get('candidates',[]) if amount_unconfirmed(o,issues)
                         or canonical(o.get('source_text') or o.get('text')) not in repaired]
    for row in extra.get('candidates',[]):
        if amount_unconfirmed(row,issues) and row not in facts['candidates']:facts['candidates'].append(row)
    facts['issues']=[i for i in facts.get('issues',[]) if i.get('reason')=='amount_explicitly_unconfirmed'
                     or canonical(i.get('text')) not in repaired]
    for issue in extra.get('issues',[]):
        if issue not in facts['issues']: facts['issues'].append(issue)
    for rule in extra.get('offer_rules', []):
        if rule not in facts.setdefault('offer_rules', []): facts['offer_rules'].append(rule)


def offer_page_supported(page, platform, visible_viewer):
    return (page.get('platform') == platform and page.get('page_loaded') is not False
            and (page.get('page_type') == 'OFFER_PANEL' or visible_viewer and page.get('page_type') == 'PRODUCT_DETAIL')
            and not any(o.get('blocking') and o.get('type') in {'LOGIN','VERIFICATION'} for o in page.get('overlays',[])))


# Only a price labelled as after-discount can stand as the displayed price.
DISPLAY_PRICE_LABEL = re.compile(r'优惠后|券后|到手价|预估价')


def canonical(text):
    return regions.canonical(text)


def region_proof(row, records):
    """Bind independent OCR fragments to ONE image region, never whole-page numbers."""
    bound = regions.resolve(row, records)
    if not bound:
        return None
    fragments = [s for s in row['source_fragments'] if isinstance(s, str) and canonical(s)]
    local = [r['text'] for r in bound['records']]
    if len({a['value'] for line in local for a in parse_amounts(line) if a['role'] == 'DISCOUNT'}) > 1:
        return None
    text = bound.get('proof_text') or '；'.join(dict.fromkeys(fragments))
    # Different monetary claims in adjacent offers cannot support one combined offer.
    amounts = parse_amounts(text)
    if len({a['value'] for a in amounts if a['role'] == 'DISCOUNT'}) > 1:
        return None
    return text


def price_breakdown_relation(row, records, ref, dimensions):
    """Bind a displayed reduction to a nearby, arithmetically valid price equation.

    This proves a display relationship only. It never verifies the cart total,
    eligibility, or membership, and never subtracts anything from that total.
    """
    rows=reward_image_records(records,ref,dimensions)
    if not rows:return {}
    text=str(row.get('source_text') or row.get('text') or '')
    minor=row.get('amount_minor')
    if minor is not None and (type(minor) is not int or minor<=0):return {}
    money=r'(\d+(?:\.\d{1,2})?)'
    matches=[]
    exact=[r for r in rows if canonical(r['text'])==canonical(text)]
    box=row.get('evidence_bounds')
    if box:
        exact=[r for r in exact if r in regions.local_records(box,[r])]
    if len(exact)!=1:return {}
    anchor=exact[0]
    for equation in rows:
        line=equation['text'].strip()
        if not re.match(r'^=\s*[¥￥]',line):continue
        parts=re.split(r'\s*[-−]\s*',line)
        if not 2<=len(parts)<=5:continue
        base=re.fullmatch(r'=\s*[¥￥]\s*'+money,parts[0])
        reductions=[re.fullmatch(r'([^\d¥￥]{2,16})[¥￥]\s*'+money,p) for p in parts[1:]]
        if not base or not all(reductions):continue
        values=[int(Decimal(m[2])*100) for m in reductions]
        total=sum(values);price=int(Decimal(base[1])*100)-total
        if price<0:continue
        a=equation['bounds'];height=a[3]-a[1]
        above=[r for r in rows if 0<=a[1]-r['bounds'][3]<=height*6
               and min(a[2],r['bounds'][2])>max(a[0],r['bounds'][0])]
        prices=[r for r in above if re.fullmatch(r'[¥￥]\s*'+money+r'\s*(?:国补领后价|券后价|到手价|优惠后价)',r['text'])
                and int(Decimal(re.search(money,r['text'])[1])*100)==price]
        summaries=[r for r in above if re.fullmatch(r'(?:领取国补购买立减|已享受优惠|共减|已优惠)\s*[¥￥]?\s*'+money,r['text'])
                   and int(Decimal(re.search(money,r['text'])[1])*100)==total]
        if len(prices)!=1 or len(summaries)!=1:continue
        # The summary or a named part must be explicitly present in this offer.
        # Equal amounts on an unrelated coupon are not a relationship.
        relation=None
        if anchor==equation:
            relation='price_component_summary'
        elif minor==total and anchor==summaries[0]:
            relation='price_component_summary'
        elif type(minor) is int:
            # A separate caption immediately below the formula can spell the
            # same component as 限时补贴 / 限时立减. Require its non-generic name,
            # exact amount, and its own nearby OCR record, never amount alone.
            def stem(value):
                value=re.sub(r'\d+(?:\.\d+)?|[¥￥]', '', value)
                return canonical(re.sub(r'优惠|补贴|立减|直减|抵扣|减|元', '', value))
            caption=stem(text)
            nearby=[r for r in [anchor] if canonical(r['text'])==canonical(text)
                    and 0<=r['bounds'][1]-a[3]<=height*3
                    and a[0]<=r['bounds'][0]<r['bounds'][2]<=a[2]]
            if (len(caption)>=2 and len(nearby)==1
                    and len(re.findall(money,text))==1
                    and Decimal(re.search(money,text)[1])*100==minor
                    and sum(minor==value and stem(part)==caption for part,value in zip(parts[1:],values))==1):
                relation='price_component'
        if relation:
            matches.append({'relation':relation,'is_additional_discount':False,
                'price_breakdown_evidence':{'evidence_ref':ref,'equation':line,'bounds':a,
                    'display_price_minor':price,'reduction_total_minor':total,
                    'component_amounts_minor':values,'summary':summaries[0]['text']}})
    return matches[0] if len(matches)==1 else {}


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
    if not DISPLAY_PRICE_LABEL.search(label):
        return None
    numbers = {int(Decimal(s.replace(',', '')) * 100) for s in re.findall(r'\d+(?:,\d{3})*(?:\.\d{1,2})?', text)}
    if numbers != {amount}:
        return None
    return {'amount_minor': amount, 'label': label, 'basis': 'detail_display', 'cart_verified': False,
            'source_text': text, 'evidence_ref': ref, 'evidence_bounds': row['evidence_bounds']}


def reward_image_records(records, ref, dimensions):
    if not ref or not isinstance(dimensions,dict):return []
    w,h=dimensions.get('width'),dimensions.get('height')
    if type(w) is not int or type(h) is not int or w<=0 or h<=0:return []
    return [r for r in regions.valid_records(records) if 0<=r['bounds'][0]<r['bounds'][2]<=w
            and 0<=r['bounds'][1]<r['bounds'][3]<=h and r.get('source_frame_ref',ref)==ref]


def observed_rewards(records, ref, dimensions):
    """Keep explicit non-cash reward lines even when a model omits the offer.

    This is a saved-image OCR observation, not an independently verified credit
    or a cash discount. Exact units, conditions and pixel provenance travel with
    it so downstream presentation can retain both the fact and its uncertainty.
    """
    rows=reward_image_records(records,ref,dimensions)
    if not rows:return []
    h=dimensions['height']
    pattern=r'(?:最高(?:可)?返|预计(?:可)?(?:得)?|预估(?:可)?(?:得)?|可返|返还|返|奖励|赠送|获赠|可得|获得)\s*((?:\d{1,3}(?:,\d{3})+|\d+))\s*(天猫积分|积分|京豆|淘金币)'
    # Only join a short reward heading / unfinished earning statement with its
    # immediate continuation in the same column, never unrelated offer cards.
    joined=[]
    for first in rows:
        if re.search(pattern,first['text']) or not re.search(r'积分|京豆|淘金币|预计|预估',first['text']):continue
        parts=[first];current=first
        for _ in range(2):
            a=current['bounds'];neighbors=[]
            for other in rows:
                b=other['bounds'];line=max(a[3]-a[1],b[3]-b[1])
                if (0<=b[1]-a[3]<=line*1.2 and min(a[2],b[2])-max(a[0],b[0])>=min(a[2]-a[0],b[2]-b[0])*.65
                        and re.match(r'(?:购买|预计|预估|可得|获得|\d)',other['text'].strip())
                        and not re.search(r'优惠券|满\d|立减|已享',other['text'])):neighbors.append(other)
            if not neighbors:break
            nearest=min(o['bounds'][1] for o in neighbors);neighbors=[o for o in neighbors if o['bounds'][1]==nearest]
            if len(neighbors)!=1:break
            current=neighbors[0];parts.append(current);text=''.join(p['text'].strip() for p in parts)
            if re.search(pattern,text):
                joined.append({'text':text,'bounds':[min(p['bounds'][0] for p in parts),min(p['bounds'][1] for p in parts),
                    max(p['bounds'][2] for p in parts),max(p['bounds'][3] for p in parts)],'source_fragments':[p['text'] for p in parts]})
                break
    result=[]
    for row in rows+joined:
        matches={(int(m[1].replace(',','')),m[2]) for m in re.finditer(pattern,row['text'])}
        if len(matches)!=1:continue
        quantity,unit=next(iter(matches));parts=[row];last=row['bounds']
        # Preserve a directly wrapped qualification, never another reward card.
        for other in sorted(rows,key=lambda r:(r['bounds'][1],r['bounds'][0])):
            box=other['bounds'];line=last[3]-last[1]
            if (0<=box[1]-last[3]<=line*.8 and box[0]>=row['bounds'][0]-line
                    and box[2]<=row['bounds'][2]+line and box[3]-row['bounds'][1]<=h*.12
                    and re.match(r'渠道|订单|特殊|仅|限|不|以|有效|到账|领取|使用|请以|具体',other['text'].strip())
                    and not re.search(pattern,other['text'])):
                parts.append(other);last=box
        fragments=[s for r in parts for s in r.get('source_fragments',[r['text'].strip()])]
        text='；'.join(r['text'].strip() for r in parts)
        bounds=[min(r['bounds'][0] for r in parts),min(r['bounds'][1] for r in parts),
                max(r['bounds'][2] for r in parts),max(r['bounds'][3] for r in parts)]
        result.append({'label':unit+'奖励','kind':'POINTS' if '积分' in unit else 'COINS',
            'text':text,'source_text':text,'condition':text,'amount_minor':None,'threshold_minor':None,
            'percent_off':None,'state':'UNKNOWN','applied':'CONDITIONAL','application':'observed',
            'benefit_type':'points','verification':'image_observed','evidence_origin':'saved_image_ocr',
            'evidence_ref':ref,'evidence_refs':[ref],'evidence_bounds':bounds,'coordinate_space':'pixels',
            'evidence_binding':'ocr_reward_region','source_fragments':fragments,
            'observed_reward':{'quantity':quantity,'unit':unit},'checks':['needs_independent_confirmation']})
    return result


def observed_redemptions(records, ref, dimensions):
    result=[]
    for row in reward_image_records(records,ref,dimensions):
        text=row['text'].strip()
        if (not re.search(r'(?:淘金币|京豆|天猫积分|积分).{0,18}(?:抵扣|抵现)|(?:抵扣|抵现).{0,18}(?:淘金币|京豆|天猫积分)',text)
                or re.search(r'余额|已计入|己计入|等权益',text)):continue
        result.append({'label':'金币与积分抵扣说明','kind':'COINS','text':text,'source_text':text,'condition':text,
            'amount_minor':None,'threshold_minor':None,'percent_off':None,'state':'UNKNOWN','applied':'UNKNOWN',
            'application':'observed','benefit_type':'coin_redemption','verification':'image_observed',
            'evidence_origin':'saved_image_ocr','evidence_binding':'ocr_benefit_region',
            'evidence_ref':ref,'evidence_refs':[ref],'evidence_bounds':row['bounds'],'coordinate_space':'pixels',
            'source_fragments':[text],'checks':['needs_independent_confirmation']})
    return result


def read_offers(native, records, model, ref, dimensions=None, *, allow_observed_rewards=True):
    model=[pixel_evidence(row,dimensions) for row in model]
    lines = [r.get('text', '').strip() for r in records if r.get('text', '').strip()]
    # OCR can split one line into adjacent fragments. Do not support a claim by
    # looking for its numbers independently across the whole page.
    visible = [''.join(lines[i:i+n]) for i in range(len(lines)) for n in (1, 2, 3)]
    def supported(text):
        def numeric_text(value):
            return canonical(re.sub(r'(?<=\d)\.(?=\d)','decimalpoint',value))
        key = numeric_text(text)
        numbers = re.findall(r'\d+(?:\.\d+)?',text)
        return bool(key) and any(key in numeric_text(line) and all(
            number in re.findall(r'\d+(?:\.\d+)?',line) for number in numbers) for line in visible)
    # Prefer a complete, independently bound card over its short native badge.
    candidates = [({**o, 'text': o.get('source_text', '')}, 'model')
                  for o in model if o.get('evidence_ref') == ref]
    candidates += [(o, 'native') for o in native.get('offers', [])]
    # Process explicit unknowns before other interpretations of the same frame.
    candidates.sort(key=lambda item:item[1]=='model' and 'amount_minor' in item[0]
                    and item[0]['amount_minor'] is None,reverse=True)
    accepted, issues, supported_sources = {}, [], set()
    for row, source in candidates:
        raw = str(row.get('text') or '').strip()
        if not raw or not (pages.TERM.search(raw) or pages.subsidy_claim(raw)):
            continue
        if source == 'native' and any(canonical(raw) in text for text in accepted):
            continue
        if re.fullmatch(r'(?:下单返|海底捞)?\d+(?:\.\d+)?折(?:券)?', canonical(raw)):
            issues.append({'source':source, 'text':raw, 'reason':'offer_context_incomplete', 'ref':ref})
            continue
        regional = region_proof(row, records) if source == 'model' else None
        if not supported(raw) and not regional:
            issues.append({'source': source, 'text': raw[:200], 'reason': 'image_text_unavailable' if not lines else 'not_visible_in_saved_image', 'ref': ref})
            continue
        proof = regional or raw
        bound = regions.resolve(row, records) if regional else None
        # A model can read a clipped phrase such as "限时立减1" while explicitly
        # leaving its monetary value unknown. Parsing that suffix must not turn
        # the model's null into a verified saving (the missing digits are pixels
        # outside this visible card, not an omitted structured field).
        if (source=='model' and 'amount_minor' in row and row['amount_minor'] is None
                and not (row.get('kind')=='PAYMENT' and re.search(r'息费|利息|贴息',proof))
                and any(a['role']=='DISCOUNT' for a in parse_amounts(proof))):
            issues.append({'source':source,'text':raw[:200],'reason':'amount_explicitly_unconfirmed',
                           'amount_evidence_text':proof,
                           'ref':ref,'evidence_bounds':bound['bounds'] if bound else row.get('evidence_bounds')})
            continue
        if amount_unconfirmed({**row,'source_text':proof,'evidence_ref':ref},issues):
            issues.append({'source':source,'text':raw[:200],'reason':'amount_explicitly_unconfirmed',
                           'amount_evidence_text':proof,'ref':ref,
                           'evidence_bounds':bound['bounds'] if bound else row.get('evidence_bounds')})
            continue
        structured, codes = normalize_offer({**row, 'source_text': proof, 'state': 'UNKNOWN', 'applied': 'UNKNOWN', 'stacking': 'UNKNOWN'})
        amounts = parse_amounts(proof)
        if bound and row.get('kind') in {'SHOP_COUPON','PLATFORM_COUPON','DIRECT_DISCOUNT'}:
            # A currency fragment belongs to this card only when both the model
            # and independent OCR bind its coupon label to the same unique region.
            currency = {int(Decimal(re.sub(r'[¥￥\s]', '', r['text']))*100) for r in bound['records']
                        if re.fullmatch(r'[¥￥]?\s*\d+(?:\.\d{1,2})?', r['text'])}
            if row.get('kind')=='DIRECT_DISCOUNT':
                currency.update(int(Decimal(match[1])*100) for r in bound['records']
                    if (match:=re.fullmatch(r'[¥￥]?\s*(\d+(?:\.\d{1,2})?)\s*立减优惠',r['text'].strip())))
            labels = [r['text'] for r in bound['records'] if re.search(r'优惠.?券|白条券|立减',r['text'])]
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
                              source_fragments=([r['text'] for r in bound['records']] if bound.get('proof_text')
                                                else [s for s in row['source_fragments'] if canonical(s)]))
        # A verified fragment does not verify a separate model-written condition.
        # Keep the complete supported text as the condition when necessary.
        condition=str(structured.get('condition') or '')
        if not condition or canonical(condition) not in canonical(proof):
            structured['condition']=proof
        if structured.get('kind') == 'PAYMENT' and re.search(r'息费|利息|贴息', proof):
            structured.update(amount_minor=None, benefit_basis='financing_fee', applied='CONDITIONAL')
            application='conditional'
            codes=[code for code in codes if code!='AMOUNT_FROM_TEXT']
        structured.update(text=proof, application=application, checks=codes,
                          verification='image_verified', evidence_ref=ref)
        structured.update(price_breakdown_relation(structured, records, ref, dimensions))
        accepted.setdefault(canonical(proof), structured)
        if not codes:
            supported_sources.add(canonical(raw))
        else:
            issues.extend({'source':source,'text':raw[:200],'reason':code,'ref':ref} for code in codes)
    reward_candidates=[]
    surface=native.get('surface') or {}
    reward_records=regions.local_records(surface['bounds'],records) if surface.get('bounds') else records
    from guided_offer_rules import observed_rules
    offer_rules = observed_rules(reward_records, ref, dimensions) if allow_observed_rewards else []
    for row in (observed_rewards(reward_records,ref,dimensions)+observed_redemptions(reward_records,ref,dimensions)) if allow_observed_rewards else []:
        key=canonical(row['text'])
        if any(key in old for old in accepted):continue
        # A short badge must not hide the complete reward qualification.
        for old in list(accepted):
            if old in key and accepted[old].get('kind') in {'POINTS','COINS'}:del accepted[old]
        accepted[key]=row
        reward_candidates.append(row)
        issues.append({'source':'ocr','text':row['text'],'reason':'reward_observed_unconfirmed','ref':ref})
    if allow_observed_rewards:
        for row in reward_image_records(reward_records,ref,dimensions):
            if (re.search(r'积分|京豆|淘金币',row['text']) and
                    not any(canonical(row['text']) in old for old in accepted)):
                issues.append({'source':'ocr','text':row['text'],'reason':'reward_details_unconfirmed',
                               'ref':ref,'evidence_bounds':row['bounds']})
    observed = pages.panel_terms({}, records)
    for row in observed:
        if not any(canonical(row['text']) in key for key in accepted):
            # A lone OCR reading remains a candidate; it cannot become a price fact.
            issues.append({'source': 'ocr', 'text': row['text'], 'reason': 'needs_independent_confirmation', 'ref': ref})
    empty = any(pages.EMPTY_OFFERS.fullmatch(s) for s in lines)
    candidates = [dict(o) for o in model if o.get('evidence_ref') == ref
                  and canonical(o.get('source_text')) not in supported_sources]
    # Rows the model wrote that the saved image did not support: the only ones a
    # second look at the image can fix. OCR-observed rewards are kept as
    # candidates but are not the model's misses.
    repairable = len(candidates)
    candidates.extend(reward_candidates)
    return {'offers': list(accepted.values()), 'issues': issues, 'candidates': candidates,
            'offer_rules': offer_rules, 'repairable_candidates': repairable}, empty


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
