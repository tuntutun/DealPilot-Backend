import copy,json
import pytest
import workflow as wf,full_pipeline as fp,store as db,cases
from test_workflow import setup,funded_run,judge_value
from test_platform import env,png


def value(schema):
 if 'enum' in schema:return schema['enum'][0]
 t=schema.get('type');t=t[0] if isinstance(t,list) else t
 if t=='object':return {k:value(v) for k,v in schema['properties'].items()}
 if t=='array':return []
 if t=='string':return 'fixture'
 if t=='boolean':return False
 if t in ('integer','number'):return schema.get('minimum',0)
 return None

def params(setup):
 _,c,_,_,_,v,j,_=setup
 db.execute('UPDATE cases SET platform=? WHERE id=?',('JD',c['id']))
 did=wf.save_dataset({'name':'截图回归','sample_ids':[c['id']],'purpose':'regression'})
 return {'mode':'full','dataset_id':did,'version_id':v,'rubric_id':j}

LINE={'text':'满200减20','bounds':[1,2,11,8],'confidence':0.99}

def fake_ocr(path):
 return {'engine':'ppocr_v6_tiny','records':[dict(LINE)],'width':12,'height':20,'image_sha256':db.sha(path.read_bytes())}

def blank_ocr(path):
 return {'engine':'ppocr_v6_tiny','records':[],'width':12,'height':20,'image_sha256':db.sha(path.read_bytes())}

def reader_answer(schema,line_ids=('F1-L1',)):
 item=value(schema['properties']['offers']['items'])
 item.update(label='满减',type='满减',kind='STORE_THRESHOLD',amount_minor=2000,threshold_minor=20000,
             source_text='满200减20',line_ids=list(line_ids),condition=None)
 return {'offers':[item],'display_prices':[],'unknowns':[]}

def reader_input(msg):
 """The offer_reader request inside DP's {'input': ...} wrapper, or None."""
 content=msg[-1]['content']
 if not isinstance(content,list):return None
 body=json.loads(content[0]['text'])
 return body['input'] if isinstance(body.get('input'),dict) and body['input'].get('subtask')=='READ_OFFER_SCREENS' else None

def fake_model(seen):
 def call(m,msg,schema):
  content=msg[-1]['content'];seen.append((m['role'],content))
  if reader_input(msg):return reader_answer(schema),{'usage':{'prompt_tokens':80,'completion_tokens':30}}
  if isinstance(content,list):
   p=json.loads(content[0]['text']);out=value(schema)
   out['data']['page'].update(platform='JD',page_type='OFFER_PANEL' if p['subtask']=='READ_OFFERS' else 'CART',page_loaded=True)
   out['evidence_refs']=p['input_refs']
   return out,{'usage':{'prompt_tokens':100,'completion_tokens':40}}
  if m['role']=='judge':return judge_value(),{'usage':{'prompt_tokens':200,'completion_tokens':30}}
  return {'identity':{'status':'unknown','reason':'截图身份待核实'},'rows':[]},{'usage':{'prompt_tokens':100,'completion_tokens':20}}
 return call

def test_screenshot_to_judge_and_reusable_conditions(setup,monkeypatch):
 p=params(setup);seen=[];before=db.rows('SELECT * FROM models ORDER BY id')
 monkeypatch.setattr(fp.ocr_local,'read',fake_ocr);monkeypatch.setattr(wf.models,'call',fake_model(seen))
 rid=funded_run(p);assert wf.work_once();r=wf.run_detail(rid)
 assert r['state']=='completed',r['items']
 z=r['items'][0]['result'];assert z['known_input']['baseline']['amount_minor'] is None
 assert z['code_check']['status'] in ('changed','unchanged')
 stages=z['trace']['stages'];assert sum(x['stage']=='ocr' for x in stages)==2
 assert sum(x['stage']=='doubao_read' for x in stages)==2
 assert sum(x['stage']=='code_read_validation' for x in stages)==2
 assert all('TEST_ONLY_GOLD_MARKER' not in json.dumps(c) for role,c in seen if role=='candidate')
 assert [isinstance(content,list) for _,content in seen]==[True,True,False,False]
 packet=json.loads(seen[-1][1]);candidate=json.loads(seen[-2][1]);assert packet['known_input']==candidate==z['known_input']
 assert 'image_url' not in json.dumps(packet)
 sample=wf.get(z['captured_sample_id'],'sample');assert sample['known_hash']==z['known_hash']
 assert any(h['sample_id']==sample['id'] and h['reply']==z['reply'] for h in wf.listing('historical'))
 did=wf.save_dataset({'name':'后续回归','sample_ids':[sample['id']],'purpose':'regression'})
 wf.prepare_run({**p,'mode':'prompt','dataset_id':did})
 wf.prepare_run({**p,'mode':'history','dataset_id':did})
 assert db.rows('SELECT * FROM models ORDER BY id')==before
 assert r['budget_usage']['calls']==4
 assert r['snapshot']['preflight']['stage_calls']=={'doubao_read':2,'doubao':1,'judge':1}
 reader=[x for x in stages if x.get('role')=='offer_reader'];assert len(reader)==1 and reader[0]['state']=='done'
 assert [f['frame'] for f in reader[0]['request']['frames']]==['F1']


