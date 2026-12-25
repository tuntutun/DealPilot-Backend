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
    prompt += (
        '本轮核对购物车已选规格。商品可以没有型号。已确认商品和所选规格时，即使没有款号，'
        '也要返回结果，modelKnown=false，item 填核心品名，query 使用有依据的商品名和关键规格。'
        '仅因缺少型号不要请求详情。不同品类的规格维度和写法可以不同，按当前商品实际已选项填写。'
        'selected 为空时仍须看第二张图的选中框或已选摘要，不能使用默认值。'
        'query 精简成品牌、系列或型号、核心品名和必要的区分词，不要拼接整行规格、重复属性或属性标题。'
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


def _compact_query(base, expanded):
    """Compact only the validated suffix added by the kernel. Keep SKUs and ranges intact."""
    if not base or not expanded.startswith(base + ' '):
        return expanded
    words = [base]
    for part in re.split(r'[\s/／、，,；;]+', expanded[len(base):]):
        part = re.sub(r'^(?:颜色分类|颜色|尺码|规格|尺寸|款式|型号|容量)[:：]', '', part)
        if not part:
            continue
        # A size/model fragment inside another code is a distinct term (42 vs 142).
        boundary = r'(?<![a-z0-9.+-])' + re.escape(part.casefold()) + r'(?![a-z0-9.+-])'
        if not re.search(boundary, ' '.join(words).casefold()):
            words.append(part)
    return ' '.join(words)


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
    if not result['modelKnown'] and base and original == (result['name'], result['item']):
        result['query'] = _compact_query(base.strip(), result['query'])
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


def validate_match(stage, output, context):
    """Adapt the pinned kernel's identity flag only for the dimension check.

    Keep the stored selection and model inputs unchanged. A known source
    style never supplies a target identity, dimension, or write permission.
    """
    from dealpilot_algorithm.floating_compare import validate

    source = context['source']
    if (source.get('styleConfirmed') is True and identified(source)
            and isinstance(output, dict) and output.get('identity') == 'same'):
        context = dict(context, source=dict(source, modelKnown=True))
    return validate(stage, output, context, mapped=True)
