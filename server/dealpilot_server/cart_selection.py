"""Product evidence for a selected cart row. Never grant a write or infer a model number."""
import re


def contract(prompt, schema, *, assess_style=False):
    # The pinned kernel shares schema nodes across fields and stages. Build fresh
    # properties so the short query/unit constraints never affect other roles.
    props = {}
    for name, field in schema['properties'].items():
        if field['type'] == 'string':
            field = dict(field, maxLength={'query': 60, 'unit': 4}.get(name, 120))
        elif name == 'specs':
            field = dict(field, maxItems=8, items=dict(field['items'], maxLength=120))
        props[name] = field
    prompt = prompt.replace('specs逐项抄录选中的颜色、尺码、版本、包装等原文', 'specs逐项读取已选的颜色、尺码、版本、包装等实际属性')
    prompt = prompt.replace('检索词保留品牌、型号和能区分版本的关键词。', '').replace(
        '检索词使用有依据的品牌、品类和关键已选规格', '检索词只用有依据的品牌和品类')
    prompt += (
        '本轮核对购物车已选规格。商品可以没有型号。已确认商品和所选规格时，即使没有款号，'
        '也要返回结果，modelKnown=false，item 填核心品名。'
        '仅因缺少型号不要请求详情。不同品类的规格维度和写法可以不同，按当前商品实际已选项填写。'
        'selected 为空时仍须看第二张图的选中框或已选摘要，不能使用默认值。'
        'query 是跨平台搜索短词，只用品牌、商品系列或主型号、核心品名，尽量用两三个词。'
        '不要带已选规格、颜色分类中的货号、尺码、容量、口味、套装、数量、促销词或堆叠卖点。'
        '保留能区分商品的代际，例如手机的 Pro。款号仍记录在 item，specs 保留区分商品的已选值和货号，剔除同一按钮上的选购建议或营销语。'
        '例如已选「43 尺码偏小建议拍大半码」记为「43」，不得按建议换码。不能拆清时保留原文。'
        'specs 至多8项，每项及其他文本至多120字，query 至多60字，unit 至多4字，理由简短。')
    if assess_style:
        props['styleConfirmed'] = {'type': 'boolean'}
        prompt += (
            'styleConfirmed 指无款号也能核实具体商品。仅在 modelKnown=false、已选项清晰，且有核心品名、'
            '版型或系列、材质、图案等可区分具体款式的证据时为真，在 reason 写出依据。'
            '只有品牌、泛称、颜色尺码、相似外观，或型号是关键但被截断、代际不清、有冲突时均为假。')
    return prompt, dict(schema, properties=props, required=list(props))


def field_error(output, schema):
    """Return only a trusted field name. Never log model-provided keys or values."""
    if not isinstance(output, dict):
        return 'structure'
    for key, field in schema['properties'].items():
        if key == 'nextAction':  # handled separately by the tool planner
            continue
        value = output.get(key)
        kind = field['type']
        if kind == 'string':
            if (not isinstance(value, str) or len(value) > field['maxLength']
                    or 'enum' in field and value not in field['enum']):
                return key
        elif kind == 'array':
            if (not isinstance(value, list) or len(value) > field['maxItems']
                    or any(not isinstance(s, str) or len(s) > field['items']['maxLength'] for s in value)):
                return key
        elif ((kind == 'integer' and type(value) is not int)
              or (kind == 'boolean' and type(value) is not bool)):
            return key
    return 'structure'


def source_result(output):
    """Use an existing product name when a model-less item has blank identifiers."""
    if (not isinstance(output, dict) or output.get('modelKnown') is not False
            or output.get('origin') != 'selected' or not output.get('specs')
            or not all(isinstance(output.get(k), str) for k in ('name', 'item', 'query'))):
        return output
    name = output['name'].strip()
    if (not 2 <= len(name) <= 60 or re.search(r'…|\.\.|[¥￥]|下单|支付|购买|领券|搜索|补贴|链接', name)):
        return output
    return dict(output, item=output['item'] if output['item'].strip() else name,
                query=output['query'] if output['query'].strip() else name)


