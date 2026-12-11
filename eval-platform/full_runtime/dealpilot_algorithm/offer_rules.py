"""Scoped notices from saved offer images; never independent cash or rewards."""
import copy
import hashlib
import json
import re
from .benefit_semantics import included_benefits
from .offer_identity import canonical


def _kind(text):
    if re.search(r'不可叠加|不能叠加|不支持叠加|不叠加|不同享|二选一|互斥', text):
        return 'non_stackable'
    if included_benefits(text):
        return 'included_benefits'
    if re.search(r'预估|预计|参考价|以上(?:优惠|价格|金额).{0,50}仅供参考|以.{0,20}(?:结算|订单|实际).{0,12}为准', text):
        return 'price_estimate'
    if re.search(r'仅限|不参与|限新|适用范围|使用条件', text):
        return 'eligibility'
    return None


def _refs(row):
    return sorted({v for v in [row.get('evidence_ref'), *(row.get('evidence_refs') or [])]
                   if isinstance(v, str) and v})


def _bounds(value):
    return (isinstance(value, list) and len(value) == 4 and all(type(v) is int for v in value)
            and 0 <= value[0] < value[2] and 0 <= value[1] < value[3])


def _notice_identity(kind, text):
    compact = re.sub(r'\s+', '', text)
    if (kind == 'price_estimate' and re.fullmatch(
            r'以上优惠为系统根据可[享亨]活动/?优惠的预估值[，,]?查看详情惰?[>＞]?', compact)):
        return '以上优惠为系统根据可享活动优惠的预估值查看详情'
    return canonical(text)


def offer_rules(observed, ledger):
    """Keep the scope in the original notice, not the model's whole-platform scope."""
    candidates = []
    for item in observed or []:
        text = str(item.get('source_text') or item.get('text') or '').strip()
        kind = _kind(text)
        refs = _refs(item)
        verified = item.get('verification') == 'image_verified'
        bound_observation = (item.get('verification') == 'image_observed'
                             and item.get('evidence_origin') == 'saved_image_ocr'
                             and item.get('evidence_binding') == 'ocr_offer_rule_region')
        if (not kind or kind != item.get('kind') or not refs or not _bounds(item.get('evidence_bounds'))
                or not (verified or bound_observation)):
            continue
        candidates.append(copy.deepcopy({**item, 'source_text': text}))
    # Older records saved section notices only inside a verified coupon. Extract
    # the visible clause, retaining that coupon's original source references.
    for row in ledger:
        if row.get('verification') != 'image_verified':
            continue
        text = str(row.get('source_text') or row.get('text') or '')
        for clause in re.split(r'[；;。\n]', text):
            kind = _kind(clause)
            if kind != 'non_stackable' and not included_benefits(clause):
                continue
            refs = _refs(row)
            if not refs:
                continue
            candidates.append({'kind': kind, 'source_text': clause.strip(),
                'scope_label': '店铺优惠' if re.search(r'店[铺鋪]优惠', clause) else '该区域优惠',
                'verification': 'image_verified', 'evidence_ref': row.get('evidence_ref') or refs[0],
                'evidence_refs': refs, 'evidence_bounds': row.get('evidence_bounds'),
                'evidence_regions': copy.deepcopy(row.get('evidence_regions') or []),
                'evidence_origin': 'verified_offer_clause'})
    grouped = {}
    for row in candidates:
        text, kind = row['source_text'], row['kind']
        row['scope'] = 'display_price' if kind in {'included_benefits', 'price_estimate'} else 'section'
        row['scope_label'] = ('店铺优惠' if re.search(r'店[铺鋪]优惠', text) else
                              row.get('scope_label') or ('当前展示价' if row['scope'] == 'display_price' else '该区域优惠'))
        applies = row.get('applies_to_text')
        row['applies_to_text'] = (applies if isinstance(applies, str) and applies in text else
                                  '以下优惠' if '以下优惠' in text else '适用范围以该区域原文为准')
        key = (kind, row['scope'], canonical(row['scope_label']), canonical(row['applies_to_text']),
               _notice_identity(kind, text))
        entry = grouped.setdefault(key, {**row, 'evidence_refs': [], 'evidence_regions': [], 'source_variants': []})
        entry['evidence_refs'] = sorted(set(entry['evidence_refs']) | set(_refs(row)))
        variant = {key: copy.deepcopy(row[key]) for key in ('source_text', 'scope', 'scope_label', 'applies_to_text',
                   'verification', 'evidence_ref', 'evidence_refs', 'evidence_bounds', 'coordinate_space') if key in row}
        if variant not in entry['source_variants']:
            entry['source_variants'].append(variant)
        regions = list(row.get('evidence_regions') or [])
        if row.get('evidence_ref') and _bounds(row.get('evidence_bounds')):
            regions.append({'ref': row['evidence_ref'], 'bounds': row['evidence_bounds'], 'coordinate_space': 'pixels'})
        for region in regions:
            if region not in entry['evidence_regions']:
                entry['evidence_regions'].append(copy.deepcopy(region))
        entry['id'] = hashlib.sha256(json.dumps(key, ensure_ascii=False).encode()).hexdigest()[:20]
    return list(grouped.values())
