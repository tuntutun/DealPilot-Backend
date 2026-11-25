"""Bind a model-located bottom action to this saved user-selection frame."""
import math
import re
import unicodedata

UNSAFE = re.compile(r'支付|付款|结算|下单|订单|购买|领券|领取|开通|会员|订阅|换购|以旧换新|取消|移除|删除|清空|checkout|payment|buy\s*now', re.I)
RECT = re.compile(r'[\[【]\s*(\d{1,4})\s*[,，]\s*(\d{1,4})\s*[,，]\s*(\d{1,4})\s*[,，]\s*(\d{1,4})\s*[\]】]')
ACTION_TEXT = re.compile(r'(?:动作原文|按钮原文)\s*[:：]\s*(.+?)(?=\s*[;；]|\s*矩形|$)')


def collection_supports(action, collected):
    """A structurer cannot rename a purchase control while keeping its coordinates."""
    def normalized(value):
        return re.sub(r'\s+', '', unicodedata.normalize('NFKC',str(value or ''))).strip('"\'“”「」')
    box, label = action.get('bounds'), normalized(action.get('label'))
    if not isinstance(box, list) or len(box) != 4 or not all(type(v) is int for v in box) or not label:
        return False
    supported = False
    for line in str(collected or '').splitlines():
        matching = any(all(abs(value-int(observed)) <= 4 for value,observed in zip(box,match.groups()))
                       for match in RECT.finditer(line))
        if not matching:
            continue
        original = ACTION_TEXT.search(line)
        # Every record of this same rectangle must agree. A later safe-looking
        # line cannot override a purchase control or change “取消加购” to “加购”.
        if UNSAFE.search(line) or not original or normalized(original.group(1)) != label:
            return False
        supported = True
    return supported


def native_candidate(answer, frame):
    data = answer.get('data') or {}
    action = data.get('action')
    if (answer.get('status') not in {'SUCCESS', 'PARTIAL'} or data.get('safe_to_tap') is not True
            or data.get('frame_ref') != frame.get('observation_id') or not isinstance(action, dict)):
        return None
    screen, purpose = data.get('screen_kind'), action.get('purpose')
    expected = {('SKU_SELECTION', 'ADD_TO_CART'): 'add',
                ('SKU_SELECTION', 'CONFIRM_SELECTED_SKU'): 'confirm',
                ('PRODUCT_DETAIL', 'ADD_TO_CART'): 'entry'}.get((screen, purpose))
    label = action.get('label')
    box = action.get('bounds')
    if (not expected or action.get('operation') != expected or not isinstance(label, str)
            or not 1 <= len(label.strip()) <= 40 or UNSAFE.search(label)
            or action.get('coordinate_space') != 'normalized_1000'
            or not isinstance(box, list) or len(box) != 4
            or not all(type(v) is int and 0 <= v <= 1000 for v in box)):
        return None
    l, t, r, b = box
    if not (0 <= l < r <= 1000 and 720 <= t < b <= 985 and b-t <= 180
            and r-l >= (40 if purpose == 'CONFIRM_SELECTED_SKU' else 100)):
        return None
    width, height = frame['width'], frame['height']
    pixels = [math.floor(l*width/1000), math.floor(t*height/1000),
              math.ceil(r*width/1000), math.ceil(b*height/1000)]
    return {**data, 'action': {**action, 'label': label.strip(), 'bounds': pixels,
                             'coordinate_space': 'native_pixels'}}


def locate(runtime, task_id, context, generation, frame):
    guide = context['guided']
    runtime._check(task_id, generation)
    runtime.store.event(task_id, 'GUIDED_SELECTED_MODEL_LOCATING', message='正在看规格图，定位底部加购操作',
                        data={'frame_ref': frame['observation_id']})
    answer = runtime.engine.call('page_info', task_id, {
        'subtask': 'LOCATE_SELECTED_ADD_ACTION', 'platform': guide['platform'],
        'input_refs': [frame['observation_id']], 'frame_ref': frame['observation_id'],
        'image_dimensions': {'width': frame['width'], 'height': frame['height']},
        'image_roles': [{'ref': frame['observation_id'], 'role': 'current_user_selection', 'coordinates_apply': True}],
        'purpose': '识别用户已经选好的商品，定位只加购或确认当前规格的底部操作，不改变规格与数量。'},
        images=[frame['screenshot_path']], cancelled=lambda: not runtime._guide_current(task_id, generation))
    runtime._check(task_id, generation)
    candidate = native_candidate(answer, frame)
    if not candidate:
        runtime.store.event(task_id, 'GUIDED_SELECTED_MODEL_REJECTED', message='图片尚未确认可安全执行的加购操作',
                            data={'frame_ref': frame['observation_id'], 'reason': (answer.get('data') or {}).get('reason')})
        return None
    bound = runtime.device.bind_selected_sku(task_id, context['runtime']['serial'], frame,
                                            guide['selected_add_handoff'], candidate)
    runtime._check(task_id, generation)
    runtime.store.event(task_id, 'GUIDED_SELECTED_MODEL_BOUND', message='已将图片定位绑定到本次规格交接',
        data={'frame_ref': frame['observation_id'], 'operation': candidate['action']['operation'],
              'label': candidate['action']['label'], 'bounds': candidate['action']['bounds']})
    return bound


def receipt_close(frame):
    """Only dismiss a saved JD success sheet; never reinterpret its checkout CTA."""
    import guided_pages as pages
    if frame.get('package') != 'com.jingdong.app.mall' or not frame.get('screenshot_path'):
        return None
    rows = (frame.get('native_state') or {}).get('selectionImageText') or []
    width, height = frame['width'], frame['height']
    receipts = [r for r in rows if pages.RECEIPT.fullmatch(str(r.get('text') or '').strip())
                and len(r.get('bounds') or []) == 4 and height*.15 < r['bounds'][1] < height*.65]
    if len(receipts) != 1:
        return None
    controls = [r for r in rows if str(r.get('text') or '').strip() in {'X','x','×','✕','关闭'}
                and len(r.get('bounds') or []) == 4 and r['bounds'][0] > width*.75
                and height*.12 < r['bounds'][1] < receipts[0]['bounds'][1]
                and 0 < r['bounds'][2]-r['bounds'][0] <= width*.12
                and 0 < r['bounds'][3]-r['bounds'][1] <= height*.07]
    if len(controls) != 1:
        return None
    l,t,r,b = controls[0]['bounds']
    return {'type':'tap','native_intent':'CLOSE_CART_RECEIPT','target_text':'关闭提示',
            'x':(l+r)//2,'y':(t+b)//2,'visual_receipt_ref':frame['observation_id'],
            'receipt_close_bounds':[l,t,r,b]}
