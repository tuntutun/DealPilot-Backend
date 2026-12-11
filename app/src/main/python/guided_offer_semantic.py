"""Bounded image interpretation for unfamiliar read-only offer controls.

This module proposes navigation only. Money and reward facts remain the job of
the independent saved-image readers. Native repeats the local and live guards.
"""
import copy
import hashlib
import math
import re

import guided_pages as pages

PURPOSES = {'OPEN_OFFERS':'OFFER_VIEW_VISIBLE', 'EXPAND_DETAILS':'MORE_OFFER_DETAILS_VISIBLE',
            'SWITCH_SECTION':'REQUESTED_SECTION_SELECTED', 'CLOSE_VIEW':'OFFER_VIEW_CLOSED'}
PAGE_PURPOSES = {'PRODUCT_DETAIL':('OPEN_OFFERS',), 'CART':('OPEN_OFFERS',),
                 'OFFER_PANEL':('EXPAND_DETAILS','SWITCH_SECTION','CLOSE_VIEW')}
UNSAFE = re.compile(r'支付|付款|结算|下单|购买|加购|加入购物|放入购物|领取|领券|兑换|认证|登录|注册|开通|订阅|勾选|全选|删除|移除|取消|换购|checkout|payment|buy\s*now|claim|subscribe', re.I)
OFFER = re.compile(r'优惠|立减|满\s*\d|折扣|返.{0,12}(?:京豆|积分)|补贴|红包|券|折|权益|discount|offer', re.I)
ARROW = re.compile(r'^[>〉》＞›»→∨﹀⌄vVへ^⌃∧↓]$')


def inside(box, area):
    return (isinstance(box,list) and len(box)==4 and all(type(v) is int for v in box)
            and area[0]<=box[0]<box[2]<=area[2] and area[1]<=box[1]<box[3]<=area[3])


def overlap(a,b):
    return max(a[0],b[0])<min(a[2],b[2]) and max(a[1],b[1])<min(a[3],b[3])


def binds(proposal,actual,w,h):
    """Quantized model boxes may bind one enclosing small control, never nearest."""
    if not inside(actual,[0,0,w,h]):return False
    x,y=(proposal[0]+proposal[2])/2,(proposal[1]+proposal[3])/2
    if not (actual[0]<=x<=actual[2] and actual[1]<=y<=actual[3]):return False
    intersection=max(0,min(proposal[2],actual[2])-max(proposal[0],actual[0]))*max(0,min(proposal[3],actual[3])-max(proposal[1],actual[1]))
    union=(proposal[2]-proposal[0])*(proposal[3]-proposal[1])+(actual[2]-actual[0])*(actual[3]-actual[1])-intersection
    return (union>0 and intersection/union>=.5 and all(abs(a-b)<=max(3,dimension*.004)
            for a,b,dimension in zip(proposal,actual,(w,h,w,h))))


def anchored(proposal,actual,w,h,records=()):
    """A model box around the ONE exact OCR label it names binds to that label.

    0.6.0 JD: "全部优惠(2)" was OCR [434,1215,648,1248] and the model box
    [421,1198,672,1264]; the edge slack in binds() rejected a correct tap.
    The tap goes to the OCR box, so the model box only has to enclose the
    whole label, stay small (at most 4x its area) and hold no other OCR text.
    A box shifted sideways onto the label still fails; unlabelled glyphs keep
    the strict edge rule in binds().
    """
    if not inside(actual,[0,0,w,h]):return False
    if not (proposal[0]<=actual[0]+3 and proposal[1]<=actual[1]+3
            and proposal[2]>=actual[2]-3 and proposal[3]>=actual[3]-3):return False
    area=lambda b:max(0,b[2]-b[0])*max(0,b[3]-b[1])
    if not area(actual) or area(proposal)>area(actual)*4:return False
    for record in records or ():
        b=record.get('bounds')
        if not b or list(b)==list(actual):continue
        x,y=(b[0]+b[2])/2,(b[1]+b[3])/2
        if proposal[0]<=x<=proposal[2] and proposal[1]<=y<=proposal[3]:return False
    return True


