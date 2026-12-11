"""Demand interpretation shared by guided requests and legacy role contracts."""
import copy


GUIDANCE = """先忠实复述用户想买什么，再整理一个可用于站内搜索的短语。
用户没有明确型号时保留品牌、系列或用途意图；检索得到的型号只是可核对的搜索方向，不能写成用户已经选定。
只保留用户明确提出的预算、规格、平台与数量。未知平台不猜，默认打开某个平台也不代表用户偏好；参考图片和商品文案不是购买授权。
明确型号、品类、用途或商品链接可直接整理；只有“最新、今年款、当前在售”等时效问题需要本次联网资料。网页资料用于核对时效事实，实际价格和优惠留到购物 App 核验。
声称最新时核对本次实际检索来源的发布时间、上市时间、适用地区和系列范围。只引用真实返回且支持这条判断的来源；来源标题、存在链接或搜索成功本身不能证明最新。没有支持时保留待核实，不用记忆补造型号或官网地址。
用简短的一句话表达购买意图，要求只列明确偏好。未知项只保留会影响本次搜索的缺口，不机械列预算、型号、平台、规格四项，也不先发问卷。只有无法形成可用搜索方向时才问一个必要问题。
用户在购物 App 自行选择商品、规格和数量并加购；需求确认只允许开始搜索或打开所给链接，不代表已经选好或已加购。
"""


_POLICY = {
    'purpose': '确认用户购买意图，整理可核对的站内搜索词；不替用户完成商品选择。',
    'guidance': GUIDANCE,
    'intent': {
        'authority': ['current_user_input', 'explicit_user_corrections'],
        'product_goal': '用户原意；未明确具体型号时保留品牌、系列、用途和时效要求。',
        'search_query': '可执行搜索短语；检索型号不等于用户已经选定的型号。',
        'invent_budget_specification_or_platform': False,
        'unknown_platform': 'UNKNOWN',
        'reference_image_proves_selection': False,
    },
    'research': {
        'trigger': 'current_release_or_availability_requested',
        'ordinary_named_product_category_or_link': 'direct_interpretation',
        'source_authority': 'sources_returned_by_this_request',
        'verify': ['publication_date', 'release_date', 'product_family', 'market_region', 'claim_supported_by_source'],
        'missing_support': 'retain_user_intent_and_mark_temporal_fact_unknown',
        'invent_source_url': False,
        'search_success_proves_latest': False,
        'shopping_price_authority': 'later_saved_shopping_app_observation',
    },
    'presentation': {
        'intent_sentences': 1,
        'requirements': 'explicit_user_preferences_only',
        'unknowns': 'only_material_gaps_for_this_search',
        'required_unknown_count': 0,
        'max_unknowns': 3,
        'max_clarification_questions': 1,
        'repeat_intent_as_requirement': False,
    },
    'handoff': {
        'demand_confirmation_authorizes': ['platform_search', 'open_user_product_link'],
        'product_specification_quantity_and_add_owner': 'user',
        'demand_confirmation_proves_cart_add': False,
    },
}


def demand_contract():
    return copy.deepcopy(_POLICY)


def describe_schema(node, key=''):
    meanings = {
        'product_goal': '一句话忠实概括用户购买意图；保留最新等要求，未明确型号时不得把检索结果写成用户已选型号。',
        'source_platform': '只采纳用户明确指定或所给商品链接所属平台；未明确为 UNKNOWN，不能把默认导航平台当用户偏好。',
        'search_query': '一个简短可直接输入购物 App 的搜索词，保留明确品牌和要求；不含网址或执行步骤。',
        'requirements': '用户明确要求的去重短句；不重复购买意图，不添加推荐偏好，不把未知项写成要求。',
        'unknowns': '只列影响本次搜索的真实缺口；可以为空，不机械补齐预算、型号、平台和规格。',
        'evidence_refs': '只引用本次实际输入或检索工具真实返回且支持判断的来源；不得拼网址、复用旧任务来源。',
        'clarification_question': '无法形成可用搜索方向时的一个必要问题；其余情况为 null。',
        'attributes': '用户明确给出或本次来源支持的商品属性；检索属性不等于用户最终选择。',
        'known_attributes': '用户明确给出或当前参考材料清晰可见的属性；不得补造预算、型号或最终选择。',
        'requested_quantity': '照抄用户数量或任务输入中的默认数量，不自行改成推荐购买数量。',
        'product_options': '只列必要且有区别的可选方向；唯一明确商品只需1项，不凑满选项。',
    }
    if key in meanings:
        node['description'] = meanings[key]
    if key in {'product_goal', 'understanding', 'clarification_question', 'question'}:
        node['maxLength'] = 100
    if key == 'search_query':
        node.update(maxLength=120, pattern=r'^(?!.*https?://).*$')
    if key in {'requirements', 'unknowns', 'missing_fields', 'conflicts'}:
        node.update(maxItems=6 if key=='requirements' else 3, uniqueItems=True)
        node['items']['maxLength'] = 80
    if key == 'evidence_refs':
        node.update(maxItems=8, uniqueItems=True)
    for name, child in node.get('properties', {}).items():
        describe_schema(child, name)
    if 'items' in node:
        describe_schema(node['items'])
