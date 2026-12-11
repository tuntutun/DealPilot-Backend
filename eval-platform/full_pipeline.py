"""Offline DP screenshot replay with pinned reading rules and explicit stage capture.

The adapter replaces phone transport only. It never imports historical OCR/model
facts or annotations as newly read evidence, and never drives the user's phone.
"""
from __future__ import annotations
import base64,copy,json,sys,tempfile
from pathlib import Path
from types import SimpleNamespace
from PIL import Image
import store as db,ocr_local
from dp_runtime import output,shape

ROOT=db.BASE/'full_runtime'
sys.path.insert(0,str(ROOT))
from dealpilot_algorithm import roles
from dealpilot_algorithm.guided_contract import execution_contract
from dealpilot_algorithm.purchase import purchase_report
import guided_pages as pages
import guided_user_cart as cart_reader
import guided_offer_proof as proof
from guided_offer_regions import regions
from guided_offer_recovery import recover_reward_rows,pending_source_text
from offer_summary import offer_summary

PLATFORMS={'京东':'JD','JD':'JD','淘宝':'TAOBAO_FAMILY','天猫':'TAOBAO_FAMILY','TAOBAO':'TAOBAO_FAMILY','TMALL':'TAOBAO_FAMILY','TAOBAO_FAMILY':'TAOBAO_FAMILY'}

def identity():
 source=json.loads((ROOT/'SOURCE.json').read_text())
 for name,v in source['files'].items():
  if db.sha((ROOT/name).read_bytes())!=v['sha256']:raise ValueError('完整链路组件校验失败：'+name)
 source['adapter_sha256']=db.sha(Path(__file__).read_bytes())
 source['ocr']=ocr_local.identity()
 source['sha256']=db.digest(source)
 return source

def status():
 try:return {'ready':True,'source':identity(),'note':'本地截图回放：PP-OCRv6 tiny + DP 同源读取与业务规则；不操作手机，不回退 ML Kit。'}
 except (OSError,ValueError) as e:return {'ready':False,'note':str(e)}

def image_path(e):
 p=(db.ARCHIVE/e['path']).resolve()
 if not p.is_relative_to(db.ARCHIVE) or not p.is_file():raise ValueError('证据图片缺失或不在资料库内')
 if db.sha(p.read_bytes())!=e['sha256']:raise ValueError('证据图片已变化，请重新保存数据版本')
 return p

def freeze_case(c):
 platform=PLATFORMS.get(str(c['platform']).strip().upper()) or PLATFORMS.get(str(c['platform']).strip())
 if not platform:raise ValueError(c['title']+'：日志缺少明确平台；请按单平台上传任务并填写京东 / 淘宝 / 天猫')
 evidence=copy.deepcopy([e for e in c['evidence'] if e.get('included',True)])
 if not evidence or len(evidence)>40:raise ValueError('每个任务需选择 1～40 张截图')
 if any(e.get('stage') not in ('offer','checkout') for e in evidence):raise ValueError('只支持优惠与核价阶段截图')
 if sum(e['stage']=='checkout' for e in evidence)>1:raise ValueError(c['title']+'：请选择本轮唯一一张最终核价截图，避免混用不同购物车时点')
 # A screenshot-only task can lack a cart image: the quote remains unknown.
 for e in evidence:
  p=image_path(e)
  with Image.open(p) as im:e['width'],e['height']=im.size
  e['ref']=db.digest([c['id'],e['id'],e['sha256']])[:32]
 ctx=copy.deepcopy((c.get('historical') or {}).get('_eval_log_context') or {})
 # User declarations only; historical readouts must not become fresh OCR facts.
 declared=ctx.get('declared_input') or {}
 user_context={'question':c.get('user_request',''),'declared_input':declared,'user_messages':ctx.get('user_messages',[]),
               'context_source':ctx.get('source','uploaded_case'),'missing':ctx.get('missing',[])}
 handoff=False
 checkout=next((e for e in evidence if e['stage']=='checkout'),None)
 if checkout:
  for row in ctx.get('platforms',[]):
   if row.get('platform')==platform and row.get('cart_frame_ref') and checkout.get('original_name')=='screen-'+row['cart_frame_ref']+'.png':
    handoff=(row.get('selection_scope') or {}).get('user_handoff') is True
 return {'user_cart_handoff':handoff,'case_id':c['id'],'title':c['title'],'task_id':c['task_id'],'platform':platform,'evidence':evidence,
         'user_context':user_context,'capture_date':c.get('captured_at') if c.get('date_basis')=='capture_declared' else None,
         'context_sha256':db.digest(user_context)}

