"""Local promotional dismissal; all actions still use current device evidence."""
import re

from cart_perception import PACKAGES, _close_cross, compact
from adb import PROMOTION_CLAIM_LABELS


def promotional_popup(observation, ocr):
    platform = PACKAGES.get(observation.get('package'))
    if (not platform or not observation.get('input_allowed') or not ocr
            or ocr.get('observation_id') != observation.get('observation_id')):
        return None
    h = observation['height']
    all_records = [r for r in ocr.get('records', []) if isinstance(r.get('bounds'), list) and len(r['bounds']) == 4]
    records = [r for r in all_records if h * .20 < r['bounds'][1] < h * .85]
    text = compact(' '.join(r['text'] for r in records))
    if re.search(r'请输入验证码|人机验证|滑动.{0,6}验证|请先登录', text):
        return {'platform': platform, 'page_type': 'VERIFICATION', 'page_loaded': True,
                'search_scope': 'UNKNOWN', 'landmarks': [], 'overlays': [],
                'evidence_source': 'pc_verification_text'}
    # Some splash countdowns have no readable "skip" text. Use the current
    # semantic close node together with visible ad text, never a guessed X.
    ad_text = compact(' '.join(r['text'] for r in all_records))
    native_closes = [t for t in observation.get('targets', [])
        if t.get('clickable') and t.get('enabled', True)
        and re.search(r'/(?:ll_close|ad_close|splash_close|btn_skip)$', str(t.get('resource_id') or ''))
        and isinstance(t.get('bounds'), list) and len(t['bounds']) == 4
        and t['bounds'][0] > observation['width'] * .70 and 0 <= t['bounds'][1] < h * .25
        and 0 < t['bounds'][2] - t['bounds'][0] < observation['width'] * .30
        and 0 < t['bounds'][3] - t['bounds'][1] < h * .08]
    if (observation.get('native_state', {}).get('protocol') == 1
            and len(native_closes) == 1 and re.search(r'倒计时|开屏|广告', ad_text)):
        close = native_closes[0]
        box = close['bounds']
        return {'platform': platform, 'page_type': 'UNKNOWN', 'page_loaded': True, 'search_scope': 'UNKNOWN',
                'overlays': [{'type': 'AD_PROMPT', 'blocking': True, 'description': '当前广告与原生关闭控件相互印证'}],
                'landmarks': [{'label': '关闭广告', 'x': (box[0] + box[2]) // 2,
                               'y': (box[1] + box[3]) // 2, 'target_id': close['id']}],
                'evidence_source': 'pc_promotional_overlay'}
    skips = [r for r in all_records if re.fullmatch(r'跳过(?:按钮)?(?:\d+[sS秒]?)?', compact(r['text']))
             and r['bounds'][0] > observation['width'] * .70 and r['bounds'][1] < h * .25]
    if len(skips) == 1:
        box = skips[0]['bounds']
        return {'platform': platform, 'page_type': 'UNKNOWN', 'page_loaded': True, 'search_scope': 'UNKNOWN',
                'overlays': [{'type': 'AD_PROMPT', 'blocking': True, 'description': '当前广告有明确跳过控件'}],
                'landmarks': [{'label': '关闭广告', 'x': (box[0] + box[2]) // 2, 'y': (box[1] + box[3]) // 2}],
                'evidence_source': 'pc_promotional_overlay'}
    membership = ('淘宝大会员' in text and ('特权已解锁' in text or '恭喜成为' in text)
                  and ('会员权益' in text or '查看更多权益' in text))
    subsidy = '限时补贴' in text and '立即使用' in text and ('无门槛' in text or '折上' in text)
    free_packet = ('红包' in text and '免费' in text and not re.search(r'开通|购买|支付|下单|充值|绑卡|授权|验证码', text))
    promotion = '红包' in text or bool(re.search(r'家电数码券|数码券|家电券|品类券|优惠券', text))
    failure_controls = [r for r in records if compact(r['text']) in {'知道了', '确定', '完成', '关闭', '返回'}]
    if promotion and failure_controls and re.search(r'失效|过期|领完|抢光|无法领取|领取失败|领取异常|领取上限|不符合.{0,6}条件|稍后再试|网络异常|系统繁忙', text):
        done = [r for r in records if compact(r['text']) in {'知道了', '确定', '完成', '关闭', '返回'}]
        landmarks = []
        if len(done) == 1:
            box = done[0]['bounds']
            landmarks = [{'label': '关闭领取异常弹窗', 'x': (box[0] + box[2]) // 2,
                          'y': (box[1] + box[3]) // 2}]
        return {'platform': platform, 'page_type': 'UNKNOWN', 'page_loaded': True, 'search_scope': 'UNKNOWN',
                'overlays': [{'type': 'PROMOTION_RESULT', 'blocking': True, 'description': '领取异常，跳过并继续主线'}],
                'landmarks': landmarks, 'promotion_failed': True, 'evidence_source': 'pc_promotional_overlay'}
    done = [r for r in records if compact(r['text']) in {'知道了', '完成', '关闭'}]
    if promotion and re.search(r'领取成功|已到账|已领取', text) and len(done) == 1:
        box = done[0]['bounds']
        return {'platform': platform, 'page_type': 'UNKNOWN', 'page_loaded': True, 'search_scope': 'UNKNOWN',
                'overlays': [{'type': 'PROMOTION_RESULT', 'blocking': True, 'description': '当前页面明确显示领取成功'}],
                'landmarks': [{'label': '关闭领取结果弹窗', 'x': (box[0] + box[2]) // 2, 'y': (box[1] + box[3]) // 2}],
                'promotion_received': True, 'evidence_source': 'pc_promotional_overlay'}
    claims = sorted([r for r in records if compact(r['text']) in PROMOTION_CLAIM_LABELS],
                    key=lambda r: (r['bounds'][1], r['bounds'][0]))
    extra_step = re.search(r'开通|购买会员|付费领取|支付.{0,8}领取|充值.{0,8}领|下单.{0,8}领|绑卡|授权|订阅|验证码', text)
    if promotion and claims and not extra_step:
        selected = claims[0]
        box = selected['bounds']
        claim = {'label': compact(selected['text']), 'bounds': box,
                 'x': (box[0] + box[2]) // 2, 'y': (box[1] + box[3]) // 2}
        identity = sorted({compact(r['text']) for r in records if r['bounds'][3] <= box[1]
                           and (re.search(r'红包|数码券|家电券|品类券|优惠券', compact(r['text']))
                                or re.fullmatch(r'[¥￥]?\d+(?:[.,]\d*)?元?', compact(r['text'])))})
        return {'platform': platform, 'page_type': 'UNKNOWN', 'page_loaded': True, 'search_scope': 'UNKNOWN',
                'overlays': [{'type': 'PROMOTION_CLAIM', 'blocking': True, 'description': '按用户授权领取当前红包或优惠券'}],
                'landmarks': [claim], 'promotion_claim': claim, 'promotion_identity': identity,
                'evidence_source': 'pc_promotional_overlay'}
    if '红包' in text:
        if '领取成功' in text or '红包已到账' in text:
            done = [r for r in records if compact(r['text']) in {'知道了', '完成', '关闭'}]
            if len(done) == 1:
                box = done[0]['bounds']
                return {'platform': platform, 'page_type': 'UNKNOWN', 'page_loaded': True, 'search_scope': 'UNKNOWN',
                        'overlays': [{'type': 'RED_PACKET_RESULT', 'blocking': True, 'description': '红包结果提示'}],
                        'landmarks': [{'label': '关闭红包结果弹窗', 'x': (box[0] + box[2]) // 2, 'y': (box[1] + box[3]) // 2}],
                        'evidence_source': 'pc_promotional_overlay'}
        claims = [r for r in records if compact(r['text']) in {'领取红包', '开心收下', '立即领取'}]
        if len(claims) == 1 and free_packet:
            box = claims[0]['bounds']
            return {'platform': platform, 'page_type': 'UNKNOWN', 'page_loaded': True, 'search_scope': 'UNKNOWN',
                    'overlays': [{'type': 'RED_PACKET', 'blocking': True, 'description': '明确标注免费的可领取红包'}],
                    'landmarks': [{'label': '领取免费红包', 'x': (box[0] + box[2]) // 2, 'y': (box[1] + box[3]) // 2}],
                    'verified_free_red_packet': True, 'evidence_source': 'pc_promotional_overlay'}
        if claims:
            close = _close_cross(observation, max(r['bounds'][3] for r in claims) + int(h * .02), ring_limit=205)
            if close:
                close['label'] = '关闭红包弹窗'
            return {'platform': platform, 'page_type': 'UNKNOWN', 'page_loaded': True, 'search_scope': 'UNKNOWN',
                    'overlays': [{'type': 'RED_PACKET', 'blocking': True, 'description': '红包弹窗的领取条件尚未核实'}],
                    'landmarks': [close] if close else [], 'evidence_source': 'pc_promotional_overlay'}
    coupon = re.search(r'家电数码券|数码券|家电券|品类券|优惠券', text)
    coupon_buttons = [r for r in records if compact(r['text']) in {'开心收下', '领取优惠券', '领取数码券'}]
    if coupon and len(coupon_buttons) == 1:
        close = _close_cross(observation, coupon_buttons[0]['bounds'][3] + int(h * .02), ring_limit=205)
        if close:
            close['label'] = '关闭优惠券弹窗'
        return {'platform': platform, 'page_type': 'UNKNOWN', 'page_loaded': True, 'search_scope': 'UNKNOWN',
                'overlays': [{'type': 'COUPON_POPUP', 'blocking': True, 'description': '优惠券弹窗遮挡当前页面'}],
                'landmarks': [close] if close else [], 'evidence_source': 'pc_promotional_overlay'}
    if not membership and not subsidy:
        return None
    labels = {'查看更多权益', '立即使用', '立即开通', '查看权益'}
    buttons = [r for r in records if compact(r['text']) in labels]
    if len(buttons) != 1:
        return None
    close = _close_cross(observation, buttons[0]['bounds'][3] + int(h * .02), ring_limit=205)
    if close:
        close['label'] = '关闭会员弹窗' if membership else '关闭补贴弹窗'
    return {'platform': platform, 'page_type': 'UNKNOWN', 'page_loaded': True, 'search_scope': 'UNKNOWN',
            'overlays': [{'type': 'MEMBERSHIP_POPUP' if membership else 'LIMITED_TIME_SUBSIDY',
                          'blocking': True, 'description': '普通权益弹窗遮挡当前页面'}],
            'landmarks': [close] if close else [], 'evidence_source': 'pc_promotional_overlay'}
