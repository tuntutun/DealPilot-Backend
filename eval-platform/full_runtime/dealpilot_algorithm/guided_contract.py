"""The guided phone flow's JSON contract; policy is data, enforced by the host."""
import copy
import json
from pathlib import Path

_CONTRACT = json.loads(Path(__file__).with_suffix('.json').read_text())


def execution_contract():
    return copy.deepcopy(_CONTRACT)


def model_contract(role, subtask=None, section=None):
    contract = execution_contract()
    contract['task'] = {'role': role, 'subtask': subtask, 'section': section}
    if role == 'page_info' and subtask == 'READONLY_OFFER_BROWSE':
        from .offer_browse_contract import policy
        contract['readonly_offer_browse'] = policy()
        contract['positions'] = {'unit':'normalized_1000', 'coordinate_space':'normalized_1000',
                                 'rectangle':'当前整张截图的[left,top,right,bottom]，0..1000整数。'}
    if role == 'demand':
        from .demand_policy import demand_contract
        contract['demand'] = demand_contract()
    if role == 'page_info' and subtask == 'LOCATE_SELECTED_ADD_ACTION':
        # Existing authorized handoffs can still be replayed. New tasks use
        # user-owned selection/add; this scoped contract does not enable them.
        contract['selection']['handoff'] = 'legacy_add_selected'
        contract['permissions']['add_selected_after_handoff'] = True
        contract['positions'] = {
            'unit': 'normalized_1000',
            'coordinate_space': 'normalized_1000',
            'rectangle': '[left, top, right, bottom]，四个整数，范围0..1000，按本次整张截图宽高归一化。',
            'collection': '每个候选动作单独一行，同时逐字记录按钮原文与该按钮矩形；不要在同一行混写多个按钮或描述。',
            'example': '动作原文：放入购物袋；矩形[200,900,800,960]（normalized_1000）',
            'structure': '直接复用采集行中的原文与归一化矩形，不换标签、不重新定位、不再次缩放。',
        }
        contract['visual_selection_action'] = {
            'legacy_authorized_handoff_only': True,
            'goal': '用户已选好规格后，从本次截图理解并定位底部加购或规格确认按钮。',
            'input_authority': 'current_saved_screenshot_after_user_handoff',
            'reasoning_basis': '按钮的视觉用途、当前弹层和用户已选状态；不要求固定的品类、规格标题或按钮同义词。',
            'allowed_purposes': ['ADD_TO_CART', 'CONFIRM_SELECTED_SKU'],
            'operation_meanings': {'entry': '商品详情页打开加购规格面板',
                                   'confirm': '确认已选规格，可能直接完成加购',
                                   'add': '把当前已选规格加入购物车'},
            'forbidden_purposes': ['buy_now', 'checkout', 'submit_order', 'pay', 'claim_coupon',
                                   'open_membership', 'change_specification', 'change_quantity'],
            'coordinate_space': 'normalized_1000',
            'missing_or_ambiguous_action': {'action': None, 'safe_to_tap': False},
            'unknown_spec_does_not_hide_visible_add_button': True,
            'missing_required_selection': '若画面明确要求先选规格，则不给可执行动作；不自行选规格。',
            'execution': '仅返回一个定位结果，运行器核对本次图像和页面未变化后执行。',
        }
    if subtask == 'verify_user_selection_in_cart':
        contract['comparison'] = {
            'reference_image_index': 0, 'observed_image_index': 1,
            'compare': ['product_identity', 'selected_configuration', 'quantity'],
            'ignore': ['initial_listing_configuration', 'cart_checkbox', 'price'],
            'missing_is_mismatch': False,
        }
    return contract