def product_query(query, selection):
    """Drop selected options echoed in the short query, without altering the evidence."""
    options = set()
    item = selection['item'].strip()
    for spec in selection['specs']:
        label, _, value = spec.replace('：', ':').rpartition(':')
        value = value.strip()
        # Some option labels repeat the product model before the actual choice.
        # A code in a colour label identifies the colourway, not the whole line.
        if item and '色' not in label and item.casefold() in value.casefold():
            value = re.sub(re.escape(item), ' ', value, flags=re.I).strip()
        else:
            options.add(spec.strip())
        options.add(value)
        for part in re.split(r'[\s/／、，,；;+＋]+', value):
            options.add(part)
            # A colour ID and its display name can be joined as "001-黑色".
            options.add(re.sub(r'^\d+-(?=[一-鿿])', '', part))

    def option_pattern(word):
        if re.fullmatch(r'\d+(?:\.\d+)?(?:-\d+)?码?', word):
            return re.escape(word.removesuffix('码')) + '码?'
        storage = re.fullmatch(r'(?:(\d+)(?:GB?)?[+＋])?(\d+)([GT])B?', word, re.I)
        if storage:
            ram, size, unit = storage.groups()
            return (ram + r'(?:GB?)?[+＋]' if ram else '') + size + unit + 'B?'
        return re.escape(word)

    # Match entire codes only. A size like 43 must not damage X143 or 43-405.
    def clean(text):
        for word in sorted(filter(None, options), key=lambda part: (-len(part), part)):
            pattern = r'(?<![a-z0-9.+-])' + option_pattern(word) + r'(?![a-z0-9.+-])'
            text = re.sub(pattern, ' ', text, flags=re.I)
        return ' '.join(text.split()).strip(' /／、，,；;+＋')

    short = clean(query)
    if short:
        return short
    # If the model supplied only a variant, fall back to the validated product name.
    for field in ('name', 'item'):
        name = selection[field].strip()
        if 2 <= len(name) <= 60 and not re.search(r'…|\.\.|[¥￥]|下单|支付|购买|领券|搜索|补贴|链接', name):
            short = clean(name)
            if short:
                return short
    return query.strip()


def validate_selection(output, context, action, *, assess_style=False):
    """Accept a verified selection without requiring a model number."""
    from dealpilot_algorithm.floating_compare import CartReadError, validate

    style = False
    if assess_style and isinstance(output, dict) and 'styleConfirmed' in output:
        output = output.copy()
        style = output.pop('styleConfirmed')
        if type(style) is not bool:
            raise ValueError('invalid style')
    output = source_result(output)
    base = output.get('query') if isinstance(output, dict) else None
    # A truncated identifier may be reduced to a brand by the kernel. Never
    # carry a style verdict across that fallback.
    original = (output.get('name'), output.get('item')) if isinstance(output, dict) else None
    try:
        result = validate('selection', output, context)
    except CartReadError as exc:
        # Legacy clients can explicitly ask for more title evidence. Preserve
        # their retry for a truncated identifier, but never require a model.
        if (action == 'READ_TITLE' or context.get('secondLook') or
                not (str(exc) == 'model_unknown' or str(exc) == 'short_identity' and action == 'CONFIRM')):
            raise
        # The kernel gates its conservative name + specs search on secondLook.
        # Apply that rule locally, without changing the model's observation
        # count, making another request, or skipping any evidence checks.
        result = validate('selection', output, dict(context, secondLook=True))
    # cart_identity may append specs on a second look. Keep its validated
    # brand fallback for truncated identities, never the appended options.
    if original != (result['name'], result['item']):
        result['query'] = result['item']
    else:
        result['query'] = base.strip()
    if (style and not result['modelKnown'] and result['reason'].strip()
            and original == (result['name'], result['item']) and not re.search(r'…|\.\.', result['item'])):
        result['styleConfirmed'] = True
    return result


def identified(source):
    return not source.get('needsEvidence') and (
        source.get('modelKnown') is True or source.get('styleConfirmed') is True)


def match_prompt(prompt):
    prompt = (prompt.replace('型号、版本、容量、套装、数量缺一不能宣称等价', '适用的款式和关键规格缺一不能宣称等价')
              .replace('按型号、代际、关键配置判断 identity', '按具体款式和适用的关键属性判断 identity'))
    return prompt + (
        '来源已依据款式核实，没有明确款号。用能区分具体商品的品名、系列、版型、材质、图案和已选规格判断，'
        '无需虚构型号。仅凭相似图片、颜色或尺码不能证明同款。关键代际或配置不明仍须判为待核。'
        '列表缺少信息可留待选规格时核对。明确冲突标 skip，证据充分但有非关键差异标 near 并说明。')