def context_records(context,local):
    """OCR lines inside the context area that together spell the model's context.

    The model often quotes a multi-line card ("¥417.1到手价 购买立减¥71.9 =
    ¥489 - 优惠券¥48.9 ...") where no single OCR record matches. Accept it
    only when local lines found verbatim in that quote cover most of it.
    """
    import unicodedata
    def norm(value):
        return canonical(unicodedata.normalize('NFKC',str(value or '')).replace('￥','¥'))
    key=norm(context)
    if not key:return []
    found=[r for r in local if len(norm(r['text']))>=2 and norm(r['text']) in key]
    covered=sum(len(norm(r['text'])) for r in {tuple(r['bounds']):r for r in found}.values())
    return found if covered>=len(key)*.7 else []


def canonical(value):
    return re.sub(r'\s+','',str(value or ''))


def page_kind(observation):
    data=observation.get('semantic_offer') or {}
    if data.get('frame_ref')==observation.get('observation_id') and data.get('valid') is True:
        return data.get('page_kind','UNKNOWN')
    return pages.page(observation)


def image_signature(frame):
    """Exact saved bytes; unchanged pixels cannot prove an expanded control."""
    try:
        from PIL import Image
        with Image.open(frame['screenshot_path']) as picture:
            if picture.size!=(frame['width'],frame['height']):return None
            return hashlib.sha256(picture.convert('RGB').tobytes()).hexdigest()
    except (OSError,ValueError,KeyError):return None


def pixels(box, frame):
    if not inside(box,[0,0,1000,1000]):return None
    w,h=frame['width'],frame['height']
    return [math.floor(box[0]*w/1000),math.floor(box[1]*h/1000),
            math.ceil(box[2]*w/1000),math.ceil(box[3]*h/1000)]


def normalize(answer, frame):
    data=answer.get('data') or {}
    if (answer.get('status') not in {'SUCCESS','PARTIAL'} or answer.get('conflicts')
            or data.get('frame_ref')!=frame.get('observation_id')
            or data.get('coordinate_space')!='normalized_1000'
            or data.get('page_loaded') is not True or data.get('obstructed') is not False
            or data.get('page_kind') not in {'PRODUCT_DETAIL','OFFER_PANEL','CART'}):return None
    result=copy.deepcopy(data)
    for key in ('offer_regions','controls','sections'):
        if not isinstance(result.get(key),list) or len(result[key])>40:return None
        for row in result[key]:
            if not isinstance(row,dict):return None
            row['bounds']=pixels(row.get('bounds'),frame)
            if not row['bounds']:return None
            if key=='controls':
                row['context_bounds']=pixels(row.get('context_bounds'),frame)
                if not row['context_bounds']:return None
    proposal=result.get('proposal')
    if proposal:
        proposal['bounds']=pixels(proposal.get('bounds'),frame)
        proposal['context_bounds']=pixels(proposal.get('context_bounds'),frame)
        if not proposal['bounds'] or not proposal['context_bounds']:return None
        # The proposed target must be one of this same frame's observed controls.
        if proposal not in result['controls']:return None
    result.update(valid=True,coordinate_space='native_pixels')
    return result


