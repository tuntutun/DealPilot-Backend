"""Bounded cart-only selection, anchored to the current detail/SKU handoff."""
import copy
import hashlib
import json
from pathlib import Path
import uuid

import guided_pages as pages
import guided_cart_image as image

POLICY=json.loads(Path(__file__).with_name('cart_isolation_policy.json').read_text())


def model_contract(contract):
    from guided_user_cart import POLICY as user_policy
    contract['cart']['user_selection']=copy.deepcopy(user_policy)
    contract['cart']['identity']=copy.deepcopy(pages.CART_IDENTITY)
    contract['selection']['sequence']=copy.deepcopy(user_policy['sequence'])


def image_request(runtime, task_id, guide, frame):
    """Include this handoff's selection, never initial listing attributes."""
    selection=guide.get('add_evidence') or {}
    request={'subtask':'CART_FACTS','platform':guide['platform'],'input_refs':[frame['observation_id']],
        'expected_product':{'product_title':guide.get('title'),'shop':(guide.get('detail_facts') or {}).get('shop')},
        'selected_configuration':selection.get('spec'),'selected_quantity':selection.get('quantity'),
        'image_dimensions':{'width':frame['width'],'height':frame['height']},
        'image_roles':[{'ref':frame['observation_id'],'role':'current_cart','coordinates_apply':True}]}
    images=[frame['screenshot_path']]
    ref=selection.get('selection_frame_ref')
    if ref:
        path=runtime.store.data_dir/'tasks'/task_id/('screen-'+ref+'.png')
        if path.is_file():
            request['input_refs'].append(ref);images.append(str(path))
            request['image_roles'].append({'ref':ref,'role':'current_handoff_selected_sku','coordinates_apply':False})
    return request,images


def visible_image_rows(model, words, frame, read_crop, partial_details=False, allow_unknown=False):
    rows=[]
    for item in model.get('visible_items',[])[:20]:
        candidate={**item,'target_found':True,'coordinate_space':model.get('coordinate_space')}
        facts=pages.cart_facts({'targets':[],'height':frame['height']},item.get('product_title'),item.get('quantity') or 1)
        image.supplement(facts,candidate,words,frame,item.get('product_title'),item.get('quantity') or 1,
            read_crop=read_crop,allow_other_rows=True,unique_sku=False)
        if facts.get('title') and type(facts.get('selected')) is bool:
            rows.append(facts)
        elif partial_details:
            partial=image.visible_partial_row(candidate,words,frame,read_crop,allow_unknown=allow_unknown)
            if partial:rows.append(partial)
    return rows