def match_contract(stage, source, *, image_match=False, allow_gaps=False):
    """Only the provider sees indices. The phone and the pinned validator use bound text."""
    from dealpilot_algorithm.floating_compare import model_contract

    prompt, _ = model_contract(stage)
    _, schema = model_contract(stage, mapped=True)
    props = dict(schema['properties'])
    dimension = props['dimensions']['items']
    fields = dimension['properties']
    indexed = dict(sourceIndex=dict(type='integer', enum=list(range(1, len(source['specs']) + 1)) or [1]),
                   targetIndex=dict(type='integer', enum=list(range(9))),
                   alsoTargetIndex=dict(type='integer', enum=list(range(9))),
                   verdict=fields['verdict'], evidence=fields['evidence'])
    # alsoTargetIndex is optional: older answers without it stay valid.
    props['dimensions'] = dict(type='array', items=dict(dimension, properties=indexed,
                                                        required=[k for k in indexed if k != 'alsoTargetIndex']))
    prompt += (
        '按型号、代际、关键配置判断 identity，取 same、different、unknown、conflict，并给出可见依据。'
        '店名、销量、价格、相似图片都不能单独证明同款。按实际商品判断适用属性，勿要求无关属性。'
        'specs 只列目标实际规格值，每项一次，至多8项。营销语、选码建议不改变实际选择，不能根据建议换码。'
        '对 source.specs 每项独立判断一次，按顺序输出 dimensions。sourceIndex 是原规格序号，'
        'targetIndex 是本次输出 specs 中的对应序号，均从1开始，不是界面按钮编号。无对应项填0。'
        '两个平台拆分方式可能不同：原规格一项同时对应目标两项时（如原规格把货号和颜色写在一起，'
        '目标分成货号、颜色两组），targetIndex 填第一项、alsoTargetIndex 填第二项，两项都要逐一核对；'
        '否则 alsoTargetIndex 填0。多个原规格也可以对应同一目标项。'
        '不要复述原规格。根据图片、选中标志和规格表判断实际含义，写法不同仍可等价。'
        '每项 evidence 写可见依据，verdict 为 equal 等价、different 有差异、unknown 无法确认、'
        'conflict 明确冲突。缺货、换码、错款或关键属性冲突必须 skip。证据不足不得标 same。'
        'reason 写明具体差异或无法确认的属性。')
    if allow_gaps:
        prompt = prompt.replace('specs为和原选择逐项对应的候选规格原文', 'specs列出目标实际选中的全部规格原文')
        prompt += (
            ' 一方没有对应属性时，保留目标实际选中的所有规格。按 near 核价，reason 写明哪边缺哪项和实际所选。'
            '来源未提供的属性填 missingSpec。目标确实没有对应属性时仍为该 sourceIndex 给出 targetIndex=0、'
            'verdict=different，并在 evidence 写明目标不提供该项的可见依据。'
            '目标少选、遮挡、看不清或尚未读完填 unknown，不能报为缺项。明确错款、指定规格不符或无货必须 skip。')
    if stage == 'preadd':
        prompt += (' 本次只看真实选中状态，逐项与来源及 plan 比较。允许同义、换序或附加选购建议，'
                   '实际选项改变、无法证明仍与计划一致或不可买时 confirmed=false。')
    if image_match and stage in ('preadd', 'cart_match'):
        props.update(samePlan=dict(type='boolean'), planEvidence=dict(type='string', maxLength=120))
        prompt += (' 独立复核当前目标商品与 plan 是否仍是同一实际选择，另填 samePlan 和 planEvidence。'
                   '逐一核对目标商品、实际选中项及联动结果，包括来源缺失的属性。允许有证据的别名或拆分。'
                   'planEvidence 写当前已选依据，不能照抄计划。规格改变、另一件近似款或证据不足必须填 false。'
                   '来源与目标的跨平台差异不能替代这项核对。')
        if stage == 'cart_match':
            prompt += ' 购物车核对店铺和当前勾选行。若非计划中那一件商品或无法确认，match 选 skip。'
    return prompt, dict(schema, properties=props, required=list(props))


# Joins two target values that together answer one source value (e.g. 货号+配色 on Taobao,
# two groups on JD). Never part of a visible label; specs stay separate for the sheet checks.
JOINED = ' ＋ '


def _bind_dimensions(output, source, *, image_match=False):
    if not isinstance(output, dict) or not isinstance(output.get('specs'), list):
        raise ValueError('invalid dimensions')
    specs = output['specs']
    raw = output.get('dimensions')
    if (not isinstance(raw, list) or len(specs) > 8 or len(raw) > 8
            or any(not isinstance(value, str) or (not image_match and JOINED.strip() in value) for value in specs)):
        raise ValueError('invalid dimensions')
    pairs = {}
    for pair in raw:
        keys = {'sourceIndex', 'targetIndex', 'verdict', 'evidence'}
        if not isinstance(pair, dict) or pair.keys() not in (keys, keys | {'alsoTargetIndex'}):
            raise ValueError('invalid dimensions')
        i, j, k = pair['sourceIndex'], pair['targetIndex'], pair.get('alsoTargetIndex', 0)
        if (type(i) is not int or type(j) is not int or type(k) is not int or not 1 <= i <= len(source['specs'])
                or not 0 <= j <= len(specs) or not 0 <= k <= len(specs) or k and (not j or k == j)
                or i in pairs or not isinstance(pair['evidence'], str)):
            raise ValueError('invalid dimensions')
        target = specs[j-1] if j else ''
        if k:
            target += JOINED + specs[k-1]
        pairs[i] = dict(source=source['specs'][i-1], target=target,
                        evidence=pair['evidence'], verdict=pair['verdict'])
    return dict(output, dimensions=[pairs[i] for i in sorted(pairs)])


