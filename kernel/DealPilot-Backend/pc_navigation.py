"""Local promotional dismissal; all actions still use current device evidence."""
import re

from cart_perception import PACKAGES, _close_cross, compact
from adb import PROMOTION_CLAIM_LABELS


def same_promotion_identity(first, second):
    """A richer OCR reading must not turn a successfully claimed coupon into a new one."""
    def parts(value):
        return [compact(p).translate(str.maketrans('鋪￥（）', '铺¥()')) for p in str(value or '').split('|')]
    a, b = parts(first), parts(second)
    if len(a) < 4 or len(b) < 4 or a[:3] != b[:3]:
        return first == second
    left, right = set(a[3:]), set(b[3:])
    return bool(left and right and (left <= right or right <= left))


def offer_panel(observation, ocr):
    """Recognize the visible price breakdown, not hidden detail accessibility nodes."""
    if (not ocr or ocr.get('observation_id') != observation.get('observation_id')
            or not observation.get('input_allowed') or observation.get('package') not in PACKAGES):
        return None
    records = [r for r in ocr.get('records', []) if len(r.get('bounds', [])) == 4]
    text = compact(' '.join(r['text'] for r in records))
    if not ('更多优惠' in text and '优惠前' in text and '店铺优惠后' in text):
        return None
    headings = [r for r in records if compact(r['text']) == '店铺优惠后']
    close = None
    if len(headings) == 1:
        w, h = observation['width'], observation['height']
        y = headings[0]['bounds'][1]
        top = max(int(h * .12), y - int(h * .16))
        crosses = [r for r in records if compact(r['text']) in {'×', '✕', 'X'}
                   and r['bounds'][0] > w * .75 and top <= r['bounds'][1] < r['bounds'][3] < y
                   and r['bounds'][2] - r['bounds'][0] < w * .09]
        if len(crosses) == 1:
            box = crosses[0]['bounds']
            close = {'x': (box[0] + box[2]) // 2, 'y': (box[1] + box[3]) // 2}
        else:
            close = _close_cross(observation, 0, region=(int(w * .75), top, w, y), dark=True)
    if close:
        close['label'] = '关闭优惠面板'
    return {'platform': PACKAGES[observation['package']], 'page_type': 'OFFER_PANEL', 'page_loaded': True,
            'search_scope': 'UNKNOWN', 'overlays': [{'type': 'OFFER_PANEL', 'blocking': False}],
            'landmarks': [close] if close else [], 'evidence_source': 'pc_offer_panel'}


def promotional_popup(observation, ocr, received_identities=()):
    platform = PACKAGES.get(observation.get('package'))
    if (not platform or not observation.get('input_allowed') or not ocr
            or ocr.get('observation_id') != observation.get('observation_id')):
        return None
    h = observation['height']
    all_records = [r for r in ocr.get('records', []) if isinstance(r.get('bounds'), list) and len(r['bounds']) == 4]
    records = [r for r in all_records if h * .20 < r['bounds'][1] < h * .90]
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
    # A homepage activity invitation is not a claim receipt or a claim button.
    # Its explicit close control belongs to the visible modal, unlike hidden
    # product controls below a web panel.
    invitation = [r for r in records if compact(r['text']) == '立即去领']
    closes = [t for t in observation.get('targets', []) if t.get('text') == '关闭按钮'
              and t.get('clickable') and t.get('enabled', True) and len(t.get('bounds', [])) == 4]
    if promotion and len(invitation) == 1 and len(closes) == 1 and closes[0]['bounds'][1] > invitation[0]['bounds'][3]:
        close = closes[0]
        box = close['bounds']
        return {'platform': platform, 'page_type': 'UNKNOWN', 'page_loaded': True, 'search_scope': 'UNKNOWN',
                'overlays': [{'type': 'AD_PROMPT', 'blocking': True}],
                'landmarks': [{'label': '关闭广告', 'x': (box[0] + box[2]) // 2,
                               'y': (box[1] + box[3]) // 2, 'target_id': close['id']}],
                'evidence_source': 'pc_promotional_overlay'}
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
    # "限领2张" can retain a 领取 button after success. Only skip the
    # coupon row stamped 已领, not every coupon in the same panel.
    panel = offer_panel(observation, ocr)
    if panel:
        claims = [c for c in claims if not any(
            re.fullmatch(r'已领(?:取)?', compact(r['text']))
            and c['bounds'][1] - h * .045 <= r['bounds'][1] <= c['bounds'][3]
            for r in records)]
    def identity_for(selected):
        box = selected['bounds']
        if panel:
            return sorted({compact(r['text']) for r in records
                           if box[1] - h * .04 <= r['bounds'][1] <= box[3] + h * .03
                           and (re.search(r'优惠券|满\d+.*用', compact(r['text']))
                                or re.fullmatch(r'[¥￥]?\d+(?:[.,]\d*)?元?', compact(r['text'])))})
        return sorted({compact(r['text']) for r in records if r['bounds'][3] <= box[1]
                       and (re.search(r'红包|数码券|家电券|品类券|优惠券', compact(r['text']))
                            or re.fullmatch(r'[¥￥]?\d+(?:[.,]\d*)?元?', compact(r['text'])))})
    claims = [c for c in claims if not any(same_promotion_identity(
        '|'.join([observation['package'], 'CLAIM_PROMOTION', compact(c['text'])] + identity_for(c)), received)
        for received in received_identities)]
    extra_step = re.search(r'开通|购买会员|付费领取|支付.{0,8}领取|充值.{0,8}领|下单.{0,8}领|绑卡|授权|订阅|验证码', text)
    if promotion and claims and not extra_step:
        selected = claims[0]
        box = selected['bounds']
        claim = {'label': compact(selected['text']), 'bounds': box,
                 'x': (box[0] + box[2]) // 2, 'y': (box[1] + box[3]) // 2}
        identity = identity_for(selected)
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