def test_ocr_failure_retains_stage_and_makes_no_paid_calls(setup,monkeypatch):
 p=params(setup)
 def fail(path):raise ValueError('OCR 失败')
 monkeypatch.setattr(fp.ocr_local,'read',fail)
 monkeypatch.setattr(wf.models,'call',lambda *a:pytest.fail('no model call'))
 rid=funded_run(p);wf.work_once();r=wf.run_detail(rid)
 assert r['state']=='completed_with_errors' and r['budget_usage']['calls']==0
 assert r['items'][0]['result']['trace']['stages'][0]['state']=='error'
 assert 'judge_packet' not in r['items'][0]['result']


def test_image_tampering_and_source_drift_stop_before_paid_calls(setup,monkeypatch):
 p=params(setup);rid=funded_run(p)
 source=wf.get(p['dataset_id'])['members'][0]['sample']['full_source'];image=fp.image_path(source['evidence'][0]);image.write_bytes(png('red'))
 monkeypatch.setattr(wf.models,'call',lambda *a:pytest.fail('no model call'))
 wf.work_once();r=wf.run_detail(rid);assert r['state']=='completed_with_errors' and not r['budget_usage']['calls']
 assert '变化' in r['items'][0]['error']


def test_screenshot_dataset_not_accepted_as_fixed_known(setup):
 p=params(setup)
 for mode in ('prompt','history'):
  with pytest.raises(ValueError,match='只有截图'):wf.prepare_run({**p,'mode':mode})


def test_budget_covers_read_stage_and_stops_before_output(setup,monkeypatch):
 p=params(setup);snap=wf.prepare_run(p);ids=[snap['version']['model']['id'],snap['rubric']['model']['id']]
 p.update(prices={i:{'input_price':1,'output_price':2,'currency':'CNY'} for i in ids},budget={'limits':{'CNY':100},'max_calls':1},ack_version_warnings=True)
 q=wf.preflight(p);assert q['planned_calls']==4
 rid=wf.create_run({**p,'quote_hash':q['quote_hash']});seen=[]
 monkeypatch.setattr(fp.ocr_local,'read',fake_ocr);monkeypatch.setattr(wf.models,'call',fake_model(seen))
 wf.work_once();r=wf.run_detail(rid)
 assert r['state']=='budget_exhausted' and len(seen)==1 and r['budget_usage']['calls']==1
 assert 'reply' not in r['items'][0]['result'] and 'score' not in r['items'][0]['result']


def test_reader_failure_does_not_turn_into_empty_answer(setup,monkeypatch):
 p=params(setup);seen=[];base=fake_model(seen)
 def call(m,msg,schema):
  if isinstance(msg[-1]['content'],list) and json.loads(msg[-1]['content'][0]['text']).get('subtask')=='CART_FACTS':raise ValueError('模拟读图失败')
  return base(m,msg,schema)
 monkeypatch.setattr(fp.ocr_local,'read',fake_ocr);monkeypatch.setattr(wf.models,'call',call)
 rid=funded_run(p);wf.work_once();r=wf.run_detail(rid)
 assert r['state']=='completed_with_errors'
 assert '模拟读图失败' in r['items'][0]['error'] and 'score' not in r['items'][0]['result']
 assert r['budget_usage']['entries'][-1]['state']=='uncertain'