def schema_for_guided(role, subtask=None, section=None):
    from .roles import schema_for, obj, arr, I, S, NI, NS, B, enum
    if role == 'page_info' and subtask == 'READONLY_OFFER_BROWSE':
        from .offer_browse_contract import schema
        return schema()
    if role == 'page_info' and subtask == 'LOCATE_SELECTED_ADD_ACTION':
        action = obj(purpose=enum('ADD_TO_CART', 'CONFIRM_SELECTED_SKU'),
                     label={**S, 'description': '逐字抄录当前按钮文字；用途按截图语义判断，不要求固定字面。'},
                     bounds={'type': 'array', 'items': {'type': 'integer', 'minimum': 0, 'maximum': 1000},
                             'minItems': 4, 'maxItems': 4,
                             'description': '本次截图中唯一底部动作按钮的0..1000归一化矩形，左上右下，不含旁边购买按钮。'},
                     coordinate_space=enum('normalized_1000'), operation=enum('add', 'confirm', 'entry'))
        return obj(status=enum('SUCCESS', 'PARTIAL', 'WAITING_USER', 'FAILED'), summary=S,
                   data=obj(frame_ref={**S, 'description': '精确引用本次输入的截图ref。'},
                            screen_kind=enum('SKU_SELECTION', 'PRODUCT_DETAIL', 'OTHER'),
                            action={'anyOf': [action, {'type': 'null'}]}, selected_summary=NS,
                            quantity={**NI, 'minimum': 1}, safe_to_tap=B, reason=S),
                   evidence_refs=arr(), missing_fields=arr(), conflicts=arr())
    schema = schema_for(role, subtask, section)
    def bounds():
        return {'type': 'array', 'items': {'type': 'integer', 'minimum': 0},
                'anyOf': [{'maxItems': 0}, {'minItems': 4, 'maxItems': 4}],
                'description': '本条事实所在区域的原图矩形，左、上、右、下；不能包含另一条优惠。未知为空数组。'}
    if role == 'page_info' and subtask == 'READ_OFFERS':
        discount = schema['properties']['data']['properties']['discount']
        offer = discount['properties']['offers']['items']
        offer['properties'].update(evidence_bounds=bounds(), source_fragments={
            'type': 'array', 'items': {'type': 'string'}, 'maxItems': 20,
            'description': '同一优惠区域内逐字抄录的文字片段，包含金额、条件和状态；保留分行，不合并不同优惠。'})
        offer['required'] += ['evidence_bounds', 'source_fragments']
        discount['properties']['display_price'] = obj(amount_minor={**NI, 'minimum': 0}, label=NS,
            evidence_bounds=bounds(), source_fragments=arr(S))
        discount['properties']['display_price']['description'] = '当前详情展示价格，单位分；只截取对应金额与价格标签，未知为空。不是购物车已核验价。'
        discount['required'].append('display_price')
        for item in (offer, discount['properties']['display_price']):
            item['properties']['coordinate_space']={'type':'string','enum':['normalized_1000']}
            item['required'].append('coordinate_space')
            item['properties']['evidence_bounds']['items']['maximum']=1000
            item['properties']['evidence_bounds']['description']='当前图片 0..1000 归一化矩形：左、上、右、下；只包含本条事实，未知为空数组。'
    if role == 'evidence_reviewer' and subtask == 'verify_user_selection_in_cart':
        p = schema['properties']['data']['properties']
        p['configuration_supported']['description'] = '图1用户所选规格与图2目标购物车行规格一致；不使用初始列表配置替代图1。'
        p['quantity_supported']['description'] = '图1用户所选数量与图2目标行件数一致；不使用结算按钮行数。'
    if role == 'page_info' and subtask == 'CART_FACTS':
        cart = schema['properties']['data']['properties']['cart']
        cart['properties'].update(row_bounds=bounds(), checkbox_bounds=bounds(), quantity_bounds=bounds())
        cart['required'] += ['row_bounds', 'checkbox_bounds', 'quantity_bounds']
        cart['properties']['row_bounds']['description'] = '唯一目标商品行的原图矩形，含该行复选框、标题、规格和数量，不含店铺标题、其他商品或底栏。无法唯一定位时为空。'
        cart['properties']['checkbox_bounds']['description'] = '该商品行左侧圆形勾选控件的原图矩形；不是店铺勾选、全选或商品图片。未知为空。'
        cart['properties']['quantity_bounds']['description'] = '目标商品行数量数字的原图矩形，不是价格、规格容量或结算件数。未知为空。'
    return schema
