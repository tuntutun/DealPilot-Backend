"""Locate opaque cart rows using image geometry and independent OCR evidence."""
import re
import copy
from functools import lru_cache
from pathlib import Path

import guided_pages as pages
from guided_offer_regions import local_records, valid_records, fragment_matches
from guided_offer_surface import inside


def _selected_fill(red, green, blue):
    """A vivid checkbox fill of any hue: Taobao orange, JD red (255,16,36 in the 0.6.0 run).

    The shape, not the brand colour, decides: a solid saturated disc in the
    checkbox column with a white tick is checked; a grey ring is unchecked.
    """
    return max(red,green,blue)>=180 and max(red,green,blue)-min(red,green,blue)>=120


def checkbox_state(frame, bounds):
    """Recognize only a small grey ring or a solid vivid (any hue) checkbox in the row gutter."""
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
        orange=sum(_selected_fill(red,green,blue) for red,green,blue in pixels)
        if orange > 32*32*.3:
            return True
        center=[im.getpixel((x,y)) for x in range(11,21) for y in range(11,21)]
        ring=[im.getpixel((x,y)) for x in range(32) for y in range(32) if 10**2 <= (x-15.5)**2+(y-15.5)**2 <= 16**2]
        if (sum(min(p)>235 for p in center) >= 95 and orange == 0
                and sum(max(p)-min(p)<25 and 80<sum(p)/3<225 for p in ring)>len(ring)*.14):
            return False
    return None


def contract(data, schema):
    """Coordinate units are part of the JSON output, not a prompt convention."""
    if data.get('subtask') != 'CART_FACTS' or not data.get('runtime_contract'):
        return
    cart = schema['properties']['data']['properties']['cart']
    cart['properties']['coordinate_space'] = {'type': 'string', 'enum': ['normalized_1000']}
    cart['required'].append('coordinate_space')
    for key in ('row_bounds','checkbox_bounds','quantity_bounds'):
        cart['properties'][key]['items']['maximum']=1000
        cart['properties'][key]['description']=cart['properties'][key]['description'].replace('原图矩形','0..1000 归一化坐标矩形')
    keys=['product_title','shop','configuration','quantity','row_bounds','checkbox_bounds','quantity_bounds']
    cart['properties']['visible_items']={'type':'array','maxItems':20,'items':{'type':'object',
        'properties':{k:copy.deepcopy(cart['properties'][k]) for k in keys},'required':keys,'additionalProperties':False},
        'description':'当前购物车可见的各商品行，包括未勾选和已勾选项；排除店铺标题和全选。所有坐标属于 current_cart 图片。'}
    cart['required'].append('visible_items')
    data['cart_geometry'] = {'image_dimensions': data.get('image_dimensions'),
        'output_coordinate_space':'normalized_1000','coordinate_extent':{'width':1000,'height':1000},
        'bounds_order': ['left', 'top', 'right', 'bottom'], 'unknown_bounds': [],
        'row_includes': ['item_checkbox', 'title', 'configuration', 'quantity'],
        'row_excludes': ['shop_header', 'other_item', 'footer']}


def _configuration_matches(value, records, title):
    return fragment_matches(value,records) or (pages.cart_name_matches(title,value)
        and any(pages.cart_name_matches(value,r['text']) for r in records))


