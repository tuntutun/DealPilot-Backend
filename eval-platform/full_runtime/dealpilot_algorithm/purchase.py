"""Evidence-backed purchase presentation. Never subtract a coupon from an observed total.

PriceLens informs monetary roles and provenance; ValuSee informs field-level gaps;
Q-calculator/McD-saver inform the separation of candidate plans from actual quotes.
This module is an original implementation, not an imported upstream runtime.
"""
import hashlib
import json
import re
from .offer_identity import deduplicate_offers, deduplicate_gaps
from .benefit_semantics import included_benefits, reward_details as _reward_details
from .offer_rules import offer_rules
from .offer_capture import offer_capture


def _observed_reward_supported(row):
    """Only a pixel-bound non-cash OCR reward may bypass verified cash facts."""
    bounds=row.get('evidence_bounds');ref=row.get('evidence_ref');observed=row.get('observed_reward') or {}
    text=row.get('source_text') or row.get('text') or ''
    if (row.get('verification')!='image_observed' or row.get('evidence_origin')!='saved_image_ocr'
            or row.get('evidence_binding') not in {'ocr_reward_region','ocr_benefit_region'} or row.get('kind') not in {'POINTS','COINS'}
            or not isinstance(ref,str) or not ref or ref not in (row.get('evidence_refs') or [])
            or not isinstance(bounds,list) or len(bounds)!=4 or not all(type(v) is int for v in bounds)
            or not (0<=bounds[0]<bounds[2] and 0<=bounds[1]<bounds[3])
            or not isinstance(text,str) or row.get('condition')!=text):
        return False
    parsed=_reward_details(row,text)
    if row.get('evidence_binding') == 'ocr_benefit_region':
        return parsed['direction'] == 'redemption' and not included_benefits(text)
    if (type(observed.get('quantity')) is not int or observed['quantity']<0
            or observed.get('unit') not in {'积分','天猫积分','京豆','淘金币'}):
        return False
    return (parsed['quantity'],parsed['unit'])==(observed['quantity'],observed['unit'])


def offer_ledger(offers, platform=None, product=None, shop=None):
    rows=[]
    for source in offers:
        observed_reward=_observed_reward_supported(source)
        if source.get('verification') != 'image_verified' and not observed_reward:
            continue
        row=dict(source)
        text=str(row.get('text') or row.get('source_text') or '')
        kind=row.get('kind')
        # Keep the complete condition in the fact, but never present interest,
        # future coupons, points or membership perks as this basket's cash saving.
        semantics=' '.join(str(row.get(k) or '') for k in ('text','source_text','label','condition','type'))
        # A combined price notice belongs in offer_rules, never in earned rewards.
        if included_benefits(text):
            continue
        reward = _reward_details(row, text)
        benefit=('coin_redemption' if reward['direction'] == 'redemption' else
                 'points' if kind in {'POINTS','COINS'} or re.search(r'积分|淘金币|京豆',semantics) else
                 'financing_benefit' if re.search(r'息费|贴息|利息|分期服务费',semantics) else
                 'later_reward' if re.search(r'返现|返利|返红包|返.{0,8}券',semantics) else
                 'gift' if kind == 'GIFT' or re.search(r'赠品|赠送|赠礼',semantics) else
                 'membership_benefit' if kind == 'PERCENT_DISCOUNT' and re.search(r'开通|入会|会员',semantics) else
                 'unconfirmed_benefit' if kind == 'PERCENT_DISCOUNT' and re.fullmatch(r'\s*\d+(?:\.\d+)?折\s*',text) and not row.get('condition') else
                 'cash_discount')
        state=row.get('state')
        claim={'CLAIMED':'claimed','CLAIMABLE':'claimable','SOLD_OUT':'unavailable','EXPIRED':'unavailable'}.get(state,'unknown')
        applied=('cart' if row.get('application') == 'applied' and row.get('applied_in') == 'cart' else
                 'detail_display' if row.get('application') == 'applied' else 'unconfirmed')
        identity=[platform,shop,product,row.get('scope'),text,row.get('offer_id')]
        row.update(fact_id=hashlib.sha256(json.dumps(identity,ensure_ascii=False).encode()).hexdigest()[:20],
                   platform=source.get('platform') or platform,product=source.get('product') or product,
                   shop=source.get('shop') or shop,benefit_type=benefit,
                   claim_status=claim,application_basis=applied,
                   eligibility='unavailable' if row.get('available') is False else 'unconfirmed',
                   source_text=text,evidence_refs=list(dict.fromkeys(row.get('evidence_refs') or [row.get('evidence_ref')])) )
        if benefit != 'cash_discount':
            row.update(amount_minor=None,threshold_minor=None,percent_off=None,application_basis='not_cash')
            row['reward'] = _reward_details(row, text)
            if observed_reward and row['reward']['status']=='credited':
                row['reward']['status']='unknown'
        rows.append(row)
    return deduplicate_offers(rows)


