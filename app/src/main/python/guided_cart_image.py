"""Locate opaque cart rows using image geometry and independent OCR evidence."""
import re

import guided_pages as pages
from guided_offer_regions import texts_match, local_records
from guided_offer_surface import inside


def checkbox_state(frame, bounds):
    """Recognize only a small ring or filled orange checkbox in the row gutter."""
    from PIL import Image
    if not isinstance(bounds, list) or len(bounds) != 4 or not all(type(v) is int for v in bounds):
        return None
    l,t,r,b = bounds
    w,h = frame['width'],frame['height']
    if not (0 <= l < r <= w*.15 and h*.1 < t < b < h*.85
            and w*.018 <= r-l <= w*.09 and .7 <= (r-l)/(b-t) <= 1.4):
        return None
    with Image.open(frame['screenshot_path']) as im:
        im=im.convert('RGB').crop(bounds).resize((32,32))
        pixels=list(im.getdata())
        orange=sum(red>180 and 30<green<190 and blue<130 and red>green*1.2 for red,green,blue in pixels)
        if orange > 32*32*.3:
            return True
        center=[im.getpixel((x,y)) for x in range(11,21) for y in range(11,21)]
        ring=[im.getpixel((x,y)) for x in range(32) for y in range(32) if 10**2 <= (x-15.5)**2+(y-15.5)**2 <= 16**2]
        if (sum(min(p)>235 for p in center) >= 95 and orange == 0
                and sum(max(p)-min(p)<25 and 80<sum(p)/3<225 for p in ring)>len(ring)*.14):
            return False
    return None


def supplement(facts, model, words, frame, title, quantity):
    if facts.get('title') or not model.get('target_found') or not pages.cart_name_matches(title,model.get('product_title')):
        return
    rect=model.get('row_bounds')
    w,h=frame['width'],frame['height']
    if not isinstance(rect,list) or len(rect)!=4 or not all(type(n) is int for n in rect): return
    if not inside(rect,[0,int(h*.08),w,int(h*.87)]) or rect[3]-rect[1]>h*.6: return
    matching=[r for r in words if pages.cart_name_matches(title,r.get('text'))]
    if not matching or not all(inside(r.get('bounds',[]),rect) for r in matching): return
    local=local_records(rect,words)
    configs=[str(v['value']) for v in model.get('configuration',[]) if v.get('value')]
    if not configs or not all(any(texts_match(v,r['text']) for r in local) for v in configs): return
    qty=model.get('quantity')
    qty_box=model.get('quantity_bounds')
    if type(qty) is not int or qty<1 or not isinstance(qty_box,list) or not inside(qty_box,rect): return
    qty_words=local_records(qty_box,local)
    if not any(re.fullmatch(r'(?:数量[:： ]*|[×xX]\s*)?'+str(qty)+r'(?:件)?',r['text'].strip()) for r in qty_words): return
    box=model.get('checkbox_bounds')
    selected=checkbox_state(frame,box) if isinstance(box,list) and inside(box,rect) else None
    facts.update(title=model['product_title'], row_bounds=rect, spec='、'.join(configs),quantity=qty,
        matching_rows=1, selected=selected, image_row_ref=frame['observation_id'], checkbox_bounds=box,
        row_evidence={'source':'image_and_ocr','ref':frame['observation_id']})
    pages.read_cart_total(facts,words,h,quantity)
    pages.bind_selected_price(facts)


def selection_action(facts, frame):
    if (not frame or facts.get('image_row_ref') != frame['observation_id'] or facts.get('selected') is not False
            or not facts.get('selected_sku_in_cart') or facts.get('selected_count') != 0):
        return None
    box=facts.get('checkbox_bounds')
    if checkbox_state(frame,box) is not False: return None
    l,t,r,b=box
    return {'type':'tap','native_intent':'SELECT_CART_ROW','target_text':'勾选本次所选商品',
        'x':(l+r)//2,'y':(t+b)//2,'visual_cart_ref':frame['observation_id'],
        'cart_row_bounds':facts['row_bounds'],'cart_checkbox_bounds':box}