def freeze_cases(c):
 """Use original image references to split multi-platform logs, never old facts."""
 history=c.get('historical') or {}
 reports=history.get('platform_reports') or (history.get('result') or {}).get('platform_reports') or {}
 selected=[e for e in c['evidence'] if e.get('included',True)]
 if c['platform'] in PLATFORMS and sum(e['stage']=='checkout' for e in selected)<=1:return [freeze_case(c)]
 groups=[];bound=set()
 for side,report in reports.items():
  if side not in ('source','target') or not isinstance(report,dict):continue
  refs={x.get('ref') for x in report.get('offer_evidence',[]) if isinstance(x,dict)}
  refs.add(report.get('cart_frame_ref'));refs.discard(None)
  images=[e for e in selected if any(e.get('original_name')=='screen-'+ref+'.png' for ref in refs)]
  if not images:continue
  source=freeze_case({**c,'platform':report.get('platform'),'evidence':images,'title':report.get('title') or c['title']})
  source['side']=side;source['binding']='original_report_image_refs_only';source['title']+=' · '+source['platform']
  groups.append(source);bound.update(e['id'] for e in images)
 if not groups:return [freeze_case(c)]
 unbound=[e['id'] for e in selected if e['id'] not in bound]
 # Refuse silently dropping screenshots from a task. Uploaded per-platform
 # packages remain the explicit path when old logs lack reliable associations.
 if unbound:raise ValueError(c['title']+'：日志不能可靠关联全部截图到平台和核价时点，请按单平台上传所需截图')
 return groups


def reading_request(source,e,words):
 ref=e['ref'];dims={'width':e['width'],'height':e['height']}
 if e['stage']=='offer':
  return {'_reading_frame':ref,'subtask':'READ_OFFERS','platform':source['platform'],'input_refs':[ref],
          'product':{'title':source['title']},'image_dimensions':dims,'visible_offer_regions':regions(words),'observed_viewer':None}
 return {'subtask':'CART_FACTS','platform':source['platform'],'input_refs':[ref],'cart_selection':cart_reader.POLICY,
         'expected_product':{},'selected_configuration':None,'selected_quantity':None,'image_dimensions':dims,
         'image_roles':[{'ref':ref,'role':'current_cart','coordinates_apply':True}]}

def messages(request,e):
 p=image_path(e)
 return [{'role':'system','content':roles.guidance_for('page_info',request['subtask'])},
         {'role':'user','content':[{'type':'text','text':db.dumps(request)},
          {'type':'image_url','image_url':{'url':'data:'+e['mime']+';base64,'+base64.b64encode(p.read_bytes()).decode()}}]}]

def max_read_calls(source):
 return sum(1+execution_contract()['offers']['evidence_repair_attempts'] if e['stage']=='offer' else 1 for e in source['evidence'])