def test_declared_context_does_not_leak_history_or_gold(setup):
 _,c,*_=setup;c=cases.get(c['id']);c['platform']='京东'
 c['historical']={'_eval_log_context':{'declared_input':{'text':'真实问题'},'platforms':[{'platform':'JD','cart_items':[{'price':'OLD_REPLY'}]}]},'platform_reports':{'offers':['OLD_OCR']}}
 source=fp.freeze_case(c)
 assert source['user_context']['declared_input']['text']=='真实问题'
 assert 'OLD_REPLY' not in db.dumps(source) and 'OLD_OCR' not in db.dumps(source) and 'TEST_ONLY_GOLD_MARKER' not in db.dumps(source)
 assert source['capture_date'] is None


# DP 0.6.0 reads the offer screens of a scan with one text-only offer_reader call.

def scan_source(setup,viewer=None):
 _,c,*_=setup;c=cases.get(c['id']);c['platform']='京东'
 source=fp.freeze_case(c)
 if viewer:
  for e in source['evidence']:
   if e['stage']=='offer':e['viewer']=viewer
 return source

def replay(source,invoke):
 return fp.run(source,invoke,lambda trace:None,lambda:None)

def recording(calls,cart_page='CART'):
 def invoke(msg,schema,stage):
  calls.append(msg)
  if reader_input(msg):return reader_answer(schema)
  out=value(schema);out['data']['page'].update(platform='JD',page_type=cart_page,page_loaded=True);return out
 return invoke

def offer_facts(trace):
 return next(x['output'] for x in trace['stages'] if x['stage']=='code_read_validation' and 'offers' in x['output'])

def test_offer_screens_are_read_in_one_text_call_like_dp(setup,monkeypatch):
 monkeypatch.setattr(fp.ocr_local,'read',fake_ocr);calls=[]
 known,trace=replay(scan_source(setup,{'surface':True,'name':'优惠明细'}),recording(calls))
 readers=[m for m in calls if reader_input(m)];assert len(readers)==1
 msg=readers[0]
 assert msg[0]=={'role':'system','content':fp.offer_batch.INSTRUCTIONS+fp.ROLE_SUFFIX}
 assert all(part['type']=='text' for part in msg[-1]['content']) and 'image_url' not in json.dumps(msg)
 request=reader_input(msg);assert request['frames']==[{'frame':'F1','lines':[{'id':'F1-L1','text':'满200减20'}]}]
 assert msg[-1]['content'][0]['text']==json.dumps({'input':request},ensure_ascii=False,separators=(',',':'))
 facts=offer_facts(trace)
 assert not any(i.get('reason')=='viewer_not_confirmed' for i in facts['issues'])
 assert [o['source_text'] for o in facts['offers']]==['满200减20']

def test_without_a_bound_viewer_a_text_read_cannot_confirm_the_page(setup,monkeypatch):
 monkeypatch.setattr(fp.ocr_local,'read',fake_ocr)
 _,trace=replay(scan_source(setup),recording([]))
 facts=offer_facts(trace)
 assert any(i.get('reason')=='viewer_not_confirmed' for i in facts['issues'])
 assert not facts['offers'] and [o['source_text'] for o in facts['candidates']]==['满200减20']

def test_offer_screens_without_text_make_no_reader_call(setup,monkeypatch):
 monkeypatch.setattr(fp.ocr_local,'read',blank_ocr);calls=[]
 replay(scan_source(setup,{'surface':True,'name':None}),recording(calls))
 assert not any(reader_input(m) for m in calls) and len(calls)==1

def test_offer_reader_failure_is_kept(setup,monkeypatch):
 monkeypatch.setattr(fp.ocr_local,'read',fake_ocr);trace={}
 def invoke(msg,schema,stage):
  if reader_input(msg):raise ValueError('模拟整理失败')
  pytest.fail('cart must not be read after the offer read failed')
 with pytest.raises(ValueError,match='模拟整理失败'):fp.run(scan_source(setup),invoke,lambda t:trace.update(t),lambda:None)
 assert next(x for x in trace['stages'] if x.get('role')=='offer_reader')['state']=='error'

def test_planned_reads_match_the_calls_a_run_can_make(setup):
 source=scan_source(setup);plans=fp.planned_reads(source)
 assert len(plans)==fp.max_read_calls(source)==2
 assert reader_input(plans[0][0]) and plans[0][1]==fp.offer_batch._schema()
