"""Read qualified small-print statements without turning them into savings."""
import hashlib
import re
from guided_offer_regions import valid_records, canonical


def observed_rules(records, ref, dimensions):
    if not ref or not dimensions:
        return []
    width, height = dimensions.get('width'), dimensions.get('height')
    if type(width) is not int or type(height) is not int:
        return []
    rows = [r for r in valid_records(records) if r.get('source_frame_ref', ref) == ref
            and 0 <= r['bounds'][0] < r['bounds'][2] <= width
            and 0 <= r['bounds'][1] < r['bounds'][3] <= height]
    rules = []
    for row in rows:
        text = row['text'].strip()
        normalized = text.replace('鋪', '铺').replace('己计入', '已计入')
        if re.search(r'(?:以下|下列|本组).{0,8}优惠.{0,6}(?:不可|不支持|不能)叠加', normalized):
            kind, scope, applies = 'non_stackable', 'section', '以下优惠'
            label = '店铺优惠' if '店铺优惠' in normalized else '本区域优惠'
        elif re.search(r'(?:当前|本次).{0,10}(?:价格|券后价|到手价).{0,5}已计入', normalized):
            kind, scope, applies, label = 'included_benefits', 'display_price', '当前展示价', '当前展示价说明'
        elif (re.search(r'^以上(?:优惠|价格|金额).{0,50}(?:预估|仅供参考)', normalized)
              or re.search(r'^以上.{0,8}(?:预估|估算).{0,8}不代表最终(?:价格|金额)',normalized)):
            kind, scope, applies, label = 'price_estimate', 'section', '以上优惠', '本面板价格说明'
        else:
            continue
        identity = '\n'.join([kind, label, canonical(text)])
        rules.append({'id': hashlib.sha256(identity.encode()).hexdigest()[:20], 'kind': kind,
            'source_text': text, 'scope': scope, 'scope_label': label, 'applies_to_text': applies,
            'verification': 'image_observed', 'evidence_origin': 'saved_image_ocr',
            'evidence_binding': 'ocr_offer_rule_region', 'evidence_ref': ref, 'evidence_refs': [ref],
            'evidence_bounds': row['bounds'], 'coordinate_space': 'pixels'})
    return rules