def _ocr_geometry(model, words, frame, title, allow_other_rows):
    """Recover a row from independent OCR anchors, never reinterpret coordinate units."""
    if model.get('coordinate_space') != 'normalized_1000':return None
    w,h=frame['width'],frame['height']
    records=valid_records(words)
    anchors=[r for r in records if pages.cart_name_matches(title,r['text']) and h*.08<r['bounds'][1]<h*.8]
    configs=[str(v['value']) for v in model.get('configuration',[]) if v.get('value')]
    if not configs or (len(anchors)>1 and not allow_other_rows):return None
    candidates=[]
    for anchor in anchors:
        box=anchor['bounds'];line=box[3]-box[1]
        top=max(int(h*.08),box[1]-min(int(h*.01),line//2))
        end=min(int(box[1]+h*.14),int(h*.85))
        # A different product/store starts a new row. Its attributes cannot
        # support this candidate even when color and capacity happen to agree.
        boundaries=[r['bounds'][1] for r in records if r['bounds'][1]>box[3]+line
                    and (re.search(r'旗舰店|专卖店|自营店',r['text']) or r in anchors)]
        if boundaries:end=min(end,min(boundaries)-4)
        local=local_records([0,top,w,end],records)
        if not all(_configuration_matches(v,local,title) for v in configs):continue
        evidence=[r for r in local if any(_configuration_matches(v,[r],title) for v in configs)]
        bottom=min(end,max([box[3]]+[r['bounds'][3] for r in evidence])+max(line*4,int(h*.045)))
        rect=[0,top,w,bottom]
        # This independent geometry must locate exactly one physical item
        # checkbox. A store checkbox or an ambiguous pair cannot authorize it.
        candidates.append({**copy.deepcopy(model),'row_bounds':rect,'quantity_bounds':[],
                           'coordinate_space':'pixels','geometry_source':'ocr_anchors'})
    return candidates[0] if len(candidates)==1 and _checkbox(frame,candidates[0]['row_bounds']) is not None else None


def _geometry(model, words, frame, title, allow_other_rows=False, unique_sku=True, partial_details=False):
    """Resolve one scale against independent title and configuration geometry."""
    w,h=frame['width'],frame['height']
    matching=[r for r in valid_records(words) if pages.cart_name_matches(title,r['text'])]
    if not matching: return None, 'title_ocr_missing'
    configs=[str(v['value']) for v in model.get('configuration',[]) if v.get('value')]
    if not configs and not partial_details: return None, 'configuration_missing'
    space=model.get('coordinate_space')
    if space not in {None,'pixels','normalized_1000'}: return None, 'coordinate_space_invalid'
    candidates=[]
    for units in ([space] if space else ['pixels','normalized_1000']):
        candidate=copy.deepcopy(model)
        for key in ('row_bounds','checkbox_bounds','quantity_bounds'):
            box=candidate.get(key)
            if not isinstance(box,list) or len(box)!=4 or not all(type(v) is int for v in box):
                candidate[key]=[]; continue
            if units=='normalized_1000':
                candidate[key]=[round(box[0]*w/1000),round(box[1]*h/1000),round(box[2]*w/1000),round(box[3]*h/1000)]
        rect=candidate.get('row_bounds')
        if not inside(rect,[0,int(h*.08),w,int(h*.87)]) or rect[3]-rect[1]>h*.6: continue
        # Small edge rounding must not cut a title in half. Never reach another row.
        margin=min(int(h*.01),max(r['bounds'][3]-r['bounds'][1] for r in matching)//2)
        expanded=[max(0,rect[0]-margin),max(int(h*.08),rect[1]-margin),min(w,rect[2]+margin),min(int(h*.87),rect[3]+margin)]
        in_row=[r for r in matching if inside(r['bounds'],expanded)]
        if not in_row or (not allow_other_rows and len(in_row)!=len(matching)): continue
        if max(r['bounds'][1] for r in in_row)-min(r['bounds'][1] for r in in_row)>h*.06: continue
        if not partial_details and not all(_configuration_matches(v,local_records(expanded,words),title) for v in configs): continue
        if allow_other_rows and unique_sku:
            other_matches=[]
            for anchor in matching:
                if anchor in in_row:continue
                top=anchor['bounds'][1]
                bottom=min([r['bounds'][1] for r in matching if r['bounds'][1]>top+h*.02]+[int(top+h*.14)])
                if all(_configuration_matches(v,local_records([0,top,w,bottom],words),title) for v in configs):other_matches.append(anchor)
            if other_matches:continue
        # Reconstruct the gutter from pixels; model boxes often omit it or point at a shop.
        candidate.update(row_bounds=[0,expanded[1],w,expanded[3]],coordinate_space=units)
        candidates.append(candidate)
    unique={tuple(c['row_bounds']):c for c in candidates}
    if not unique:
        recovered=_ocr_geometry(model,words,frame,title,allow_other_rows)
        if recovered:return recovered,None
    return (next(iter(unique.values())),None) if len(unique)==1 else (None,'row_geometry_ambiguous' if unique else 'row_geometry_unsupported')


@lru_cache(maxsize=8)
def _gutter_boxes(path, modified, size, width, height):
    """Cache pixel candidates for this immutable image, not across captures."""
    from PIL import Image
    frame={'screenshot_path':path,'width':width,'height':height}
    left,top,right,bottom=0,int(height*.1),int(width*.15),int(height*.87)
    rect=[left,top,right,bottom]
    with Image.open(path) as im:
        if im.size!=(width,height):return ()
        im=im.convert('RGB').crop((left,top,right,bottom))
        pixels=im.load(); kinds={}
        for y in range(im.height):
            for x in range(im.width):
                r,g,b=pixels[x,y]
                if _selected_fill(r,g,b):
                    kinds[(x,y)]='fill'
                elif max(r,g,b)-min(r,g,b)<25 and 70<(r+g+b)/3<230:
                    kinds[(x,y)]='ring'
    # Grow a ring and an orange fill separately: on Taobao's grey 2026-11 cart
    # background the fill touched grey pixels and the gutter became one blob.
    pending=set(kinds)
    candidates=[]
    while pending:
        seed=pending.pop(); stack=[seed]; component=[seed]
        while stack:
            x,y=stack.pop()
            for p in ((x-1,y),(x+1,y),(x,y-1),(x,y+1)):
                if p in pending and kinds[p]==kinds[seed]: pending.remove(p); stack.append(p); component.append(p)
        xs,ys=zip(*component)
        box=[min(xs)-2,top+min(ys)-2,max(xs)+3,top+max(ys)+3]
        if inside(box,rect) and checkbox_state(frame,box) is not None: candidates.append(box)
    # The tick's grey anti-aliasing inside an orange fill is part of that checkbox.
    candidates=[c for c in candidates if not any(o!=c and inside(c,o) for o in candidates)]
    return tuple((tuple(box),checkbox_state(frame,box)) for box in candidates)


def _checkbox(frame, rect):
    """Find a checkbox in the control column, excluding logos in product art.

    Repeated empty rings independently locate the page's checkbox column. A
    coloured patch outside that column is not a selected checkbox merely because
    its colour resembles one. Ambiguous row candidates remain unresolved.
    """
    path=Path(frame['screenshot_path']);stat=path.stat()
    candidates=_gutter_boxes(str(path),stat.st_mtime_ns,stat.st_size,frame['width'],frame['height'])
    rings=[box for box,selected in candidates if selected is False]
    columns={}
    for anchor in rings:
        center=(anchor[0]+anchor[2])/2
        aligned=[box for box in rings if abs((box[0]+box[2])/2-center)<=min(box[2]-box[0],anchor[2]-anchor[0])*.35]
        if len(aligned)>=2:columns[tuple(sorted(aligned))]=aligned
    support=max((len(group) for group in columns.values()),default=0)
    strongest=[group for group in columns.values() if len(group)==support]
    # Repeated decoration can form another equally plausible column. Neither
    # column may authorize a solid fill unless its support is uniquely highest.
    column=strongest[0] if len(strongest)==1 else None
    if column:
        center=sum((box[0]+box[2])/2 for box in column)/len(column)
        radius=min(box[2]-box[0] for box in column)*.4
        candidates=[(box,selected) for box,selected in candidates
                    if selected is False or abs((box[0]+box[2])/2-center)<=radius]
    else:
        # With no unique column (including a fully selected page), require the
        # white two-stroke check mark, not colour alone.
        from PIL import Image
        with Image.open(path) as picture:
            def tick(box):
                icon=picture.convert('RGB').crop(box).resize((32,32))
                white={(x,y) for x in range(5,27) for y in range(5,27)
                       if (x-15.5)**2+(y-15.5)**2<=11.5**2 and min(icon.getpixel((x,y)))>225}
                if len(white)<12:return False
                xs,ys=zip(*white);left,right,top,bottom=min(xs),max(xs),min(ys),max(ys)
                if right-left<6 or bottom-top<4:return False
                bend=(left+(right-left)*.35,bottom)
                segments=[((left,top+(bottom-top)*.45),bend),(bend,(right,top))]
                strokes=[(round(a[0]+(b[0]-a[0])*i/10),round(a[1]+(b[1]-a[1])*i/10))
                         for a,b in segments for i in range(11)]
                return sum(any((x+dx,y+dy) in white for dx in range(-1,2) for dy in range(-1,2))
                           for x,y in strokes)>=len(strokes)*.8
            candidates=[(box,selected) for box,selected in candidates if selected is False or tick(box)]
    boxes=[list(box) for box,_ in candidates if inside(list(box),rect)]
    return boxes[0] if len(boxes)==1 else None


def _stepper_quantities(records, frame, rect):
    """Accept bare digits only between a visible minus and plus in this row."""
    from PIL import Image
    w=frame['width']
    candidates=[]
    for row in valid_records(records):
        if not inside(row['bounds'],rect) or row['bounds'][0]<w*.65 or row.get('source_frame_ref',frame['observation_id'])!=frame['observation_id']:
            continue
        match=re.fullmatch(r'([1-9]\d{0,2})(\s*\+)?',row['text'].strip())
        if not match:continue
        bounds=list(row['bounds'])
        if match[2]:
            # OCR sometimes joins the count and the plus. Narrow the candidate
            # to the leading digit; both stepper bars still need pixel proof.
            bounds[2]=min(bounds[2],bounds[0]+round((bounds[3]-bounds[1])*.8*len(match[1])))
        candidates.append({**row,'text':match[1],'bounds':bounds})
    found=[]
    with Image.open(frame['screenshot_path']) as source:
        if source.size!=(frame['width'],frame['height']):return []
        source=source.convert('RGB')
        for row in candidates:
            l,t,r,b=row['bounds']; line=b-t; center=(t+b)/2
            area=[max(int(w*.6),l-int(w*.12)),max(rect[1],t-line),min(w,r+int(w*.12)),min(rect[3],b+line)]
            im=source.crop(area);pending=set()
            for y in range(im.height):
                for x in range(im.width):
                    pixel=im.getpixel((x,y))
                    if max(pixel)-min(pixel)<25 and 60<sum(pixel)/3<230:
                        pending.add((x,y))
            minus=[];plus=[]
            while pending:
                seed=pending.pop();stack=[seed];component={seed}
                while stack:
                    x,y=stack.pop()
                    for p in ((x-1,y),(x+1,y),(x,y-1),(x,y+1)):
                        if p in pending:pending.remove(p);stack.append(p);component.add(p)
                xs,ys=zip(*component);left,top,right,bottom=min(xs),min(ys),max(xs)+1,max(ys)+1
                width,height=right-left,bottom-top
                cx=area[0]+(left+right)/2;cy=area[1]+(top+bottom)/2
                if not (.45*line<=width<=2*line and abs(cy-center)<=line*.6):continue
                if cx<l and width/max(height,1)>=2.5 and height<=line*.5:
                    minus.append(cx)
                elif cx>r and .7<=width/max(height,1)<=1.4 and height>=line*.6:
                    # A plus must contain crossing bars, not a round badge/digit.
                    mx,my=(left+right-1)//2,(top+bottom-1)//2
                    horizontal=sum((x,my) in component for x in range(left,right))/width
                    vertical=sum((mx,y) in component for y in range(top,bottom))/height
                    if horizontal>.75 and vertical>.75 and len(component)<width*height*.7:
                        plus.append(cx)
            midpoint=(l+r)/2
            if len(minus)==len(plus)==1 and .5<(midpoint-minus[0])/(plus[0]-midpoint)<2:
                found.append((int(row['text'].strip()),row['bounds']))
    return found


def visible_partial_row(model, words, frame, read_crop=None, allow_unknown=False):
    """Keep independently proved visible fields without granting selection rights.

    A bad colour OCR must not discard a proved title and checkbox. Missing
    configurations or quantities stay missing and cannot make detail complete.
    """
    title=model.get('product_title')
    candidate,reason=_geometry(model,words,frame,title,True,False,partial_details=True)
    if reason:return None
    rect=candidate['row_bounds'];local=local_records(rect,words);w,h=frame['width'],frame['height']
    anchors=sorted([r for r in local if r['bounds'][0]>=w*.2 and pages.cart_name_matches(title,r['text'])],
                   key=lambda r:r['bounds'][1])
    # A model title can span the title line and the SKU line below it (JD
    # 0.6.0: "小佩…MAX2 锂电款" + "【可沸水清洁】无线饮水..."). Only different
    # lines stacked directly under each other, left-aligned, are one heading;
    # a repeated title line is still ambiguous.
    keys=[re.sub(r'[\W_]+','',a['text']) for a in anchors]
    if len(anchors)>1 and not any(x in y for i,x in enumerate(keys) for j,y in enumerate(keys) if i!=j) \
            and all(b['bounds'][1]-a['bounds'][3]<=(a['bounds'][3]-a['bounds'][1])*1.6
                              and abs(b['bounds'][0]-a['bounds'][0])<=w*.05
                              for a,b in zip(anchors,anchors[1:])):
        anchors=anchors[:1]
    if len(anchors)!=1:return None
    # A model rectangle can straddle the preceding item's controls and this
    # item's title. Re-anchor the read-only window to the observed title before
    # looking for a checkbox, configuration, or quantity; never borrow upwards.
    heading=anchors[0]['bounds'];line=heading[3]-heading[1]
    rect=[rect[0],max(rect[1],heading[1]-line//2),rect[2],min(rect[3],heading[3]+int(h*.18))]
    local=local_records(rect,words)
    box=_checkbox(frame,rect);selected=checkbox_state(frame,box) if box else None
    if box and (box[1]+box[3])/2<heading[1]-line*.5:return None
    if selected is None:
        # The tick state is unproved; a caller may still bind it from the
        # footer total (see guided_user_cart.footer_price_selection).
        if not allow_unknown:return None
        box=None
    configs=[str(v['value']) for v in model.get('configuration',[]) if v.get('value')]
    spec='、'.join(configs) if configs and all(_configuration_matches(v,local,title) for v in configs) else None
    qty=model.get('quantity');found=_stepper_quantities(local,frame,rect);crop_used=False
    if not found and read_crop:
        crop=[int(w*.65),rect[1],w,rect[3]]
        proof=[r for r in local_records(crop,read_crop(frame,crop)) if r.get('source_frame_ref')==frame['observation_id']]
        found=_stepper_quantities(proof,frame,rect);crop_used=True
    quantity=qty if type(qty) is int and len(found)==1 and found[0][0]==qty else None
    missing=(['规格原文'] if not spec else [])+(['商品数量'] if quantity is None else [])
    return {'title':anchors[0]['text'],'shop':None,'spec':spec,'quantity':quantity,'row_bounds':rect,
        'selected':selected,'image_row_ref':frame['observation_id'],'details_missing':missing,
        'row_evidence':{'source':'image_and_ocr','ref':frame['observation_id'],'checkbox_bounds':box,
            'title_bounds':anchors[0]['bounds'],'quantity_bounds':found[0][1] if quantity is not None else [],
            'quantity_crop_used':crop_used},
        'image_diagnostic':{'frame_ref':frame['observation_id'],'reason':'partial_details' if missing else 'supported'}}


def supplement(facts, model, words, frame, title, quantity, read_crop=None, allow_other_rows=False, unique_sku=True):
    # A visible but unresolved candidate calls for local repair, not scrolling.
    # This flag grants no permission to click or publish a quote.
    facts['cart_target_presence']=('visible_candidate' if model.get('target_found') is True
        or any(pages.cart_name_matches(title,r['text']) for r in valid_records(words)) else 'not_visible')
    def result(reason, **detail):
        evidence={'frame_ref':frame['observation_id'],'reason':reason,**detail}
        facts['image_diagnostic']=evidence
        return evidence
    if facts.get('title') or not model.get('target_found') or not pages.cart_name_matches(title,model.get('product_title')):
        return result('native_row_present' if facts.get('title') else 'target_identity_missing')
    original=model
    model,reason=_geometry(model,words,frame,title,allow_other_rows,unique_sku)
    if reason: return result(reason)
    if _checkbox(frame,model['row_bounds']) is None:
        recovered=_ocr_geometry(original,words,frame,title,allow_other_rows)
        if recovered:model=recovered
    rect=model['row_bounds']
    w,h=frame['width'],frame['height']
    local=local_records(rect,words)
    configs=[str(v['value']) for v in model.get('configuration',[]) if v.get('value')]
    qty=model.get('quantity')
    qty_box=model.get('quantity_bounds')
    if type(qty) is not int or qty<1: return result('quantity_missing')
    def quantities(records, bare=False):
        pattern=r'(?:数量[:： ]*|[×xX]\s*)'+('?' if bare else '')+r'(\d+)(?:件)?'
        found=[]
        for row in records:
            text=row['text'].strip()
            match=re.fullmatch(pattern,text)
            # ML Kit can merge the trailing quantity into the title. Require
            # an explicit quantity suffix; never extract a model number/capacity.
            if not match:
                match=re.search(r'(?:\s+[xX]\s*|×\s*|数量[:： ]*)(\d+)(?:件)?$',text)
            if match: found.append((int(match[1]),row['bounds']))
        return found
    found=quantities(local_records(qty_box,local),True) if inside(qty_box,rect) else []
    if not found: found=quantities(local)
    if not found: found=_stepper_quantities(local,frame,rect)
    crop_used=False
    if not found and read_crop:
        # Read only this row, not quantities in siblings; returned boxes are mapped to original pixels.
        crop=[int(w*.65),rect[1],w,rect[3]]
        cropped=local_records(crop,read_crop(frame,crop))
        found=quantities(cropped) or _stepper_quantities(cropped,frame,rect)
        crop_used=True
    if len(found)!=1 or found[0][0]!=qty: return result('quantity_ocr_unsupported',crop_used=crop_used)
    qty_box=found[0][1]
    box=_checkbox(frame,rect)
    selected=checkbox_state(frame,box) if box else None
    if selected is None: return result('item_checkbox_ambiguous',row_bounds=rect)
    facts.update(title=model['product_title'], shop=model.get('shop'),row_bounds=rect, spec='、'.join(configs),quantity=qty,
        matching_rows=1, selected=selected, image_row_ref=frame['observation_id'], checkbox_bounds=box,
        row_evidence={'source':'image_and_ocr','ref':frame['observation_id'],'coordinate_space':model['coordinate_space'],
                      'geometry_source':model.get('geometry_source','model_box_with_ocr'),
                      'quantity_bounds':qty_box,'quantity_crop_used':crop_used})
    pages.read_cart_total(facts,words,h,quantity)
    pages.bind_selected_price(facts)
    return result('supported',coordinate_space=model['coordinate_space'],quantity_crop_used=crop_used)


def selection_action(facts, frame):
    if (not frame or facts.get('image_row_ref') != frame['observation_id'] or facts.get('selected') is not False
            or not facts.get('selected_sku_in_cart') or facts.get('selected_count') not in {None,0}):
        return None
    box=facts.get('checkbox_bounds')
    if checkbox_state(frame,box) is not False: return None
    l,t,r,b=box
    return {'type':'tap','native_intent':'SELECT_CART_ROW','target_text':'勾选本次所选商品',
        'x':(l+r)//2,'y':(t+b)//2,'visual_cart_ref':frame['observation_id'],
        'cart_row_bounds':facts['row_bounds'],'cart_checkbox_bounds':box}