def _joined_specs(specs, dimensions):
    """The validator compares one target value per source value. Present a split pair as one."""
    joined = list(specs)
    for pair in dimensions:
        parts = pair['target'].split(JOINED)
        if len(parts) > 1 and all(p in joined for p in parts):
            joined = [s for s in joined if s not in parts] + [pair['target']]
    return joined


def _exact_selection(result):
    return (result.get('identity') == result.get('match') == 'same'
            and not result.get('needsEvidence') and bool(result.get('dimensions'))
            and all(p['verdict'] == 'equal' and p['target'].strip() and p['evidence'].strip()
                    for p in result['dimensions']))


def _aligned_plan(plan, audit):
    """Compare through numbered source dimensions, retaining the independent plan."""
    from dealpilot_algorithm.floating_compare import _contradiction

    if not (plan.get('equivalent') is True and audit.get('confirmed') is True
            and _exact_selection(plan) and _exact_selection(audit)):
        return plan
    before, now = plan['dimensions'], audit['dimensions']
    if len(before) != len(now):
        return plan
    # Both observations were sorted by sourceIndex. Translate only the labels
    # for individually verified pairs. Unmapped current specs stay unmatched.
    translated = []
    for expected, actual in zip(before, now):
        if expected['source'] != actual['source']:
            return plan
        if _contradiction(expected['target'], actual['target']):
            return dict(plan, needsEvidence=True)
        translated.append(actual['target'])
    return dict(plan, specs=translated)


def spec_gap(missing, *previous):
    """Carry a known cross-store difference without synthesizing a source or target option."""
    labels = [part for text in previous if text for part in text.split(' · ')]
    if missing:
        labels.append('来源未提供' + missing)
    return ' · '.join(dict.fromkeys(labels))[:120]


def rank_field(output, cards):
    """Report only fixed field names for malformed rankings."""
    rows = output.get('items') if isinstance(output, dict) else None
    if not isinstance(rows, list) or len(rows) != len(cards) or not all(isinstance(r, dict) for r in rows):
        return 'items'
    if any(type(r.get('id')) is not int for r in rows) or sorted(r['id'] for r in rows) != [c['id'] for c in cards]:
        return 'id'
    for row in rows:
        if row.get('match') not in ('same', 'near', 'skip'):
            return 'match'
        if type(row.get('needsEvidence')) is not bool:
            return 'needsEvidence'
        for key in ('reason', 'evidence'):
            if not isinstance(row.get(key), str) or not row[key].strip():
                return key
    return 'structure'


def validate_image_rank(output, context):
    """Keep the order and classification from the images, binding each card exactly once."""
    from dealpilot_algorithm.floating_compare import _check, model_contract

    _check(model_contract('rank', mapped=True)[1], output)
    rows = output['items']
    if (sorted(row['id'] for row in rows) != [c['id'] for c in context['cards']]
            or any(not r['reason'].strip() or not r['evidence'].strip() for r in rows)):
        raise ValueError('unbound candidate')
    return output


