"""Expose saved JD tab evidence independently of the offer amounts it contains."""

TABS = ('已享受优惠', '可再享优惠', '开通立享')


def _list(value):
    return value if isinstance(value, list) else []


def offer_capture(target):
    if target.get('platform') != 'JD':
        return None
    coverage = target.get('offer_tab_coverage')
    coverage = coverage if isinstance(coverage, dict) else {}
    evidence = [row for row in _list(target.get('offer_evidence'))
                if isinstance(row, dict) and isinstance(row.get('ref'), str) and row['ref']]
    # One saved frame cannot simultaneously prove two selected tabs.
    selected = {}
    for row in evidence:
        if row.get('tab_selection_verified') is True and row.get('tab') in TABS and row.get('ref'):
            selected.setdefault(row['ref'], set()).add(row['tab'])
    rows = []
    for name in TABS:
        refs, routes_complete = set(), []
        for route, group in coverage.items():
            if not isinstance(group, dict):
                routes_complete.append(False)
                continue
            listed = group.get('evidence_refs') or {}
            listed = _list(listed.get(name)) if isinstance(listed, dict) else []
            matches = {row['ref'] for row in evidence
                       if row.get('ref') in listed and row.get('tab') == name
                       and row.get('tab_selection_verified') is True
                       and row.get('route') == route + ' / ' + name
                       and row.get('scope', 'detail') == 'detail'
                       and len(selected.get(row['ref'], set())) == 1}
            visited = name in _list(group.get('visited')) and name in _list(group.get('expected'))
            if visited:
                refs.update(matches)
            routes_complete.append(bool(visited and matches and name in _list(group.get('completed'))
                                        and set(_list(group.get('expected'))) == set(TABS)))
        rows.append({'name': name, 'status': 'saved' if refs else 'unverified',
                     'completed': bool(refs and routes_complete and all(routes_complete)),
                     'evidence_refs': sorted(refs)})
    complete = all(row['completed'] for row in rows)
    status = 'complete' if complete else 'partial' if any(row['status'] == 'saved' for row in rows) else 'unverified'
    reason = ('三个页签均已保留选中截图并完成浏览' if complete else
              '未保留逐页签核验记录' if not coverage else '仍有页签未保存选中截图或未完成浏览')
    return {'platform': 'JD', 'status': status, 'reason': reason, 'tabs': rows}