def run(source,invoke,checkpoint,check_cancel):
 trace={'stages':[],'events':[],'source':identity(),'input':source};readings={};report={'platform':source['platform'],'title':source['title'],'offer_evidence':[],
  'offer_coverage':'partial','offer_coverage_note':'仅回放上传截图，不证明已采集全部优惠页签','detail_facts':{}}
 for evidence in source['evidence']:image_path(evidence)
 checkpoint(trace)
 def stage(name,**v):
  row={'stage':name,'state':'running',**v};trace['stages'].append(row);checkpoint(trace);return row
 for e in source['evidence']:
  check_cancel();p=image_path(e);row=stage('ocr',evidence_id=e['id'],image_sha256=e['sha256'])
  try:ocr=ocr_local.read(p)
  except Exception:
   row.update(state='error',error='本地 OCR 失败；未继续使用旧识别结果');checkpoint(trace);raise
  row.update(state='done',output=ocr);checkpoint(trace)
  frame={'screenshot_path':str(p),'observation_id':e['ref'],'width':ocr['width'],'height':ocr['height'],'targets':[],
         'native_state':{},'package':'com.jingdong.app.mall' if source['platform']=='JD' else 'com.taobao.taobao'}
  words=ocr['records'];read_errors=[]
  def read_model(role,task,request,images=None,cancelled=None):
   check_cancel();callrow=stage('doubao_read',evidence_id=e['id'],request=copy.deepcopy(request),schema_hash=db.digest(roles.schema_for(role,request['subtask'])))
   try:
    answer=invoke(messages(request,e),roles.schema_for(role,request['subtask']),'doubao_read')
    callrow.update(output=answer)
    shape.validate_shape(answer,roles.schema_for(role,request['subtask']))
    callrow.update(state='done');checkpoint(trace);return answer
   except Exception as exc:
    callrow.update(state='error',error='读取调用失败或返回格式不完整');read_errors.append(exc);checkpoint(trace);raise
  def read_crop(f,bounds):
   check_cancel();l,t,r,b=bounds
   l=max(0,int(l));t=max(0,int(t));r=min(f['width'],int(r));b=min(f['height'],int(b))
   if r<=l or b<=t:return []
   with tempfile.TemporaryDirectory(prefix='dp-eval-ocr-') as tmp:
    crop=Path(tmp)/'crop.png'
    with Image.open(f['screenshot_path']) as im:im.crop((l,t,r,b)).resize(((r-l)*2,(b-t)*2)).save(crop)
    o=ocr_local.read(crop)
   out=[{**x,'bounds':[l+x['bounds'][0]//2,t+x['bounds'][1]//2,l+(x['bounds'][2]+1)//2,t+(x['bounds'][3]+1)//2]} for x in o['records']]
   trace['events'].append({'stage':'ocr_crop','ref':e['ref'],'bounds':[l,t,r,b],'records':out});checkpoint(trace);return out
  if e['stage']=='offer':
   request=reading_request(source,e,words);answer=read_model('page_info',source['task_id'],request);data=answer.get('data') or {};page=data.get('page') or {}
   visible=bool(pages.breakdown([w['text'] for w in words]));valid=proof.offer_page_supported(page,source['platform'],visible)
   discount=data.get('discount') or {};raw=discount.get('offers',[])
   facts,empty=proof.read_offers({},words,raw if valid else [],e['ref'],frame,allow_observed_rewards=valid)
   if not valid:
    facts['candidates']=raw;facts['issues'].append({'source':'page','reason':'viewer_not_confirmed','ref':e['ref']})
   facts['display_price']=proof.display_price(discount.get('display_price'),words,e['ref'],frame) if valid else None
   facts['unknowns']=discount.get('unknowns') or []
   if visible and valid and proof.needs_offer_reread(facts,discount):
    for attempt in range(execution_contract()['offers']['evidence_repair_attempts']):
     repair={**request,'repair':{'attempt':attempt+1,'issues':facts['issues'],'candidate_offers':facts.get('candidates',[]),
      'display_price':discount.get('display_price'),'ocr_records':words,'required_fields':['amount_minor','threshold_minor','source_fragments','evidence_bounds']}}
     corrected=read_model('page_info',source['task_id'],repair).get('data') or {}
     if not proof.offer_page_supported(corrected.get('page') or {},source['platform'],visible):break
     extra,_=proof.read_offers({},words,(corrected.get('discount') or {}).get('offers',[]),e['ref'],frame)
     proof.merge_repair(facts,extra);facts['display_price']=facts['display_price'] or proof.display_price((corrected.get('discount') or {}).get('display_price'),words,e['ref'],frame)
   if valid:recover_reward_rows(facts,words,frame,read_crop)
   facts['missing_information']=[{'field':'offer_evidence','reason':i['reason'],'evidence_ref':e['ref'],'source_text':pending_source_text(i),
     'scope':'saved_offer_region','blocks_cart_quote':False,'suggested_action':'reread_saved_region'} for i in facts['issues']]
   state='partial' if facts['issues'] else 'read' if facts['offers'] else 'empty' if empty else 'unreadable'
   readings['offers:'+e['ref']]={'ref':e['ref'],'facts':facts,'state':state,'observed_at':source['capture_date']}
   report['offer_evidence'].append({'ref':e['ref'],'scope':'detail'})
  else:
   runtime=SimpleNamespace(_frame_words=lambda f:words,engine=SimpleNamespace(call=read_model),text_reader=SimpleNamespace(read_crop=read_crop))
   facts=cart_reader.read(runtime,source['task_id'],{'platform':source['platform'],'user_cart_ack':source.get('user_cart_handoff',False)},frame,lambda:True)
   # DP catches transport failures to preserve live phone display; an eval must
   # retain the failure instead of scoring a substituted empty model response.
   if read_errors:raise read_errors[0]
   report.update(cart=facts,cart_frame_ref=e['ref'],cart_observed_at=source['capture_date'])
  row=stage('code_read_validation',evidence_id=e['id']);row.update(state='done',output=copy.deepcopy(facts));checkpoint(trace)
 summary=offer_summary(readings,report)
 report.update(offers=summary.get('offers',[]),offer_rules=summary.get('offer_rules',[]),offer_status=summary.get('state','unreadable'),
  offer_issues=summary.get('issues',[]),offer_candidates=summary.get('candidates',[]),offer_missing_information=summary.get('missing_information',[]))
 # Quote authority follows DP; without a saved explicit user handoff, do not
 # invent it. OCR total remains visible in trace, while confirmed baseline is null.
 cart=report.get('cart') or {};verified=bool(cart and not pages.missing_cart(cart))
 report['purchase']=purchase_report(report,quote_verified=verified)
 diagnostics={};known=output.build(report,rule_diagnostics=diagnostics)
 known.update(image_roles=[{'ref':e['ref'],'role':'cart' if e['stage']=='checkout' else 'offers'} for e in source['evidence']],
              subtask='explain_saved_offers',fingerprint=output.fingerprint(report))
 # DP conclusion contract remains text-only. Context is retained beside this
 # exact packet, rather than splicing old model facts into it.
 trace.update(report=report,rule_diagnostics=diagnostics,known_input=known,known_hash=db.digest(known));checkpoint(trace)
 return known,trace