def viewport(observation, frame):
    nodes=[(pages.label(n),n.get('bounds'),n.get('checked')) for n in observation.get('targets',[])
           if .18*observation['height']<n['bounds'][1]<.85*observation['height']]
    if nodes:return hashlib.sha256(repr(nodes).encode()).hexdigest()
    if frame:
        from PIL import Image
        with Image.open(frame['screenshot_path']) as im:
            pixels=bytes(v//24 for v in im.convert('L').crop((0,int(im.height*.2),im.width,int(im.height*.84))).resize((32,48)).getdata())
        return hashlib.sha256(pixels).hexdigest()
    return None


def row_action(row, observation, frame, checked):
    intent='DESELECT_CART_ROW' if checked else 'SELECT_CART_ROW'
    text='取消其他商品勾选' if checked else '勾选本轮商品'
    control=row.get('checkbox_target')
    if control and control.get('checked') is checked:
        return {**pages.tap(control,intent,text),'cart_expected_checked':checked}
    box=row.get('checkbox_bounds')
    if frame and row.get('image_row_ref')==frame['observation_id'] and image.checkbox_state(frame,box) is checked:
        l,t,r,b=box
        return {'type':'tap','native_intent':intent,'target_text':text,'x':(l+r)//2,'y':(t+b)//2,
            'visual_cart_ref':frame['observation_id'],'cart_row_bounds':row['row_bounds'],
            'cart_checkbox_bounds':box,'cart_expected_checked':checked}
    return None


def next_action(guide, facts, rows, observation, frame):
    """Never derive an exclusive selection from a successful tap or from a price."""
    if not guide.get('selected_add_handoff'):return None
    facts['isolation_required']=True
    state=guide.setdefault('cart_isolation',{'handoff':guide['selected_add_handoff'],'run':uuid.uuid4().hex,
        'actions':0,'scrolls':0,'direction':'down','direction_changes':0,'unchanged':0,'control_attempts':{}})
    if state['handoff']!=guide['selected_add_handoff']:
        raise RuntimeError('购物车选择证据与本轮交接不一致，未操作商品。')
    view=viewport(observation,frame)
    if state.pop('await_scroll',False):
        state['unchanged']=state['unchanged']+1 if view and view==state.get('scroll_view') else 0
    supported=bool(facts.get('selected_sku_in_cart') and facts.get('title') and facts.get('matching_rows')==1)
    def current_target(row):
        if not supported or not facts.get('row_bounds'):return False
        box=row.get('checkbox_bounds')
        point=(row.get('checkbox_target') or {}).get('center') or ([(box[0]+box[2])//2,(box[1]+box[3])//2] if box else None)
        a=facts['row_bounds']
        return bool(point and a[0]<=point[0]<=a[2] and a[1]<=point[1]<=a[3])
    if supported:
        state['target']={k:facts.get(k) for k in ('title','spec','quantity','shop')}
        if facts.get('selected') is True and facts.get('selected_count')==1 and not any(
                r.get('selected') is True and not current_target(r) for r in rows):
            facts['isolation_evidence']={'handoff':state['handoff'],'frame_ref':(frame or observation)['observation_id'],
                'selected_count':1,'target_checked':True,'actions':state['actions']}
            state['status']='verified'
            return None
    # No changes to existing selections before the current handoff item is identified.
    if not state.get('target') and not facts.get('title') and view not in state.setdefault('reread_views',[]):
        state['reread_views'].append(view)
        return None
    if state.get('target'):
        for row in rows:
            if row.get('selected') is not True:continue
            if current_target(row):continue
            target=state['target']
            if (not supported and pages.cart_name_matches(target['title'],row.get('title'))
                    and pages.same_spec(row.get('spec'),target.get('spec'))):continue
            action=row_action(row,observation,frame,True)
            if action:return _reserve(state,action,view)
    if supported and facts.get('selected') is False and facts.get('selected_count') in {None,0}:
        action=pages.cart_selection_action(observation,facts) or row_action(facts,observation,frame,False)
        if action:return _reserve(state,{**action,'cart_expected_checked':False},view)
    # Evidence gaps on an otherwise visible target need a reread, not a blind scroll.
    if not supported and facts.get('cart_target_presence') == 'visible_candidate':return None
    if facts.get('spec_conflict') or facts.get('matching_rows',0)>1:return None
    if facts.get('title') and not supported:return None
    if facts.get('selected_count') is None and facts.get('selected') is True:return None
    if not frame:return None
    if state['unchanged']>=POLICY['max_unchanged_scrolls']:
        if state['direction_changes']>=POLICY['max_direction_changes']:
            raise RuntimeError('已完成购物车范围内查找，仍未确认仅勾选本轮商品；未输出报价。')
        state['direction']='up' if state['direction']=='down' else 'down'
        state['direction_changes']+=1;state['unchanged']=0
    if state['scrolls']>=POLICY['max_scrolls']:
        raise RuntimeError('购物车自动查找达到本轮上限，已保留证据；未输出未核实报价。')
    w,h=frame['width'],frame['height'];l,t,r,b=POLICY['scroll_region']
    x=int(w*(l+r)/2);top,bottom=int(h*t),int(h*b)
    y1,y2=(bottom,top) if state['direction']=='down' else (top,bottom)
    state.update(scrolls=state['scrolls']+1,scroll_view=view,await_scroll=True,status='finding_target' if not state.get('target') else 'isolating')
    return _reserve(state,{'type':'swipe','native_intent':'SCROLL_CART_CONTENT','target_text':'在购物车查找本轮商品及其他勾选',
        'x1':x,'x2':x,'y1':y1,'y2':y2,'duration_ms':450,'visual_cart_ref':frame['observation_id'],
        'cart_content_bounds':[0,int(h*.18),w,int(h*.85)]},view)


def _reserve(state,action,view):
    if state['actions']>=POLICY['max_actions']:raise RuntimeError('购物车选择未完成，已停止本轮重复操作并保留证据。')
    if action['type']=='tap':
        key=repr((view,action['native_intent'],action.get('target_id'),action.get('cart_checkbox_bounds')))
        counts=state['control_attempts'];counts[key]=counts.get(key,0)+1
        if counts[key]>POLICY['max_same_control_attempts']:
            raise RuntimeError('购物车勾选状态未按预期改变，已保留证据；未输出报价。')
    state['actions']+=1
    return action
