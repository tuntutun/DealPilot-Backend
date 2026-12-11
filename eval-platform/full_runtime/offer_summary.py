import guided_pages as pages
from guided_offer_recovery import pending_source_text

def offer_summary(readings, target):
    parts = [r for key, r in readings.items() if key == 'offers' or key.startswith('offers:')]
    detail = readings.get('detail') or {}
    subsidies = (detail.get('facts') or {}).get('subsidy_offers') or []
    benefits = (detail.get('facts') or {}).get('benefit_offers') or []
    subsidy_issues = (detail.get('facts') or {}).get('subsidy_issues') or []
    if not parts and not subsidies and not subsidy_issues and not benefits:
        return {}
    scopes = {e['ref']: e.get('scope', 'detail') for e in target.get('offer_evidence', [])}
    parts = [r for r in parts if not scopes.get(r['ref'], '').startswith('cart:') or
             scopes[r['ref']] == target.get('cart_offer_scope')]
    if not parts and not subsidies and not subsidy_issues and not benefits:
        return {'offers': [], 'state': 'unopened', 'note': ''}
    order = {e['ref']: i for i, e in enumerate(target.get('offer_evidence', []))}
    parts.sort(key=lambda r: order.get(r['ref'], len(order)))
    rows = {}
    for reading in parts:
        facts = reading.get('facts') or {}
        for item in facts.get('offers', []):
            row = rows.setdefault((item['text'], item.get('state')), {**item, 'evidence_refs': []})
            row['application'] = item.get('application') or pages.offer_application(item['text'])
            row['applied_in'] = 'cart' if scopes.get(reading['ref'], '').startswith('cart:') else 'detail_display'
            row['observed_at'] = reading.get('observed_at')
            if reading['ref'] not in row['evidence_refs']:
                row['evidence_refs'].append(reading['ref'])
    for item in subsidies+benefits:
        matching = [row for key,row in rows.items() if key[0] == item['text']]
        if matching:
            for row in matching:
                if detail['ref'] not in row['evidence_refs']:
                    row['evidence_refs'].append(detail['ref'])
            continue
        row = rows.setdefault((item['text'], item.get('state')), {**item, 'evidence_refs': [detail['ref']]})
        row['application'] = item.get('application') or pages.offer_application(item['text'])
        row['applied_in'] = 'detail_display'
        row['observed_at'] = detail.get('observed_at')
    issues = [issue for r in parts for issue in (r.get('facts') or {}).get('issues', [])] + subsidy_issues
    pending = sum(r['state'] == 'pending' for r in parts)
    if pending:
        status, note = 'pending', '优惠截图已保存，另有 %d 张正在识别' % pending
    elif target.get('offer_coverage') == 'partial' or any(r['state'] in {'unreadable', 'partial'} for r in parts):
        status, note = 'partial', '优惠采集未完整' if not rows else '已保留可见优惠，部分条款待补读'
    elif rows:
        status, note = 'read', '优惠明细'
    elif parts and all(r['state'] == 'empty' for r in parts):
        status, note = 'empty', '面板显示暂无可用优惠'
    else:
        status, note = 'unreadable', '优惠条件待核'
    if rows:
        note += '：' + '；'.join(dict.fromkeys(k[0] for k in rows))[:260]
    pending_subsidies = [i['text'] for i in subsidy_issues]
    if pending_subsidies:
        note += '；国补待核：' + '；'.join(dict.fromkeys(pending_subsidies))[:120]
    price = next((r.get('facts', {}).get('display_price') for r in reversed(parts)
                  if r.get('facts', {}).get('display_price') and not scopes.get(r['ref'], '').startswith('cart:')), None)
    unknowns = list(dict.fromkeys(s for r in parts for s in (r.get('facts') or {}).get('unknowns', [])))
    return {'offers': list(rows.values()), 'state': status, 'note': note, 'issues': issues,
            'offer_rules': [rule for r in parts for rule in (r.get('facts') or {}).get('offer_rules', [])],
            'display_price': price, 'unknowns': unknowns,
            'candidates':[o for r in parts for o in (r.get('facts') or {}).get('candidates',[])],
            'missing_information':[{**o,'source_text':pending_source_text({**o,'text':o.get('source_text')})}
                for r in parts for o in (r.get('facts') or {}).get('missing_information',[])] + [
                {'field': 'subsidy_offer', 'reason': i['reason'], 'evidence_ref': i['ref'], 'source_text': i.get('text'),
                 'scope': 'product_detail', 'blocks_cart_quote': False, 'suggested_action': 'confirm_subsidy_row'}
                for i in subsidy_issues]}
