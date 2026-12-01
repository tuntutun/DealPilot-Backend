"""Frozen 0.5.88 projection fingerprint for evidence-proven cache migration.

Copied from 5e36dd4's offer_interpretation.py. Never use this grouping for new
output. Rule retrieval is empty here because v1 explicitly excludes its results
from the fingerprint. This module has no model or device calls.
"""
import copy
import hashlib
import json
import re
import unicodedata
from decimal import Decimal
from difflib import SequenceMatcher

VERSION = 1

def retrieve(*args):
    return []

def compact(value):
    return re.sub(r'[\W_]+', '', unicodedata.normalize('NFKC', str(value or '')).lower())

def numbers(value):
    # Compare decimals as numbers, without converting currency to float.
    return {str(Decimal(n).normalize()) for n in re.findall(r'\d+(?:\.\d+)?', str(value or ''))}

def text_of(row):
    return str(row.get('source_text') or row.get('text') or row.get('condition') or '').strip()

def same_offer(left, right):
    a, b = text_of(left), text_of(right)
    if not a or not b or numbers(a) != numbers(b):
        return False
    for field in ('product', 'shop', 'coupon_id', 'applied_in'):
        if left.get(field) and right.get(field) and left[field] != right[field]:
            return False
    ar, br = left.get('reward') or {}, right.get('reward') or {}
    for field in ('quantity', 'unit', 'direction', 'quantity_basis'):
        if ar.get(field) and br.get(field) and ar[field] != br[field]:
            return False
    # A positive term never absorbs its negated or incompatible counterpart.
    negatives = ('不参与', '不可', '不能', '不支持', '仅限', '不可叠加')
    if {w for w in negatives if w in a} != {w for w in negatives if w in b}:
        return False
    for field in ('state', 'scope', 'stacking'):
        av, bv = left.get(field), right.get(field)
        if av not in (None, 'UNKNOWN') and bv not in (None, 'UNKNOWN') and av != bv:
            return False
    return compact(a) == compact(b) or SequenceMatcher(None, compact(a), compact(b)).ratio() >= .9

def evidence_refs(row):
    return list(dict.fromkeys([v for v in [row.get('evidence_ref'), *row.get('evidence_refs', [])] if v]))

def discount_total(report):
    """Only use the cart's displayed total saving, never sum its component rows."""
    cart = report.get('cart') or {}
    promotions = cart.get('threshold_promotions') or {}
    total = promotions.get('discount_total_minor')
    if type(total) is not int or total < 0:
        return None
    current_ref = report.get('cart_frame_ref')
    for row in promotions.get('discount_summary', []):
        if row.get('evidence_ref') != current_ref or row.get('amount_minor') != total:
            continue
        match = re.search(r'共[减減滅]\s*[¥￥]?\s*(\d+(?:\.\d{1,2})?)(?![\d.])', text_of(row))
        if match and Decimal(match[1])*100 == total:
            return total
    return None

def build(report):
    purchase = report.get('purchase') or {}
    base = purchase.get('baseline') or {}
    rows = []
    # The ledger has verified offers AND explicitly unconfirmed observations.
    for item in purchase.get('offer_ledger') or report.get('offers') or []:
        if not text_of(item):
            continue
        prior = next((r for r in rows if same_offer(r, item)), None)
        if prior:
            prior['evidence_refs'] = list(dict.fromkeys(evidence_refs(prior) + evidence_refs(item)))
            prior['source_variants'].append(text_of(item))
        else:
            rows.append({**copy.deepcopy(item), 'source_variants': [text_of(item)]})
    sources = []
    for row in rows:
        original = text_of(row)
        reward = row.get('reward') or {}
        kind = row.get('benefit_type') or 'offer'
        section = 'rewards' if kind in {'points', 'gift', 'later_reward'} or reward.get('unit') in {'京豆', '积分', '淘金币', '天猫积分'} else 'opportunities'
        if row.get('application') == 'applied' or row.get('applied') == 'APPLIED':
            section = 'applied'
        elif re.search(r'限购|超出.*数量', original):
            section = 'restrictions'
        identity = [original, *[row.get(k) for k in ('product', 'shop', 'coupon_id', 'scope', 'state', 'applied_in')],
                    reward.get('direction'), reward.get('quantity_basis')]
        source_id = 'offer-' + hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()[:16]
        sources.append({'id': source_id, 'section': section, 'text': original,
                        'title': row.get('label') or row.get('display', {}).get('title') or '已观测优惠',
                        'verification': row.get('verification'), 'application': row.get('application'),
                        'applied_in': row.get('applied_in'), 'reward': reward,
                        'product': row.get('product'), 'shop': row.get('shop'),
                        'evidence_refs': evidence_refs(row), 'originals': row['source_variants']})
    for row in report.get('offer_rules') or purchase.get('offer_rules') or []:
        original = text_of(row)
        if original and not any(compact(s['text']) == compact(original) for s in sources):
            sources.append({'id': 'rule-' + hashlib.sha256(original.encode()).hexdigest()[:16],
                            'section': 'restrictions', 'text': original, 'title': '使用限制',
                            'evidence_refs': evidence_refs(row), 'originals': [original]})
    observed_at = base.get('observed_at') or report.get('cart_observed_at') or next(
        (r.get('observed_at') for r in rows if r.get('observed_at')), None)
    rules = retrieve(report.get('platform'), ' '.join(s['text'] for s in sources), observed_at) if observed_at else []
    bean_rule = next((r for r in rules if r.get('rate_minor_per_point') is not None), None)
    for source in sources:
        reward = source.get('reward') or {}
        quantity = reward.get('quantity')
        if (bean_rule and reward.get('unit') == '京豆' and type(quantity) is int and quantity >= 0
                and source.get('verification') == 'image_verified'):
            source['rule_reference_value'] = {
                'amount_minor': quantity * bean_rule['rate_minor_per_point'], 'rule_id': bean_rule['id'],
                'label': ('按页面最高数量折算，实际到账为准；' if reward.get('quantity_basis') == 'up_to' else '') +
                         '按通用比例折算；不计入本单省钱，不代表可立即使用',
            }
    return {
        'version': VERSION, 'platform': report.get('platform'),
        'baseline': {'amount_minor': base.get('amount_minor') if base.get('status') == 'verified' else None,
                     'savings_minor': discount_total(report) if base.get('status') == 'verified' else None,
                     'evidence_ref': report.get('cart_frame_ref')},
        'identity': {'status': 'unknown', 'reason': '优惠与购物车是否为同一商品、规格仍待核实'},
        'sources': sources, 'rules': rules,
        'coverage': report.get('offer_coverage') or report.get('offer_status'),
        'additional_savings_minor': None,
        'membership': '尚未核实会员费用和本单额外优惠，暂不能判断是否值得开通或几单回本。',
        'detail_product': (report.get('detail_facts') or {}).get('title') or report.get('title'),
        'cart_items': base.get('items') or (report.get('cart') or {}).get('selected_items') or [],
    }

def fingerprint(report):
    data = build(report)
    # A corpus update must not rewrite historical conclusions or trigger calls
    # just because an old task is opened. Keep the rule snapshot in the result.
    data.pop('rules', None)
    for source in data['sources']:
        source.pop('rule_reference_value', None)
    # Role output, polling and re-entering the result never invalidate this key.
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
