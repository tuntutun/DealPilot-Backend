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

def fake_ocr(path):
 return {'engine':'ppocr_v6_tiny','records':[],'width':12,'height':20,'image_sha256':db.sha(path.read_bytes())}

def fake_model(seen):
 def call(m,msg,schema):
  content=msg[-1]['content'];seen.append((m['role'],content))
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
 assert r['snapshot']['preflight']['stage_calls']=={'doubao_read':3,'doubao':1,'judge':1}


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
 q=wf.preflight(p);assert q['planned_calls']==5
 rid=wf.create_run({**p,'quote_hash':q['quote_hash']});seen=[]
 monkeypatch.setattr(fp.ocr_local,'read',fake_ocr);monkeypatch.setattr(wf.models,'call',fake_model(seen))
 wf.work_once();r=wf.run_detail(rid)
 assert r['state']=='budget_exhausted' and len(seen)==1 and r['budget_usage']['calls']==1
 assert 'reply' not in r['items'][0]['result'] and 'score' not in r['items'][0]['result']


def test_reader_failure_does_not_turn_into_empty_answer(setup,monkeypatch):
 p=params(setup);seen=[];base=fake_model(seen)
 def call(m,msg,schema):
  if isinstance(msg[-1]['content'],list) and json.loads(msg[-1]['content'][0]['text'])['subtask']=='CART_FACTS':raise ValueError('模拟读图失败')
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
