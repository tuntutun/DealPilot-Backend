"""Bind offer navigation to the visible viewer, never its underlying product tree."""
import hashlib
import re


def inside(box, region):
    return isinstance(box,list) and len(box) == 4 and all(type(v) is int for v in box) and region[0] <= box[0] < box[2] <= region[2] and region[1] <= box[1] < box[3] <= region[3]


AMOUNT_HEADING = re.compile(r'金[额額颧颜]{1,2}明细')  # OCR: 金額明细 / 金颧明细 / 金额颧明细 / 金颜明细


def cart_amount_heading(observation, frame, records):
    """A known heading glyph error needs this cart's independent summary rows.

    This repairs only the viewer's name, never prices or discount amounts.
    The caller must additionally prove the close control and modal image edge.
    Taobao shows a store-discount row and an "优惠共减…合计" summary; JD shows a
    "共减" row. Both list "商品总价" first.
    """
    package=observation.get('package')
    if not observation.get('cart_offer_probe') or package not in {'com.taobao.taobao','com.jingdong.app.mall'}:
        return None
    w,h=frame['width'],frame['height']
    candidates=[row for row in records if AMOUNT_HEADING.fullmatch(row['text'].strip())
                and w*.27 < (row['bounds'][0]+row['bounds'][2])/2 < w*.73
                and h*.15 < row['bounds'][1] < h*.65]
    if len(candidates)!=1:
        return None
    heading=candidates[0]
    content=[re.sub(r'\s+','',row['text']).replace('鋪','铺') for row in records
             if heading['bounds'][3]<row['bounds'][1]<h*.85]
    if not any(text.startswith('商品总价') for text in content):
        return None
    if package=='com.taobao.taobao':
        if (not any(text.startswith('店铺优惠') for text in content)
                or not any(re.search(r'优惠共减[¥￥]?\d+(?:\.\d+)?[合台]计[¥￥]?\d',text) for text in content)):
            return None
    elif not any(re.fullmatch(r'共[减減滅]',text) for text in content):
        return None
    return heading