def validate_image_match(stage, output, context, *, allow_gaps, gap, source_missing):
    """Bind the model's decisions to current evidence. Never infer equality from a label."""
    from dealpilot_algorithm.floating_compare import _check, model_contract

    source = context['source']
    result = _bind_dimensions(output, source, image_match=True)
    # The legacy mapped validator also compares numbers and literal plan labels.
    # This protocol uses its strict schema, with image-based correspondence below.
    schema = model_contract(stage, mapped=True)[1]
    if stage in ('preadd', 'cart_match'):
        schema = dict(schema, properties=dict(schema['properties'], samePlan=dict(type='boolean'),
                                               planEvidence=dict(type='string')))
    _check(schema, result)
    same_plan = True
    if stage in ('preadd', 'cart_match'):
        evidence = result.pop('planEvidence')
        same_plan = result.pop('samePlan') and bool(evidence.strip())
        if stage == 'cart_match' and not same_plan and result['match'] != 'skip':
            raise ValueError('unconfirmed cart match')
    if not result['reason'].strip() or not result['evidence'].strip():
        raise ValueError('missing selection evidence')
    pairs, actual = result['dimensions'], result['specs']
    if stage == 'panel':
        ids = result['optionIds']
        controls = [c['id'] for c in context['controls']]
        if (len(controls) != len(set(controls)) or len(ids) != len(set(ids))
                or not set(ids) <= set(controls)):
            raise ValueError('unbound option')
    if stage == 'cart_match' and (result['origin'] != 'selected' or not 1 <= result['qty'] <= 999
                                  or result['qty'] != context['qty'] or result['qty'] != source['qty']):
        raise ValueError('unconfirmed cart match')
    if result['match'] != 'skip' and stage != 'preadd' and (not result['item'].strip()
            or not actual or not all(s.strip() for s in actual)):
        raise ValueError('missing correspondence')

    # A different, explicitly absent dimension has a decision and evidence.
    # A missing decision, unknown value or an unbound target is still unresolved.
    absent = [p['source'] for p in pairs if not p['target'] and p['verdict'] == 'different']
    covered = {i for p in output['dimensions'] for i in (p['targetIndex'], p.get('alsoTargetIndex', 0)) if i}
    if allow_gaps and absent:
        gap = spec_gap('', gap, '目标未列出' + '、'.join(absent))
    if gap and result['match'] != 'skip':
        result.update(match='near', specGap=gap, reason=gap)
    conflict = result['identity'] == 'conflict' or any(p['verdict'] == 'conflict' for p in pairs)
    if conflict and result['match'] != 'skip':
        raise ValueError('invalid dimensions')
    unresolved = (not identified(source) or result['identity'] == 'unknown' or not actual
                  or not all(s.strip() for s in actual) or len(pairs) != len(source['specs'])
                  or len(covered) != len(actual) and not (allow_gaps and source_missing)
                  or any(not p['evidence'].strip() or p['verdict'] == 'unknown'
                         or not p['target'] and not (allow_gaps and p['verdict'] == 'different') for p in pairs))
    if result['match'] == 'same' and (result['identity'] != 'same' or any(p['verdict'] != 'equal' for p in pairs)):
        unresolved = True

    if stage == 'preadd':
        plan = context['plan']
        unresolved |= bool(plan.get('needsEvidence'))
        selected = context.get('selected')
        live = (isinstance(selected, list) and bool(selected)
                and all(isinstance(s, str) and s.strip() for s in selected))
        result['confirmed'] = (result['confirmed'] and same_plan and not unresolved and live
                               and bool(plan['specs']) and plan['match'] != 'skip' and result['match'] != 'skip'
                               and result['qty'] == context['qty'] == source['qty'])
        if not same_plan:
            result['reason'] = '未能证明当前所选仍是计划中的商品和规格'
    else:
        result['equivalent'] = result['equivalent'] and result['match'] == 'same' and not unresolved
    result['needsEvidence'] = unresolved
    return result


def validate_match(stage, output, context):
    from dealpilot_algorithm.floating_compare import validate

    source = context['source']
    bound = _bind_dimensions(output, source)
    separate = list(bound['specs'])
    bound = dict(bound, specs=_joined_specs(separate, bound['dimensions']))
    if source.get('styleConfirmed') is True and identified(source) and bound.get('identity') == 'same':
        context = dict(context, source=dict(source, modelKnown=True))
    if stage == 'preadd':
        plan = context['plan']
        plan = dict(plan, specs=_joined_specs(plan['specs'], plan.get('dimensions') or []))
        context = dict(context, plan=_aligned_plan(plan, bound))
    result = validate(stage, bound, context, mapped=True)
    # Every visible value must still be checked on the sheet one by one.
    result['specs'] = [s for s in separate if s in result['specs'] or
                       any(s in t.split(JOINED) for t in result['specs'] if JOINED in t)]
    if result.get('needsEvidence') and result['match'] != 'skip':
        if result['identity'] == 'unknown' or not identified(source):
            result['reason'] = '商品身份仍待核实'
        elif len(result['dimensions']) != len(source['specs']):
            result['reason'] = '部分来源规格没有对应项'
        else:
            for pair in result['dimensions']:
                if pair['verdict'] == 'unknown' or not pair['target'].strip() or not pair['evidence'].strip():
                    result['reason'] = '缺少已选依据 · ' + pair['source'][:60]
                    break
            else:
                result['reason'] = '已选项与规格计划未能逐项对应'
    return result
