"""Bind offer navigation to the visible viewer, never its underlying product tree."""
import hashlib
import re


def inside(box, region):
    return isinstance(box,list) and len(box) == 4 and all(type(v) is int for v in box) and region[0] <= box[0] < box[2] <= region[2] and region[1] <= box[1] < box[3] <= region[3]


def cart_amount_heading(observation, frame, records):
    """A known heading glyph error needs this cart's independent summary rows.

    This repairs only the viewer's name, never prices or discount amounts.
    The caller must additionally prove the close control and modal image edge.
    """
    if not observation.get('cart_offer_probe') or observation.get('package') != 'com.taobao.taobao':
        return None
    w,h=frame['width'],frame['height']
    candidates=[row for row in records if row['text'].strip() in {'金额明细','金額明细','金颧明细'}
                and w*.27 < (row['bounds'][0]+row['bounds'][2])/2 < w*.73
                and h*.15 < row['bounds'][1] < h*.65]
    if len(candidates)!=1:
        return None
    heading=candidates[0]
    content=[row['text'].strip().replace('鋪','铺') for row in records
             if heading['bounds'][3]<row['bounds'][1]<h*.85]
    if (not any(text=='商品总价' for text in content) or not any(text=='店铺优惠' for text in content)
            or not any(re.search(r'优惠共减[¥￥]?\d+(?:\.\d+)?\s*[合台]计[¥￥]?\d',text) for text in content)):
        return None
    return heading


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
                           or amount_heading['bounds'][3]>close_box[3]
                           or abs((sum(amount_heading['bounds'][1::2])-sum(close_box[1::2]))/2)>h*.06):
        return None
    content = [int(w * .06), close_box[3] + 8, int(w * .94), bottom - 8]
    return {'ref': frame['observation_id'], 'bounds': bounds, 'content_bounds': content,
            'close_bounds': close_box, 'source': 'saved_image',
            'name': ('金额明细' if amount_heading else '京东优惠明细' if observation.get('package')=='com.jingdong.app.mall' and tab_strip else
                     pages.label(heading) if heading else image_heading['text'].strip() if image_heading else '商品优惠明细'),
            **({'kind':'cart_amount_breakdown','heading_bounds':amount_heading['bounds']} if amount_heading else {})}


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
        labels=('已享优惠详情','展开优惠明细','查看全部优惠') + (('查看更多',) if more else ())
        for label in labels:
            if label in visited or label not in text or not inside(row['bounds'],surface['bounds']): continue
            if re.search(r'领取|领券|入会|开通|购买|结算',row['text']): continue
            l,t,r,b=row['bounds']; unit=(r-l)/len(text); index=text.index(label)
            box=[int(l+unit*index),t,int(l+unit*(index+len(label))),b]
            return {'type':'tap','native_intent':'OPEN_OFFER_SECTION','target_text':label,
                'x':(box[0]+box[2])//2,'y':(t+b)//2,'visual_offer_ref':surface['ref'],
                'offer_bounds':surface['bounds'],'visual_offer_control':box}
    return None


def _cart_discount_control(observation, records):
    surface=observation.get('offer_surface') or {}
    if (observation.get('package')!='com.taobao.taobao' or surface.get('kind')!='cart_amount_breakdown'
            or not surface.get('ref')):
        return None
    from guided_offer_regions import valid_records
    rows=[r for r in valid_records(records) if inside(r['bounds'],surface['bounds'])
          and r.get('source_frame_ref',surface['ref'])==surface['ref']]
    w=observation['width'];h=observation['height']
    labels=[r for r in rows if r['text'].strip().replace('鋪','铺')=='店铺优惠'
            and r['bounds'][0]<w*.4 and r['bounds'][2]<w*.55
            and surface['content_bounds'][1]<r['bounds'][1]<surface['content_bounds'][3]-h*.06]
    matches=[]
    for label in labels:
        l,t,r,b=label['bounds']
        for amount in rows:
            box=amount['bounds'];text=re.sub(r'\s+','',amount['text'])
            matched=re.fullmatch(r'[-−][¥￥](\d+(?:\.\d{1,2})?)([vV∨﹀⌄^⌃∧↑])',text)
            if (not matched or not any(c in '123456789' for c in matched[1])
                    or box[0]<w*.65 or box[1]<surface['content_bounds'][1]
                    or box[3]>surface['content_bounds'][3] or max(b-t,box[3]-box[1])>h*.055
                    or min(b,box[3])-max(t,box[1])<min(b-t,box[3]-box[1])*.5):
                continue
            matches.append({'label':label['bounds'],'amount':box,
                            'state':'collapsed' if matched[2] in 'vV∨﹀⌄' else 'expanded'})
    return matches[0] if len(matches)==1 else None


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
    control=_cart_discount_control(observation, records)
    return control['state'] if control else 'unknown'


def cart_discount_section(observation, records, visited):
    """Expand a folded summary row, never a claim control or checkout button."""
    if '店铺优惠' in visited:
        return None
    control=_cart_discount_control(observation, records)
    if not control or control['state']!='collapsed':
        return None
    surface=observation['offer_surface'];l,t,r,b=control['label']
    return {'type':'tap','native_intent':'OPEN_OFFER_SECTION','target_text':'店铺优惠',
        'x':(l+r)//2,'y':(t+b)//2,'visual_offer_ref':surface['ref'],
        'offer_bounds':surface['bounds'],'visual_offer_control':control['label'],
        'visual_cart_discount_section':True,'cart_discount_heading_bounds':surface['heading_bounds'],
        'cart_discount_amount_bounds':control['amount']}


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