def close_icon(frame, heading):
    """The sheet's ✕ when OCR skipped it: one thin, square glyph at the heading row's right end."""
    from PIL import Image
    w,h=frame['width'],frame['height'];l,t,r,b=heading['bounds']
    x0,y0,x1,y1=int(w*.85),max(0,t-int(h*.015)),w-2,min(h,b+int(h*.015))
    with Image.open(frame['screenshot_path']) as im:
        if im.size!=(w,h):return None
        g=im.convert('L').crop((x0,y0,x1,y1))
    px=g.load();W,H=g.size
    border=sorted([px[x,0] for x in range(W)]+[px[x,H-1] for x in range(W)])
    bg=border[len(border)//2]
    ink=[(x,y) for y in range(H) for x in range(W) if abs(px[x,y]-bg)>70]
    if not ink:return None
    xs=[x for x,_ in ink];ys=[y for _,y in ink]
    bw=max(xs)-min(xs)+1;bh=max(ys)-min(ys)+1
    if not (w*.02<=bw<=w*.07 and .7<=bw/bh<=1.4 and len(ink)<bw*bh*.5):return None
    cells={(int((x-min(xs))*3/bw),int((y-min(ys))*3/bh)) for x,y in ink}
    if not {(0,0),(2,0),(1,1),(0,2),(2,2)}<=cells:return None  # both diagonals cross in the middle
    return {'text':'X','bounds':[x0+min(xs),y0+min(ys),x0+max(xs)+1,y0+max(ys)+1],'source':'pixels'}


def tab_records(records):
    """ML Kit can merge adjacent fixed tab labels into one header-row box.

    Split only a line consisting entirely of the known tabs and whitespace.
    The split retains that OCR row's geometry; membership promotion text never
    becomes a tab. Saved-image underline pixels still decide the selected tab.
    """
    from guided_offer_regions import valid_records
    result=[]
    pattern='|'.join(OFFER_TABS)
    for row in valid_records(records):
        text=row['text'].strip().replace('亨','享')
        matches=list(re.finditer(pattern,text))
        if not matches or re.sub(pattern,'',text).strip():continue
        if len({m[0] for m in matches})!=len(matches):continue
        l,t,r,b=row['bounds']
        for match in matches:
            box=[round(l+(r-l)*match.start()/len(text)),t,round(l+(r-l)*match.end()/len(text)),b]
            result.append({'text':match[0],'bounds':box,'source_bounds':row['bounds']})
    return result


def jd_cart_footer_proof(frame, records):
    """Read-only JD cart identity when OCR joins its heading with delivery text.

    The numeric price region is an identity landmark, never authority for a quote.
    OCR can omit its decimal; amount verification is separate from opening details.
    """
    if not frame or frame.get('package') != 'com.jingdong.app.mall':
        return False
    import guided_cart_footer as footer
    from guided_offer_regions import valid_records
    rows=valid_records(records);w,h=frame['width'],frame['height']
    pairs=[(footer.normalized(row['text']),row['bounds']) for row in rows]
    if sum(b[1]<h*.2 and b[0]<w*.65 and bool(re.match(r'^[^\u4e00-\u9fffA-Za-z0-9]*(?:我的)?购物车\(\d{1,4}\)',name)) for name,b in pairs)!=1:
        return False
    checkout=footer.checkout_records(rows,h)
    if len(checkout)!=1 or not (footer.checkout_count(checkout[0]['text']) or 0)>0:
        return False
    box=checkout[0]['bounds']
    if box[0]<w*.55 or box[3]>h*.985:
        return False
    if not any(b[1]>=h*.85 and b[2]<w*.4 and re.fullmatch(r'[O0〇○]?全选',name)
        and abs((b[1]+b[3]-box[1]-box[3])/2)<=h*.065 for name,b in pairs):
        return False
    # This is only a positional landmark for opening read-only details. A yen
    # prefix or a small zero can be misread here; neither establishes a price.
    totals=[b for name,b in pairs if re.fullmatch(r'[¥￥*yYvVxX]?(?:\d{1,8}\.[\dOo]{2}|\d{3,10})',name)
        and b[1]>=h*.85 and b[3]<=h*.985 and b[0]>=w*.3 and b[2]<=box[0]-w*.04
        and b[3]-b[1]<=h*.045 and abs((b[1]+b[3]-box[1]-box[3])/2)<=h*.065]
    return len(totals)==1


def cart_entry(frame, records):
    """Locate only the cart footer's read-only details, to the left of checkout.

    Checkout text is a geometric exclusion anchor, never an executable target.
    The native side repeats this proof on both the saved and current pixels.
    """
    if not frame or not frame.get('screenshot_path') or not frame.get('observation_id'):
        return None
    import guided_pages as pages
    import guided_cart_footer as footer
    from guided_offer_regions import valid_records
    rows=valid_records(records)
    w,h=frame['width'],frame['height']
    if pages.cart_photo_kind(frame,rows) != 'cart_screenshot':
        return None
    checkout=footer.checkout_records(rows,h)
    if len(checkout)!=1:
        return None
    check=checkout[0]['bounds']
    if check[0]<w*.55 or check[3]>h*.985:
        return None
    found=[]
    jd_proof=jd_cart_footer_proof(frame,rows)
    for row in rows:
        text=footer.normalized(row['text'])
        match=re.fullmatch(r'(?:(?:共[减減]|已[减減]|已优惠)[¥￥]?\d+(?:\.\d+)?(?:元)?[|丨1]?)?(查看明细|优惠明细)[へ^⌃∧>›入一]?',text)
        if not match and jd_proof:
            match=re.fullmatch(r'共[减減滅]{1,2}[¥￥]?\d{1,8}(?:\.\d{1,2})?(?:元)?[|丨1]?(明细)[へ^⌃∧>›人入一]?',text)
        if not match:
            continue
        l,t,r,b=row['bounds']
        if (t<h*.85 or b>h*.985 or r-l>w*.6 or b-t>h*.04 or
                abs((t+b-check[1]-check[3])/2)>h*.065):
            continue
        name=match[1];unit=(r-l)/len(text)
        box=[int(l+unit*match.start(1)),t,int(l+unit*match.end(1)),b]
        if box[0]<w*.15 or box[2]>check[0]-w*.04 or box[2]-box[0]<w*(.03 if name=='明细' else .06):
            continue
        found.append({'type':'tap','native_intent':'OPEN_DISCOUNT_PANEL','target_text':name,
            'x':(box[0]+box[2])//2,'y':(t+b)//2,'visual_offer_ref':frame['observation_id'],
            'visual_cart_offer_entry':box,'cart_checkout_bounds':check})
    return found[0] if len(found)==1 else None


def _jd_drawer_bottom(image, height):
    """Keep a verified JD tab drawer through its light background's lower edge.

    The bottom offer cards contain payment words and a fixed disclaimer. Those
    are content, not the underlying product's purchase toolbar. Sample the
    outer margins, outside the text/cards, to exclude the dark system bar.
    """
    for y in range(height-1, int(height*.9), -1):
        if all(image.getpixel((x,y))>=225 for x in (0,1,2,29,30,31)):
            return min(y+1,int(height*.985))
    return int(height*.94)


def identify(observation, frame, records):
    import guided_pages as pages
    if not frame or not records:
        return None
    w, h = frame['width'], frame['height']
    from guided_offer_regions import valid_records
    records=[row for row in valid_records(records)
             if row.get('source_frame_ref',frame['observation_id'])==frame['observation_id']]
    labels = [r.get('text', '') for r in records]
    if any(pages.SENSITIVE.search(s) for s in labels):
        return None
    close = [r for r in records if r.get('text', '').strip() in {'X', 'x', '×', '✕', '✖', '关闭'}
             and len(r.get('bounds', [])) == 4 and r['bounds'][0] > w * .7 and r['bounds'][1] < h * .7]
    heading = pages.panel_heading(observation)
    amount_heading = cart_amount_heading(observation, frame, records)
    image_heading = next((r for r in records if observation.get('cart_offer_probe') and
        r['text'].strip() in {'优惠明细','优惠详情','价格明细','优惠说明','已享优惠'} and
        w*.15 < (r['bounds'][0]+r['bounds'][2])/2 < w*.85 and h*.15 < r['bounds'][1] < h*.8), None)
    image_heading = amount_heading or image_heading
    tab_rows=tab_records(records)
    tab_strip=any(len({r['text'].strip().replace('亨','享') for r in tab_rows
        if min(first['bounds'][3],r['bounds'][3])>max(first['bounds'][1],r['bounds'][1])})>=2 for first in tab_rows)
    # The last JD section can contain only a membership saving ("额外省")
    # and usage restrictions. Its fixed offer tabs still identify the same
    # viewer; requiring a coupon/reduction keyword here discarded that saved
    # frame and aborted the remaining tab tour. The close icon, modal pixels
    # and tab geometry below remain mandatory; these are not payment actions.
    jd_tabs = observation.get('package') == 'com.jingdong.app.mall' and tab_strip
    if not (pages.breakdown(labels) or jd_tabs
            or (heading or image_heading or tab_strip) and any(pages.OFFER.search(s) for s in labels)):
        return None
    if not close and amount_heading:
        close = [c for c in [close_icon(frame, amount_heading)] if c]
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
            # The amount title is large and shares the close icon's row. Start
            # above its observed box so black heading glyphs are not the edge.
            start=min(close_box[1],amount_heading['bounds'][1]-8) if amount_heading else close_box[1]
            for y in range(start, max(0, close_box[1] - int(h * .15)), -1):
                row = [small.getpixel((x, y)) for x in range(3, 29)]
                if sum(v >= 225 for v in row) < len(row) * .85:
                    top = y + 1
                    break
            jd_bottom=_jd_drawer_bottom(small,h) if observation.get('package')=='com.jingdong.app.mall' and tab_strip else None
    footer = [r['bounds'][1] for r in records if len(r.get('bounds', [])) == 4
              and r['bounds'][1] > h * .8 and re.search(r'加入购物车|领券购买|立即购买|结算|支付', r.get('text', ''))]
    bottom = jd_bottom if jd_bottom is not None else min(footer) - 8 if footer else int(h * .94)
    if bottom - close_box[3] < h * .18:
        return None
    bounds = [0, top, w, bottom]
    if amount_heading and (not inside(amount_heading['bounds'],bounds)
                           or amount_heading['bounds'][1]>close_box[3]
                           or abs((sum(amount_heading['bounds'][1::2])-sum(close_box[1::2]))/2)>h*.06):
        return None
    content = [int(w * .06), close_box[3] + 8, int(w * .94), bottom - 8]
    return {'ref': frame['observation_id'], 'bounds': bounds, 'content_bounds': content,
            'close_bounds': close_box, 'source': 'saved_image',
            'name': ('金额明细' if amount_heading else '京东优惠明细' if observation.get('package')=='com.jingdong.app.mall' and tab_strip else
                     pages.label(heading) if heading else image_heading['text'].strip() if image_heading else '商品优惠明细'),
            **({'kind':'cart_amount_breakdown','heading_bounds':amount_heading['bounds'],
                'image':frame['screenshot_path']} if amount_heading else {})}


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
    if cart_discount_state(observation,records) in {'collapsed','unknown'}:
        return False
    from guided_offer_regions import valid_records
    left, top, right, bottom = surface['content_bounds']
    rows = [r for r in valid_records(records) if inside(r['bounds'], surface['bounds']) and r['bounds'][1] >= top]
    disclaimers=[r for r in rows if DISCLAIMER.search(r['text'].strip())]
    if disclaimers:
        edge=min(r['bounds'][1] for r in disclaimers)
        content=[r for r in rows if r['bounds'][3]<=edge]
        # The estimate disclaimer is a sticky footer on Taobao. After expanding
        # applied offers it remains visible while another card is clipped above it.
        # Require blank space before that footer; its text alone proves no end.
        if content and edge-max(r['bounds'][3] for r in content)>max(80,(bottom-top)*.08):return True
        return False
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
    amount_section=cart_discount_section(observation, records, visited)
    if amount_section:
        return amount_section
    from guided_offer_regions import valid_records
    for row in valid_records(records):
        text=row['text'].replace('已亨优惠详情','已享优惠详情')
        # JD exposes remaining rows as "查看更多(1)" inside this drawer.
        # Match the entire short label, not a link to another product/activity.
        more = re.fullmatch(r'\s*查看更多\s*(?:[（(]\d{1,2}[)）])?\s*[vV∨⌄﹀<>›]?\s*',text)
        # JD's applied-offer card folds its rows behind "全部优惠(2)".
        every = re.fullmatch(r'\s*全部优惠\s*[（(]\d{1,2}[)）]\s*[vV∨⌄﹀<>›]?\s*',text)
        labels=('已享优惠详情','展开优惠明细','查看全部优惠') + (('查看更多',) if more else ()) + (('全部优惠',) if every else ())
        for label in labels:
            if label in visited or label not in text or not inside(row['bounds'],surface['bounds']): continue
            if re.search(r'领取|领券|入会|开通|购买|结算',row['text']): continue
            l,t,r,b=row['bounds']; unit=(r-l)/len(text); index=text.index(label)
            box=[int(l+unit*index),t,int(l+unit*(index+len(label))),b]
            return {'type':'tap','native_intent':'OPEN_OFFER_SECTION','target_text':label,
                'x':(box[0]+box[2])//2,'y':(t+b)//2,'visual_offer_ref':surface['ref'],
                'offer_bounds':surface['bounds'],'visual_offer_control':box}
    return None


# Folded rows of a cart "金额明细" sheet (Taobao, JD). Only these labels expand.
BREAKDOWN_ROWS = ('店铺优惠', '店铺满减', '官方立减', '平台优惠', '跨店满减', '促销', '优惠券', '红包')
# A negative amount, optionally followed by the arrow as OCR saw it; nothing else.
NEGATIVE_AMOUNT = re.compile(r'[-−－一~]\s*[¥￥yY]?\s*\d[\d.,]*\s*[vV∨⌄﹀^⌃∧<>、]?')


def chevron(path, box, width):
    """State of the small ∨/∧ after an amount, read from pixels, not OCR.

    OCR drops or misreads the arrow ("一¥115v", "-¥22.01 ", a separate "V").
    The arrow is the right-most glyph, separated from the digits, wider than
    tall and much shorter than the digits; ∨ is wide at the top, ∧ at the bottom.
    Returns (state, bounds) or (None, None).
    """
    from PIL import Image
    l, t, r, b = box
    with Image.open(path) as im:
        x0, x1 = max(0, l), min(im.width, r+int(width*.06))
        y0, y1 = max(0, t-4), min(im.height, b+4)
        g = im.convert('L').crop((x0, y0, x1, y1))
    W, H = g.size
    px = g.load()
    border = sorted([px[x, 0] for x in range(W)]+[px[x, H-1] for x in range(W)])
    bg = border[len(border)//2]
    ink = [[abs(px[x, y]-bg) > 70 for x in range(W)] for y in range(H)]
    runs = []
    for x in range(W):
        if any(ink[y][x] for y in range(H)):
            if runs and x-runs[-1][1] <= 3:
                runs[-1][1] = x
            else:
                runs.append([x, x])
    if len(runs) < 2:
        return None, None
    s, e = runs[-1]
    rows = [y for y in range(H) if any(ink[y][x] for x in range(s, e+1))]
    top, bottom = rows[0], rows[-1]
    ih, iw = bottom-top+1, e-s+1
    if runs[-1][0]-runs[-2][1] < 4 or iw < ih*1.2 or ih > (b-t)*.6 or ih < 4:
        return None, None
    def spread(y):
        xs = [x for x in range(s, e+1) if ink[y][x]]
        return xs[-1]-xs[0]+1 if xs else 0
    third = max(1, ih//3)
    upper = max(spread(y) for y in range(top, top+third))
    lower = max(spread(y) for y in range(bottom-third+1, bottom+1))
    bounds = [x0+s, y0+top, x0+e+1, y0+bottom+1]
    if upper >= lower*1.6:
        return 'collapsed', bounds
    if lower >= upper*1.6:
        return 'expanded', bounds
    return None, None


def breakdown_rows(observation, records):
    """Known labelled rows of this sheet whose amount ends in a visible arrow."""
    surface = observation.get('offer_surface') or {}
    if surface.get('kind') != 'cart_amount_breakdown' or not surface.get('ref') or not surface.get('image'):
        return []
    from guided_offer_regions import valid_records
    rows = [r for r in valid_records(records) if inside(r['bounds'], surface['bounds'])
            and r.get('source_frame_ref', surface['ref']) == surface['ref']]
    w = observation['width']
    top, bottom = surface['content_bounds'][1], surface['content_bounds'][3]
    found = []
    for label in rows:
        text = re.sub(r'\s+', '', label['text']).replace('鋪', '铺')
        name = next((n for n in BREAKDOWN_ROWS if text.startswith(n)), None)
        lb = label['bounds']
        if not name or lb[0] > w*.4 or not (top < lb[1] and lb[3] < bottom):
            continue
        amounts = [a for a in rows if a['bounds'][0] > w*.55 and NEGATIVE_AMOUNT.fullmatch(a['text'].strip())
                   and min(lb[3], a['bounds'][3])-max(lb[1], a['bounds'][1])
                   >= min(lb[3]-lb[1], a['bounds'][3]-a['bounds'][1])*.5]
        if len(amounts) != 1:
            continue
        state, arrow = chevron(surface['image'], amounts[0]['bounds'], w)
        if state:
            found.append({'label': name, 'label_bounds': lb, 'amount': amounts[0]['bounds'],
                          'state': state, 'arrow': arrow})
    # Two labels on one amount line means the row pairing is not proven.
    return [row for row in found if sum(other['amount'] == row['amount'] for other in found) == 1]


def cart_discount_state(observation, records):
    """None outside this drawer; collapsed/expanded only with a visible arrow."""
    if (observation.get('offer_surface') or {}).get('kind')!='cart_amount_breakdown':
        import guided_pages as pages
        heading=pages.panel_heading(observation)
        if observation.get('package')=='com.taobao.taobao' and (
                (observation.get('offer_surface') or {}).get('name')=='金额明细'
                or heading and pages.label(heading)=='金额明细'):
            return 'unknown'
        return None
    rows=breakdown_rows(observation, records)
    if any(row['state']=='collapsed' for row in rows):
        return 'collapsed'
    if rows or observation.get('package')!='com.taobao.taobao':
        return 'expanded'
    return 'unknown'  # Taobao always folds its store discount; no arrow means unread.


def cart_discount_section(observation, records, visited):
    """Expand one folded summary row by its own arrow, never a claim control or checkout button."""
    surface=observation.get('offer_surface') or {}
    for row in breakdown_rows(observation, records):
        if row['state']!='collapsed' or row['label'] in visited:
            continue
        l,t,r,b=row['arrow'];pad=14
        box=[max(surface['bounds'][0],l-pad),t-pad,min(surface['bounds'][2],r+pad),b+pad]
        return {'type':'tap','native_intent':'OPEN_OFFER_SECTION','target_text':row['label'],
            'x':(box[0]+box[2])//2,'y':(box[1]+box[3])//2,'visual_offer_ref':surface['ref'],
            'offer_bounds':surface['bounds'],'visual_offer_control':box,'visual_breakdown_row':True,
            'cart_discount_amount_bounds':row['amount']}
    return None


OFFER_TABS = ('已享受优惠', '可再享优惠', '开通立享')


def tabs(observation, frame, records):
    """Read JD's fixed drawer tab strip, never the similarly named membership CTA.

    At least two short labels must share one header row. A tab is visited only
    when its red underline is present in this saved image, not because a tap
    was dispatched or because the page has stopped scrolling.
    """
    surface=observation.get('offer_surface')
    if not surface or not frame: return None
    height=surface['bounds'][3]-surface['bounds'][1]
    candidates=[]
    for row in tab_records(records):
        label=row['text'].strip().replace('亨','享')
        box=row['bounds']
        if (label in OFFER_TABS and inside(box,surface['bounds'])
                and surface['close_bounds'][3] <= box[1]
                and box[3] <= surface['bounds'][1]+height*.15
                and box[2]-box[0] <= frame['width']*.4):
            candidates.append({'name':label,'bounds':box})
    groups=[]
    for first in candidates:
        a=first['bounds']
        group=[r for r in candidates if min(a[3],r['bounds'][3])>max(a[1],r['bounds'][1])]
        if len({r['name'] for r in group})>=2:
            groups.append(group)
    if not groups:
        return {'expected':list(OFFER_TABS),'controls':{},'selected':None,'ref':frame['observation_id']} if candidates else None
    group=min(groups,key=lambda rows:min(r['bounds'][1] for r in rows))
    controls={r['name']:r['bounds'] for r in group}
    selected=[]
    from PIL import Image
    with Image.open(frame['screenshot_path']) as image:
        image=image.convert('RGB')
        for name,box in controls.items():
            l,t,r,b=box; line=b-t; center=(l+r)//2
            strip=image.crop((max(l,center-int((r-l)*.35)),b+2,
                              min(r,center+int((r-l)*.35)),min(frame['height'],b+int(line*.95))))
            red=sum(1 for red,green,blue in strip.getdata() if red>175 and green<130 and blue<150 and red>green*1.6)
            if red>max(10,(r-l)*.15): selected.append(name)
    return {'expected':list(OFFER_TABS),'controls':controls,
            'selected':selected[0] if len(selected)==1 else None,'ref':frame['observation_id']}


def tab_action(observation, group, name):
    surface=observation.get('offer_surface')
    box=group.get('controls',{}).get(name) if group else None
    if not surface or not box or name not in OFFER_TABS or surface['ref']!=group['ref']: return None
    l,t,r,b=box
    return {'type':'tap','native_intent':'OPEN_OFFER_SECTION','target_text':name,
            'x':(l+r)//2,'y':(t+b)//2,'visual_offer_ref':surface['ref'],
            'offer_bounds':surface['bounds'],'visual_offer_control':box,'visual_offer_tab':True}


SHIFT_SCALE = 4
SHIFT_MATCH_ERROR = 12  # mean |grey difference| of the overlapping strips, 0..255


def content_shift(before_frame, after_frame, bounds, requested):
    """How far a viewer's content actually moved between two captures, in pixels.

    0.6.0 (Taobao cart 金额明细): the drawer content fitted, every 1134 px
    swipe moved it 0-8 px and bounced back, but a countdown kept the pixel hash
    changing, so ten swipes and ten model reads followed. The best vertical
    alignment of the two content strips measures the real movement instead.
    Returns None when no alignment matches (the viewer changed or closed).
    """
    from PIL import Image, ImageChops, ImageStat
    if not (before_frame and after_frame and isinstance(bounds, (list, tuple)) and len(bounds) == 4):
        return None
    if (before_frame.get('width'), before_frame.get('height')) != (after_frame.get('width'), after_frame.get('height')):
        return None
    l, t, r, b = bounds
    if r - l < 40 or b - t < 80:
        return None
    try:
        with Image.open(before_frame['screenshot_path']) as one, Image.open(after_frame['screenshot_path']) as two:
            size = ((r - l) // SHIFT_SCALE, (b - t) // SHIFT_SCALE)
            a = one.convert('L').crop((l, t, r, b)).resize(size, Image.BILINEAR)
            c = two.convert('L').crop((l, t, r, b)).resize(size, Image.BILINEAR)
    except (OSError, KeyError):
        return None
    width, height = size
    reach = max(8, int(abs(requested) * 1.25) // SHIFT_SCALE + 8)
    best = None
    for step in range(-8, min(reach, height - height // 4)):
        overlap = height - abs(step)
        if overlap < height // 4:
            continue
        # Content moving up by `step`: before[y + step] == after[y].
        top_a, top_c = max(step, 0), max(-step, 0)
        error = ImageStat.Stat(ImageChops.difference(a.crop((0, top_a, width, top_a + overlap)),
                                                     c.crop((0, top_c, width, top_c + overlap)))).mean[0]
        if best is None or error < best[0] - 1e-9 or (abs(error - best[0]) <= 1e-9 and abs(step) < abs(best[1])):
            best = (error, step)
    if best is None or best[0] > SHIFT_MATCH_ERROR:
        return None
    return {'shift_px': best[1] * SHIFT_SCALE, 'error': round(best[0], 2)}


def scroll_stalled(shift, requested):
    """A gesture that moved the content less than a tenth of its length reached the end."""
    return bool(shift is not None and abs(shift['shift_px']) <= max(12, abs(requested) * .1))
