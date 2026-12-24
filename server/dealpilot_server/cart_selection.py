"""Product evidence for a selected cart row. Never grant a write or infer a model number."""
import re


def contract(prompt, schema):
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
        'specs 至多8项，每项及其他文本至多120字，query 至多60字，unit 至多4字，理由简短。')
    return prompt, dict(schema, properties=props)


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


def validate_selection(output, context, action):
    """Accept a verified selection without requiring a model number."""
    from dealpilot_algorithm.floating_compare import CartReadError, validate

    output = source_result(output)
    try:
        return validate('selection', output, context)
    except CartReadError as exc:
        # Legacy clients can explicitly ask for more title evidence. Preserve
        # their retry for a truncated identifier, but never require a model.
        if (action == 'READ_TITLE' or context.get('secondLook') or
                not (str(exc) == 'model_unknown' or str(exc) == 'short_identity' and action == 'CONFIRM')):
            raise
        # The kernel gates its conservative name + specs search on secondLook.
        # Apply that rule locally, without changing the model's observation
        # count, making another request, or skipping any evidence checks.
        return validate('selection', output, dict(context, secondLook=True))