def local_action(data, observation, frame, records, handoff):
    """Image interpretation cannot relabel a nearby unsafe native control."""
    proposed=data.get('proposal') or {}
    purpose=proposed.get('purpose');box=proposed.get('bounds');area=proposed.get('context_bounds')
    w,h=frame['width'],frame['height'];label=str(proposed.get('label') or '').strip()
    context=str(proposed.get('context_text') or '').strip()
    if (not re.fullmatch(r'[a-f0-9]{32}',str(handoff or '')) or purpose not in PURPOSES
            or proposed.get('expected_change')!=PURPOSES[purpose] or proposed.get('safe') is not True
            or data.get('frame_ref')!=frame.get('observation_id')
            or frame.get('observation_id')!=observation.get('observation_id')
            or not inside(area,[0,0,w,h]) or not inside(box,area)
            or (box[2]-box[0])*(box[3]-box[1])>w*h*.04
            or box[2]-box[0]>w*.65 or box[3]-box[1]>h*.12
            or (area[2]-area[0])*(area[3]-area[1])>w*h*.25
            or area[3]-area[1]>h*.22 or len(label)>80 or len(context)>240 or UNSAFE.search(label)
            or not context or purpose!='CLOSE_VIEW' and not OFFER.search(context)):
        return None
    if purpose=='OPEN_OFFERS' and data.get('page_kind') not in {'PRODUCT_DETAIL','CART'}:return None
    if purpose!='OPEN_OFFERS' and data.get('page_kind')!='OFFER_PANEL':return None
    if purpose=='EXPAND_DETAILS' and proposed.get('state')!='COLLAPSED':return None
    if purpose=='SWITCH_SECTION' and proposed.get('state')!='UNSELECTED':return None
    nodes=observation.get('targets') or []
    for node in nodes:
        bound=node.get('bounds')
        if not inside(bound,[0,0,w,h]) or not overlap(bound,box):continue
        # Unsafe descendants and clickable mixed parents both veto the target.
        if UNSAFE.search(pages.label(node)) and (node.get('clickable') or inside(bound,area)):
            return None
        if node.get('clickable'):
            descendants=[n for n in nodes if inside(n.get('bounds'),bound)]
            if any(UNSAFE.search(pages.label(n)) for n in descendants):return None
    words=[r for r in records if isinstance(r,dict) and inside(r.get('bounds'),[0,0,w,h])]
    local=[r for r in words if inside(r['bounds'],area)]
    local += [{'text':pages.label(n),'bounds':n['bounds']} for n in nodes
              if pages.label(n) and inside(n.get('bounds'),area)]
    # Context must be an exact local phrase, not text borrowed from another card.
    supported=[r for r in words if inside(r['bounds'],area) and canonical(context)==canonical(r['text'])]
    if len({tuple(r['bounds']) for r in supported})!=1:
        supported=context_records(context,[r for r in words if inside(r['bounds'],area)])
        if not supported:return None
    if not any(max(0,box[0]-r['bounds'][2],r['bounds'][0]-box[2])<=w*.3
               and max(0,box[1]-r['bounds'][3],r['bounds'][1]-box[3])<=h*.07 for r in supported):return None
    if any(UNSAFE.search(r['text']) and overlap(r['bounds'],box) for r in words):return None
    if label:
        matches={tuple(r['bounds']) for r in words if inside(r['bounds'],area)
                 and canonical(r['text'])==canonical(label)}
        if len(matches)!=1:return None
        actual=list(next(iter(matches)))
        if not (binds(box,actual,w,h) or anchored(box,actual,w,h,words)):return None
        box=actual
    else:
        arrows=[n for n in nodes if binds(box,n.get('bounds'),w,h) and not pages.label(n)
                and n.get('class','').endswith('ImageView') and (n.get('clickable') or
                    sum(bool(p.get('clickable') and inside(p['bounds'],area)
                        and (p['bounds'][2]-p['bounds'][0])*(p['bounds'][3]-p['bounds'][1])<=w*h*.08
                        and inside(n['bounds'],p['bounds'])) for p in nodes
                        if inside(p.get('bounds'),[0,0,w,h]))==1)]
        visual=[r for r in local if ARROW.fullmatch(r['text'].strip()) and binds(box,r['bounds'],w,h)]
        # Duplicate native candidates remain ambiguous, even at equal bounds.
        if len(arrows)>1 or len(visual)>1:return None
        candidates={tuple(n['bounds']) for n in arrows+visual}
        if len(candidates)!=1:return None
        box=list(next(iter(candidates)))
        if not inside(box,area):return None
        if not arrows:
            # A visual glyph has an observed label; native repeats that exact
            # OCR proof. Empty labels are reserved for actual native ImageViews.
            label=visual[0]['text'].strip()
            if len({tuple(r['bounds']) for r in words if inside(r['bounds'],area)
                    and canonical(r['text'])==canonical(label)})!=1:return None
    if (not inside(box,area) or (box[2]-box[0])*(box[3]-box[1])>w*h*.04
            or box[2]-box[0]>w*.65 or box[3]-box[1]>h*.12
            or any(UNSAFE.search(r['text']) and overlap(r['bounds'],box) for r in words)):return None
    proof={key:proposed[key] for key in ('purpose','bounds','context_bounds','label','context_text','expected_change')}
    proof.update(bounds=box,label=label,frame_ref=frame['observation_id'],handoff_id=handoff)
    return {'type':'tap','native_intent':'BROWSE_OFFER_READONLY','target_text':label or '查看优惠内容',
            'x':(box[0]+box[2])//2,'y':(box[1]+box[3])//2,'readonly_offer':proof}


def complete(data):
    """A still screenshot, exhausted budget or successful tap is not an end marker."""
    return bool(data.get('valid') and data.get('page_kind')=='OFFER_PANEL'
        and data.get('boundary')=='END' and data.get('offer_regions') and not data.get('unknowns')
        and all(r.get('expanded') is True and r.get('cutoff') is False for r in data['offer_regions'])
        and all(s.get('complete') is True or s.get('label') in data.get('completed_sections',[]) for s in data.get('sections',[]))
        and not any(c.get('purpose')!='CLOSE_VIEW' and (c.get('state') in {'COLLAPSED','UNKNOWN'}
                    or c.get('state')=='UNSELECTED' and c.get('label') not in data.get('completed_sections',[]))
                    for c in data.get('controls',[])))


class SemanticOfferBrowse:
    def __init__(self,runtime,task_id,context,generation):
        self.runtime,self.args=runtime,(task_id,context,generation)
        self.guide=context['guided'];self.command=str(self.guide.get('command_id') or '')
        self.state=self.guide.setdefault('semantic_offer_browse',{}).setdefault(self.command,
            {'attempts':[],'inspections':{},'stopped':False})

    def event(self,reason,frame=None,**extra):
        self.runtime.store.event(self.args[0],'GUIDED_OFFER_SEMANTIC',message='已核对当前优惠页面的只读操作',
            data={'reason':reason,'frame_ref':(frame or {}).get('observation_id'),
                  'command_id':self.command,'attempts':len(self.state['attempts']),**extra})

    def persist(self):
        self.runtime._save(*self.args)

    def limit_inspections(self,limit):
        # The limit belongs to the user handoff, not this transient scan object.
        self.state['inspection_limit']=min(self.state.get('inspection_limit',6),limit)
        self.persist()

    def can_inspect(self):
        return len(self.state['inspections']) < self.state.get('inspection_limit',6)

    def allowed_purposes(self,observation,purposes,previous):
        requested=list(PURPOSES if purposes is None else purposes)
        # A dispatched transition may leave the background native tree visible.
        # Explicit close also inspects an opaque viewer over that background.
        # In both cases the returned current image must establish the page kind.
        if previous or requested==['CLOSE_VIEW']:
            return requested
        permitted=PAGE_PURPOSES.get(page_kind(observation),PURPOSES)
        return [purpose for purpose in requested if purpose in permitted]

    def filter_proposal(self,data,frame,allowed,observed_page):
        proposal=data.get('proposal') or {}
        purpose=proposal.get('purpose')
        permitted=[item for item in allowed if item in PAGE_PURPOSES.get(data.get('page_kind'),())]
        if proposal and purpose not in permitted:
            rejection={'reason':'purpose_not_allowed_on_page','purpose':purpose,
                       'page_kind':data.get('page_kind'),'observed_page_kind':observed_page,
                       'allowed_purposes':permitted}
            data['proposal']=None
            data['proposal_rejection']=rejection
            self.event('proposal_rejected',frame,**{k:v for k,v in rejection.items() if k!='reason'},
                       rejection_reason=rejection['reason'])
        return data

    def inspect(self,observation,frame,previous=None,coverage=None,purposes=None):
        invalid={'valid':False,'frame_ref':(frame or {}).get('observation_id'),'reason':'frame_unbound'}
        if (not re.fullmatch(r'[a-f0-9]{32}',self.command) or not frame or frame.get('observation_id')!=observation.get('observation_id')
                or frame.get('package')!=observation.get('package')
                or frame.get('surface')!='offer_readonly' or frame.get('readonly_offer_handoff')!=self.command
                or pages.page(observation)=='PROTECTED'):
            return {**observation,'semantic_offer':invalid}
        digest=image_signature(frame)
        if not digest:return {**observation,'semantic_offer':{**invalid,'reason':'image_unavailable'}}
        ref=frame['observation_id'];cache=self.state['inspections']
        observed_page=page_kind(observation)
        allowed=self.allowed_purposes(observation,purposes,previous)
        if ref in cache:
            data=self.filter_proposal(copy.deepcopy(cache[ref]),frame,allowed,observed_page)
            return {**observation,'semantic_offer':data}
        if previous and digest==previous.get('digest'):
            self.state['stopped']=True;self.persist();self.event('unchanged_image',frame)
            return {**observation,'semantic_offer':{**invalid,'reason':'unchanged_image'}}
        if not self.can_inspect():
            self.event('inspection_limit',frame)
            return {**observation,'semantic_offer':{**invalid,'reason':'inspection_limit'}}
        records=self.runtime._frame_words(frame)
        request={'subtask':'READONLY_OFFER_BROWSE','platform':self.guide['platform'],
            'mode':'VERIFY_TRANSITION' if previous else 'INSPECT','frame_ref':ref,'input_refs':[ref],
            'image_dimensions':{'width':frame['width'],'height':frame['height']},
            'image_roles':[{'ref':ref,'role':'current_offer_page','coordinates_apply':True}],
            'ocr_records':records,'native_controls':[{'text':pages.label(n),'bounds':n.get('bounds'),
                'clickable':bool(n.get('clickable')),'class':n.get('class')} for n in observation.get('targets',[])],
            'target_grounding_rules':{
                'bounds_source':'copy_actual_same_frame_ocr_or_native_control_bounds',
                'coordinate_space':'normalized_1000',
                'allow_enlarged_or_guessed_bounds':False,
                'empty_label_allowed_for':'unlabelled_native_ImageView_only',
                'ocr_label':'copy_exact_record_text_including_arrow_glyph',
                'context_text':'copy_exact_local_ocr_record_text'},
            'allowed_purposes':allowed,'remaining_actions':max(0,min(
                2-len(self.state['attempts']),self.state.get('inspection_limit',6)-len(cache)-1))}
        if coverage:
            request['prior_coverage']=copy.deepcopy(coverage)
            request['coverage_rule']='已有截图和栏目浏览记录只用于避免重复切换；当前图发现折叠/裁切/未知仍须保留，不能被旧complete覆盖。'
        images=[frame['screenshot_path']]
        if previous:
            old=previous['frame'];images.append(old['screenshot_path']);request['input_refs'].append(old['observation_id'])
            request['image_roles'].append({'ref':old['observation_id'],'role':'previous_offer_page','coordinates_apply':False})
            request['comparison']={'before_ref':old['observation_id'],'action':previous['action']['readonly_offer']}
        self.runtime._check(self.args[0],self.args[2])
        try:
            answer=self.runtime.engine.call('page_info',self.args[0],request,images=images,
                cancelled=lambda:not self.runtime._guide_current(self.args[0],self.args[2]))
            data=normalize(answer,frame) or {**invalid,'reason':'model_unconfirmed'}
        except Exception as error:
            data={**invalid,'reason':'inspection_failed','detail':str(error)[:160]}
        self.runtime._check(self.args[0],self.args[2])
        completed=[]
        for group in (coverage or {}).get('tabs',{}).values():
            completed.extend(name for name in group.get('completed',[]) if name in group.get('visited',[])
                             and group.get('evidence_refs',{}).get(name))
        data['completed_sections']=sorted(set(completed))
        data=self.filter_proposal(data,frame,allowed,observed_page)
        data.update(image_digest=digest)
        cache[ref]=copy.deepcopy(data);self.persist();self.event('inspected' if data.get('valid') else data['reason'],frame)
        return {**observation,'semantic_offer':data}

    def proposal(self,observation,frame):
        if self.state['stopped'] or len(self.state['attempts'])>=2:return None
        if any(a['state'] in {'pending','sent','unknown'} for a in self.state['attempts']):return None
        data=observation.get('semantic_offer') or {}
        if not data.get('valid'):return None
        if ((data.get('proposal') or {}).get('purpose')=='SWITCH_SECTION'
                and (data['proposal'].get('label') in data.get('completed_sections',[]))):return None
        return local_action(data,observation,frame,self.runtime._frame_words(frame),self.command)

    def reserve(self,observation,frame):
        # Every sent action reserves capacity for its own new-image postcheck,
        # including a final close after a familiar viewer's separate end audit.
        if not self.can_inspect():return None
        action=self.proposal(observation,frame)
        if not action:return None
        key=hashlib.sha256(repr(action['readonly_offer']).encode()).hexdigest()[:20]
        digest=image_signature(frame)
        if any(a.get('digest')==digest for a in self.state['attempts']):return None
        entry={'key':'semantic-offer:'+self.command+':'+key,'state':'pending','digest':digest,
               'action':copy.deepcopy(action),'frame_ref':frame['observation_id']}
        self.state['attempts'].append(entry);self.persist()
        return entry

    def receipt(self,entry,accepted):
        receipt=self.guide.get('last_offer_action') or {}
        if receipt.get('key')!=entry.get('receipt_key',entry['key']):
            entry['state']='unknown'
        elif receipt.get('sent') is False:
            entry['state']='rejected';self.state['stopped']=True
        else:
            entry['state']='sent' if accepted else 'unknown'
        self.persist()
        return entry['state']=='sent'

    def verify(self,entry,before,after,frame):
        data=after.get('semantic_offer') or {};proof=entry['action']['readonly_offer'];v=data.get('verification') or {}
        valid=bool(data.get('valid') and frame and frame.get('observation_id')!=before['observation_id']
            and image_signature(frame)!=entry.get('digest') and v.get('before_ref')==before['observation_id']
            and v.get('purpose')==proof['purpose'] and v.get('result')=='ACHIEVED')
        if proof['purpose']=='CLOSE_VIEW':valid=valid and data.get('page_kind') in {'PRODUCT_DETAIL','CART'}
        else:valid=valid and data.get('page_kind')=='OFFER_PANEL' and bool(data.get('offer_regions'))
        if proof['purpose']=='SWITCH_SECTION':
            valid=valid and any(s.get('selected') and canonical(s.get('label'))==canonical(proof['label'])
                                for s in data.get('sections',[]))
        if proof['purpose']=='EXPAND_DETAILS':
            valid=valid and not any(c.get('state')=='COLLAPSED' and (canonical(c.get('label'))==canonical(proof['label'])
                                   or not c.get('label') and ARROW.fullmatch(proof['label']))
                                   and canonical(c.get('context_text'))==canonical(proof['context_text'])
                                   for c in data.get('controls',[]))
        entry['state']='verified' if valid else 'unconfirmed'
        entry['after_ref']=(frame or {}).get('observation_id')
        if not valid:self.state['stopped']=True
        self.persist();self.event(entry['state'],frame,purpose=proof['purpose'],before_ref=before['observation_id'])
        return bool(valid)
