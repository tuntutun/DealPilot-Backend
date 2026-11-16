"""PC-only cart structure and promotional overlay checks on saved evidence."""
import re

from PIL import Image


PACKAGES = {'com.taobao.taobao': 'TAOBAO_FAMILY', 'com.tmall.wireless': 'TAOBAO_FAMILY',
            'com.jingdong.app.mall': 'JD'}
CART_ACTIVITIES = {'TAOBAO_FAMILY': {'com.taobao.android.trade.cart.CartActivity'},
                   'JD': {'com.jd.lib.cart.ShoppingCartNewActivity'}}


def compact(text):
    return re.sub(r'\s+', '', str(text or ''))


def cart_activity(observation, platform):
    return (PACKAGES.get(observation.get('package')) == platform
            and (observation.get('foreground') or {}).get('activity') in CART_ACTIVITIES.get(platform, set()))


def _close_cross(observation, minimum_y, ring_limit=160, region=None, dark=False):
    """Find a unique white X below the known promotional CTA, never the CTA."""
    try:
        with Image.open(observation['screenshot_path']) as image:
            if image.size != (observation['width'], observation['height']):
                return None
            w, h = image.size
            left, top, right, bottom = int(w * .30), max(int(h * .55), minimum_y), int(w * .70), int(h * .85)
            if region:
                left, top, right, bottom = region
            if top >= bottom:
                return None
            crop = image.convert('L').crop((left, top, right, bottom))
            if dark:
                from PIL import ImageOps
                crop = ImageOps.invert(crop)
        cw, ch = crop.size
        pixels = crop.load()
        seen, candidates = set(), []
        for y in range(ch):
            for x in range(cw):
                if (x, y) in seen or pixels[x, y] < 210:
                    continue
                stack, component = [(x, y)], []
                seen.add((x, y))
                while stack:
                    px, py = stack.pop()
                    component.append((px, py))
                    for nx, ny in ((px - 1, py), (px + 1, py), (px, py - 1), (px, py + 1)):
                        if 0 <= nx < cw and 0 <= ny < ch and (nx, ny) not in seen and pixels[nx, ny] >= 210:
                            seen.add((nx, ny))
                            stack.append((nx, ny))
                x0, y0 = min(p[0] for p in component), min(p[1] for p in component)
                x1, y1 = max(p[0] for p in component) + 1, max(p[1] for p in component) + 1
                bw, bh = x1 - x0, y1 - y0
                if not (max(8, w * .012) <= bw <= w * .065 and .75 <= bw / bh <= 1.30):
                    continue
                # X pixels occupy the two diagonals; text, + and rings do not.
                diagonal = sum(min(abs((px - x0) / bw - (py - y0) / bh),
                                   abs((px - x0) / bw + (py - y0) / bh - 1)) < .18
                               for px, py in component) / len(component)
                occupied = {(int((px - x0) * 3 / bw), int((py - y0) * 3 / bh)) for px, py in component}
                if diagonal < .90 or not {(0, 0), (0, 2), (1, 1), (2, 0), (2, 2)} <= occupied:
                    continue
                cx, cy, radius = (x0 + x1) // 2, (y0 + y1) // 2, max(bw, bh) * 3 // 4
                ring = [(cx - radius, cy), (cx + radius, cy), (cx, cy - radius), (cx, cy + radius)]
                if any(not (0 <= px < cw and 0 <= py < ch) or pixels[px, py] > ring_limit for px, py in ring):
                    continue
                candidates.append({'label': '关闭补贴弹窗', 'x': left + (x0 + x1) // 2,
                                   'y': top + (y0 + y1) // 2})
        return candidates[0] if len(candidates) == 1 else None
    except (OSError, KeyError, ValueError, ZeroDivisionError):
        return None


def assess_cart(observation, ocr):
    platform = PACKAGES.get(observation.get('package'))
    if (not platform or not observation.get('input_allowed') or not ocr
            or ocr.get('observation_id') != observation.get('observation_id')):
        return None
    h, w = observation['height'], observation['width']
    records = [r for r in ocr.get('records', []) if isinstance(r.get('bounds'), list) and len(r['bounds']) == 4]
    header = [r for r in records if r['bounds'][1] < h * .16 and r['bounds'][0] < w * .60]
    footer = [r for r in records if r['bounds'][1] > h * .80]
    title = any('购物车' in compact(r['text']) for r in header)
    footer_text = compact(' '.join(r['text'] for r in footer))
    amount = bool(re.search(r'[¥￥]\d+(?:[.,]\d+)?', footer_text))
    structure = title and '全选' in footer_text and '结算' in footer_text and amount
    if platform == 'TAOBAO_FAMILY':
        structure = structure and '合计' in footer_text
    if not structure:
        return None
    middle = [r for r in records if h * .20 < r['bounds'][1] < h * .80]
    text = compact(' '.join(r['text'] for r in middle))
    overlays, landmarks = [], []
    if re.search(r'请输入验证码|人机验证|滑动.{0,6}验证|登录后继续|请先登录', text):
        overlays = [{'type': 'VERIFICATION', 'blocking': True, 'description': '登录或验证遮挡购物车信息'}]
    elif ('限时补贴' in text and '立即使用' in text and ('无门槛' in text or '折上' in text)):
        overlays = [{'type': 'LIMITED_TIME_SUBSIDY', 'blocking': True,
                     'description': '补贴弹窗遮挡商品规格与数量'}]
        buttons = [r for r in middle if compact(r['text']) == '立即使用']
        if len(buttons) == 1:
            close = _close_cross(observation, buttons[0]['bounds'][3] + int(h * .02))
            if close:
                landmarks.append(close)
    return {'platform': platform, 'page_type': 'CART', 'page_loaded': True, 'search_scope': 'UNKNOWN',
            'overlays': overlays, 'landmarks': landmarks, 'selected_product_visible': False,
            'cart_readiness': 'BLOCKED' if overlays else 'READY', 'evidence_source': 'pc_ocr_cart_structure'}
