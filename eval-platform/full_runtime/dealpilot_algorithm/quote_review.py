"""Cart quote acceptance and the user-facing explanation of a blocked review."""


def cart_review_gate(cart, review, expected_quantity, user_confirmed_identity=False):
    """Decide whether a reviewed cart total can be used as this platform's quote.

    Only facts the quote itself depends on can block it: the one selected target
    row, its quantity, the selected total and the product identity. A truncated
    cart title, a configuration the cart list does not show, or a subsidy label
    is recorded as unverified detail or as a price condition, never a blocker.
    The user, who chose the specification and added it to the cart, may confirm
    the identity; numbers always need evidence from the screenshot.
    """
    evidence = review.get('data') or {}
    quantity, total = cart.get('quantity'), cart.get('total_minor')
    blocking = []
    if review.get('status') not in {'SUCCESS', 'PARTIAL'}:
        blocking.append('独立复核未完成')
    if not (type(quantity) is int and quantity == expected_quantity and evidence.get('quantity_supported')):
        blocking.append('目标商品数量未证实为 %s 件' % expected_quantity)
    if not (type(total) is int and total >= 0 and evidence.get('total_supported')):
        blocking.append('购物车底部合计未读到或未获证据支持')
    if not (cart.get('target_found') and cart.get('selected_target_only') and cart.get('selected_count') == 1
            and evidence.get('selected_target_only')):
        blocking.append('尚未证实只勾选了本次目标商品')
    identity = ('REVIEW' if evidence.get('target_identity_supported')
                else 'USER' if user_confirmed_identity else None)
    if identity is None:
        blocking.append('购物车商品与所选商品是否同款尚未证实')
    unverified = list(dict.fromkeys([str(v) for v in (evidence.get('issues') or []) + (review.get('conflicts') or [])
                                     + (review.get('missing_fields') or []) if str(v).strip()]))
    return {'passed': not blocking, 'blocking': blocking, 'identity_source': identity,
            'unverified': unverified, 'verdict': evidence.get('verdict')}


def cart_review_feedback(cart, review, gate=None):
    evidence = review.get('data') or {}
    conflicts = list(dict.fromkeys(review.get('conflicts') or []))
    missing = list(dict.fromkeys(review.get('missing_fields') or []))
    issues = list(dict.fromkeys(evidence.get('issues') or []))
    category = ('CONFLICT' if conflicts or evidence.get('verdict') == 'CONFLICT' else
                'INSUFFICIENT' if evidence.get('verdict') == 'INSUFFICIENT' else 'UNCONFIRMED')
    confirmed = []
    if cart.get('target_found') and evidence.get('target_identity_supported'):
        confirmed.append('目标商品身份已确认')
    if cart.get('selected_target_only') and cart.get('selected_count') == 1 and evidence.get('selected_target_only'):
        confirmed.append('仅勾选目标商品')
    quantity, total = cart.get('quantity'), cart.get('total_minor')
    if type(quantity) is int and quantity > 0 and evidence.get('quantity_supported'):
        confirmed.append('数量 %s 件' % quantity)
    if type(total) is int and total >= 0 and evidence.get('total_supported'):
        confirmed.append('购物车合计 ¥%s.%02d' % (format(total // 100, ','), total % 100))
    if gate is not None:
        # Show only what actually stops the quote. Details that do not change the
        # price (truncated titles, unlisted configuration) stay out of the way;
        # the reviewer's reasons are kept only when the identity itself is open.
        identity_open = gate.get('identity_source') is None
        issues = list(gate.get('blocking') or [])
        conflicts = conflicts if identity_open else []
        missing = []
        category = 'CONFLICT' if identity_open and conflicts else 'UNCONFIRMED'
        if identity_open and len(issues) == 1:
            next_step = ('请在手机上确认购物车里勾选的就是你选的商品和规格；确认无误直接点继续即可，'
                         '如有不符请先在手机上改正，或在补充说明写明。当前草稿不会用于平台切换或最终报价。')
        else:
            next_step = ('请在手机购物车中只勾选本次商品、核对数量并让底部合计完整显示后继续，将重新截图复核。'
                         '当前草稿不会用于平台切换或最终报价。')
    else:
        # Prefer the reviewer's specific explanation. Only fill gaps when no reason
        # was supplied; a failed check must not invent conflicts or missing totals.
        if not (issues or missing or conflicts):
            checks = (('target_identity_supported', '目标商品身份尚未证实'),
                      ('configuration_supported', '完整配置尚未核实'),
                      ('quantity_supported', '数量尚未获得证据支持'),
                      ('total_supported', '购物车合计尚未获得证据支持'),
                      ('selected_target_only', '仅勾选目标商品尚未证实'))
            issues = [message for key, message in checks if not evidence.get(key)]
            if type(total) is not int or total < 0:
                issues.append('购物车合计尚未读到有效金额')
            if not issues:
                issues = ['复核未通过，暂未返回具体原因，请继续重新复核。']
        next_step = ('请在手机上核对并处理上述冲突' if category == 'CONFLICT' else '请在手机上展示待核实信息')
        next_step += '，并在补充说明中写明确认结果或本次商品要求，再继续重新截图复核。当前草稿不会用于平台切换或最终报价。'
    headline = {'CONFLICT': '当前报价存在待核对的冲突。',
                'INSUFFICIENT': '当前报价证据不足，需补充信息后重新复核。',
                'UNCONFIRMED': '当前报价尚未通过复核，需确认以下信息。'}[category]
    summary = review.get('summary') or ''
    if gate is not None and gate.get('identity_source') is not None:
        summary = ''  # The reviewer's prose is about details that no longer block.
    return {'category': category, 'headline': headline, 'summary': summary,
            'confirmed_facts': confirmed, 'issues': issues, 'missing_fields': missing,
            'conflicts': conflicts, 'next_step': next_step}


def cart_review_instructions(feedback):
    parts = [feedback['headline']]
    for key, label in (('confirmed_facts', '已确认'), ('issues', '复核说明'),
                       ('missing_fields', '待补证据'), ('conflicts', '冲突详情')):
        if feedback[key]:
            parts.append(label + '：' + '；'.join(feedback[key]) + '。')
    parts.append(feedback['next_step'])
    return '\n'.join(parts)
