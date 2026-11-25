"""Bind offer navigation to the visible viewer, never its underlying product tree."""
import hashlib
import re


def inside(box, region):
    return isinstance(box,list) and len(box) == 4 and all(type(v) is int for v in box) and region[0] <= box[0] < box[2] <= region[2] and region[1] <= box[1] < box[3] <= region[3]


def identify(observation, frame, records):
    import guided_pages as pages
    if not frame or not records:
        return None
    w, h = frame['width'], frame['height']
    from guided_offer_regions import valid_records
    records=valid_records(records)
    labels = [r.get('text', '') for r in records]
    if any(pages.SENSITIVE.search(s) for s in labels):
        return None
    close = [r for r in records if r.get('text', '').strip() in {'X', 'x', '×', '✕', '✖', '关闭'}
             and len(r.get('bounds', [])) == 4 and r['bounds'][0] > w * .7 and r['bounds'][1] < h * .7]
    heading = pages.panel_heading(observation)
    if not (pages.breakdown(labels) or heading and any(pages.OFFER.search(s) for s in labels)):
        return None
    if len(close) != 1:
        # Accessible viewers retain their native scoped controls. Never invent
        # a visual drawer from a background heading or missing close icon.
        return None
    else:
        close_box = close[0]['bounds']
        top = close_box[1]
        # The modal's light background has a visible top edge above its close icon.
        # Search only around that observed icon; this does not classify arbitrary pages.
        from PIL import Image
        with Image.open(frame['screenshot_path']) as im:
            small = im.convert('L').resize((32, h))
            for y in range(close_box[1], max(0, close_box[1] - int(h * .15)), -1):
                row = [small.getpixel((x, y)) for x in range(3, 29)]
                if sum(v >= 225 for v in row) < len(row) * .85:
                    top = y + 1
                    break
    footer = [r['bounds'][1] for r in records if len(r.get('bounds', [])) == 4
              and r['bounds'][1] > h * .8 and re.search(r'加入购物车|领券购买|立即购买|结算|支付', r.get('text', ''))]
    bottom = min(footer) - 8 if footer else int(h * .94)
    if bottom - close_box[3] < h * .18:
        return None
    bounds = [0, top, w, bottom]
    content = [int(w * .06), close_box[3] + 8, int(w * .94), bottom - 8]
    return {'ref': frame['observation_id'], 'bounds': bounds, 'content_bounds': content,
            'close_bounds': close_box, 'source': 'saved_image',
            'name': pages.label(heading) if heading else '商品优惠明细'}


# Taobao closes its drawer with an estimate disclaimer under the last offer.
DISCLAIMER = re.compile(r'^以上(?:优惠|价格|金额).{0,40}(?:预估|仅供参考|查看详情)')


def content_ended(observation, records):
    """The whole drawer content is already on screen: no scroll can reveal more.

    Either the platform's closing disclaimer is visible, or the offer rows stop
    well above the drawer's bottom edge with blank space below them.
    """
    surface = observation.get('offer_surface')
    if not surface or not records:
        return False
    from guided_offer_regions import valid_records
    left, top, right, bottom = surface['content_bounds']
    rows = [r for r in valid_records(records) if inside(r['bounds'], surface['bounds']) and r['bounds'][1] >= top]
    if any(DISCLAIMER.search(r['text'].strip()) for r in rows):
        return True
    if len(rows) < 2:
        return False
    return bottom - max(r['bounds'][3] for r in rows) > (bottom - top) * .35


def bind(observation, frame, records):
    surface = identify(observation, frame, records)
    if not surface:
        return observation
    visible = [r for r in records if inside(r.get('bounds', []), surface['bounds'])]
    # Background native nodes may still report isVisibleToUser=true. Only retain
    # nodes whose own text and bounds are independently visible in this viewer.
    def supported(node):
        text = re.sub(r'\W', '', node.get('text', ''))
        return bool(text) and inside(node.get('bounds', []), surface['bounds']) and any(
            text in re.sub(r'\W', '', r.get('text', '')) for r in visible)
    return {**observation, 'offer_surface': surface, 'visual_breakdown': True,
            'targets': [n for n in observation['targets'] if supported(n)]}


def signature(observation, frame):
    surface = observation.get('offer_surface')
    if not surface or not frame:
        return None
    from PIL import Image
    with Image.open(frame['screenshot_path']) as im:
        pixels = bytes(v // 16 for v in im.crop(surface['content_bounds']).convert('L').resize((48, 64)).getdata())
    return hashlib.sha256(pixels).hexdigest()


def background_moved(before, before_frame, after, after_frame):
    """A stationary viewer with a moving backdrop is a misrouted gesture, not its end."""
    if not (before.get('offer_surface') and after.get('offer_surface') and before_frame and after_frame):
        return False
    if signature(before,before_frame) != signature(after,after_frame):
        return False
    top=min(before['offer_surface']['bounds'][1],after['offer_surface']['bounds'][1])
    h=before_frame['height']; w=before_frame['width']
    if top < h*.15: return False
    from PIL import Image, ImageChops, ImageStat
    with Image.open(before_frame['screenshot_path']) as a, Image.open(after_frame['screenshot_path']) as b:
        rect=(0,int(h*.05),w,top-8)
        return ImageStat.Stat(ImageChops.difference(a.convert('RGB').crop(rect),b.convert('RGB').crop(rect))).mean[0]>6


def scroll(observation):
    surface = observation.get('offer_surface')
    if not surface:
        return None
    l, t, r, b = surface['content_bounds']
    return {'type': 'swipe', 'native_intent': 'SCROLL_OFFER_CONTENT', 'target_text': '浏览优惠抽屉',
            'x1': (l+r)//2, 'x2': (l+r)//2, 'y1': int(b-(b-t)*.12), 'y2': int(t+(b-t)*.18),
            'duration_ms': 410, 'visual_offer_ref': surface['ref'], 'offer_bounds': surface['bounds']}


def close(observation):
    surface = observation.get('offer_surface')
    if not surface:
        return None
    l, t, r, b = surface['close_bounds']
    return {'type': 'tap', 'native_intent': 'CLOSE_OFFER_VIEW', 'target_text': '关闭优惠抽屉',
            'x': (l+r)//2, 'y': (t+b)//2, 'visual_offer_ref': surface['ref'],
            'offer_bounds': surface['bounds'], 'visual_offer_close': [l,t,r,b]}


def expand(observation, records, visited):
    surface=observation.get('offer_surface')
    if not surface: return None
    from guided_offer_regions import valid_records
    for row in valid_records(records):
        text=row['text'].replace('已亨优惠详情','已享优惠详情')
        for label in ('已享优惠详情','展开优惠明细','查看全部优惠'):
            if label in visited or label not in text or not inside(row['bounds'],surface['bounds']): continue
            if re.search(r'领取|领券|入会|开通|购买|结算',row['text']): continue
            l,t,r,b=row['bounds']; unit=(r-l)/len(text); index=text.index(label)
            box=[int(l+unit*index),t,int(l+unit*(index+len(label))),b]
            return {'type':'tap','native_intent':'OPEN_OFFER_SECTION','target_text':label,
                'x':(box[0]+box[2])//2,'y':(t+b)//2,'visual_offer_ref':surface['ref'],
                'offer_bounds':surface['bounds'],'visual_offer_control':box}
    return None