def cart_promotions(cart, evidence_ref=None):
    """Structured 满减 rows read from the cart image.

    The observed basket total is already the platform's own result, so applied
    reductions are explained beside it and never subtracted again. Rows whose
    threshold is not met are reported with their gap, not as savings.
    """
    found=cart.get('threshold_promotions') or {}
    items=[]
    for row in found.get('promotions',[]):
        rule=row.get('rule') or {}
        gap=row.get('gap') or {}
        items.append({'text':row.get('text'),'kind':row.get('kind') or 'THRESHOLD',
            'status':{'applied':'threshold_met','gap':'threshold_not_met'}.get(row.get('status'),'listed'),
            'every':rule.get('every'),'threshold_minor':rule.get('threshold_minor'),
            'threshold_items':rule.get('threshold_items'),'reduction_minor':rule.get('reduction_minor'),
            'applied_minor':row.get('applied_minor'),
            'gap_minor':gap.get('gap_minor'),'gap_items':gap.get('gap_items'),'gap_saving_minor':gap.get('saving_minor'),
            'region':row.get('region'),'verification':row.get('verification'),
            'evidence_ref':row.get('evidence_ref') or evidence_ref,'evidence_bounds':row.get('evidence_bounds'),
            'counted_in_baseline':('platform_total' if row.get('status')=='applied' else False)})
    summary=[{'text':s.get('text'),'amount_minor':s.get('amount_minor'),'verification':s.get('verification'),
              'evidence_ref':s.get('evidence_ref') or evidence_ref,'evidence_bounds':s.get('evidence_bounds')}
             for s in found.get('discount_summary',[])]
    if not found:
        status='not_read'
    elif items or summary:
        status='recorded'
    else:
        status='none_visible'
    return {'status':status,'evidence_ref':evidence_ref if found else None,'items':items,
            'discount_summary':summary,'discount_total_minor':found.get('discount_total_minor'),
            'basis':'cart_image','subtracted_from_baseline':False}


def purchase_report(target, *, quote_verified=False):
    cart=target.get('cart') or {}
    basket=cart.get('quote_scope')=='user_selected_cart'
    detail=target.get('detail_facts') or {}
    ledger=offer_ledger(target.get('offers',[]),target.get('platform'),
                        (detail.get('title') or target.get('title')) if basket else cart.get('title') or target.get('title'),
                        detail.get('shop') if basket else cart.get('shop') or detail.get('shop'))
    # A caller must pass the cart gate. A plausible amount or a coupon marked
    # AUTO_APPLIED cannot grant verification by itself.
    amount=cart.get('basket_total_minor') if basket else cart.get('target_total_minor')
    verified=bool(quote_verified and type(amount) is int and amount>=0 and target.get('cart_frame_ref'))
    baseline={'id':'current_selection','label':'按当前选择购买','status':'verified' if verified else 'pending',
              'amount_minor':amount if verified else None,'price_basis':'cart_selected_total',
              'evidence_ref':target.get('cart_frame_ref'),'observed_at':target.get('cart_observed_at'),
              'product':cart.get('title'),'configuration':cart.get('expected_spec') or cart.get('spec'),
              'quantity':cart.get('quantity'),'shop':cart.get('shop'),
              'checkout_label':cart.get('checkout_label'),'checkout_condition':cart.get('checkout_condition'),
              'extra_spend_minor':0,'savings_minor':None}
    if basket:
        baseline.update(label='你勾选的待结算商品合计',price_basis='user_selected_cart_total',product=None,
                        configuration=None,quantity=None,shop=None,selected_count=cart.get('selected_count'),
                        items=cart.get('selected_items',[]),item_details_complete=cart.get('item_details_complete',False),
                        observing=target.get('cart_observing',False))
    opportunities=[]
    for row in ledger:
        if (row['benefit_type']!='cash_discount' or row['application_basis']!='unconfirmed'
                or row['eligibility']=='unavailable'):
            continue
        opportunities.append({'id':row['fact_id'],'label':row.get('label') or row['source_text'],
            'status':'conditions_pending','amount_minor':None,'savings_minor':None,
            'condition':row.get('condition') or row['source_text'],
            'evidence_refs':row['evidence_refs'],
            'missing':['适用本次规格和账户的条件','是否已包含在当前合计','方案实际价格'],
            'execution':'not_available'})
    gaps=[{**g,'blocks_cart_quote':False,'severity':'supplemental'}
          for g in target.get('offer_missing_information',[])]
    gaps += [{**g,'blocks_cart_quote':True,'severity':'blocking'} for g in target.get('cart_missing_information',[])]
    rules=offer_rules(target.get('offer_rules',[]),[*ledger,*target.get('offers',[])])
    return {'version':1,'baseline':baseline,'offer_ledger':ledger,'offer_rules':rules,
            'offer_capture':offer_capture(target),
            'cart_promotions':cart_promotions(cart,target.get('cart_frame_ref')),
            'opportunities':opportunities[:2],'additional_opportunity_count':max(0,len(opportunities)-2),
            'benefits':[r for r in ledger if r['benefit_type']!='cash_discount'],
            'missing_information':deduplicate_gaps(gaps),'trial_status':'not_started'}
