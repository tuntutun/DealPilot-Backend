import copy,json,zipfile,io
import pytest
import workflow as wf,store as db,cases,dp_pipeline as dp
from test_platform import env,config,sample,png
from test_dp_pipeline import fixture_report

@pytest.fixture
def setup(env):
 wf.init();wf.STOP.clear()
 c=fixture_report(sample());known=dp.freeze_input(c,'source')['input']
 reply={'identity':{'status':'unknown','reason':'待核实'},'rows':[]}
 sid=wf.capture(c['id'],known,{'kind':'original_log','input_path':'fixture/input-r.json'},reply,request_id='r')
 cm=config(env,'candidate');jm=config(env,'judge')
 vid=wf.save_version({'name':'候选','model_id':cm,'prompt':dp.output.INSTRUCTIONS},'version')
 jid=wf.save_version({'name':'规则','model_id':jm,'prompt':wf.JUDGE_PROMPT,'criteria':wf.CRITERIA,'reviewer':'人'},'rubric')
 did=wf.save_dataset({'name':'探索','sample_ids':[sid],'purpose':'regression','formal':False})
 return env,c,known,reply,sid,vid,jid,did

def funded_run(p):
 snap=wf.prepare_run(p)
 mids=[snap['rubric']['model']['id']]+([snap['version']['model']['id']] if snap['version'] else [])
 p={**p,'prices':{mid:{'currency':'CNY','input_price':1,'output_price':2} for mid in mids},'budget':{'limits':{'CNY':100}},'ack_version_warnings':True}
 q=wf.preflight(p);return wf.create_run({**p,'quote_hash':q['quote_hash']})

def judge_value(n=5):
 return {'scores':[{'id':c['id'],'score':n,'reason':'依据条件','known_evidence':'优惠门槛','reply_evidence':'回复内容','critical_failure':False} for c in wf.CRITERIA]}

def test_modes_use_same_known_without_images_or_gold_in_candidate(setup,monkeypatch):
 env,c,known,reply,sid,vid,jid,did=setup;before=db.rows('SELECT * FROM models ORDER BY id');seen=[]
 def call(m,msg,schema=None):
  assert all(isinstance(x['content'],str) for x in msg)
  body=json.loads(msg[-1]['content']);seen.append((m['role'],body))
  if m['role']=='candidate':
   assert body==known and 'TEST_ONLY_GOLD_MARKER' not in json.dumps(body)
   return reply,{'duration_ms':1}
  assert body['known_input']==known and body['reply']==reply
  assert 'requested_model' not in body and 'image_url' not in json.dumps(body)
  return judge_value(),{'duration_ms':1}
 monkeypatch.setattr(wf.models,'call',call)
 old=funded_run({'mode':'history','dataset_id':did,'rubric_id':jid});wf.work_once()
 new=funded_run({'mode':'prompt','dataset_id':did,'rubric_id':jid,'version_id':vid,'baseline_run_id':old});wf.work_once()
 assert [r for r,_ in seen]==['judge','candidate','judge']
 assert wf.run_detail(old)['state']==wf.run_detail(new)['state']=='completed'
 assert wf.compare(new,old)['unchanged']==1
 assert wf.run_detail(new)['items'][0]['result']['code_check']['validated_output']['baseline']['amount_minor']==9999
 assert db.rows('SELECT * FROM models ORDER BY id')==before
 assert 'TEST-SECRET' not in json.dumps(wf.run_detail(new)) and 'secret' not in json.dumps(wf.catalog())

def test_dataset_freezes_annotations_and_requires_review(setup):
 _,c,known,reply,sid,vid,jid,did=setup
 with pytest.raises(ValueError,match='审核'):wf.save_dataset({'name':'正式','sample_ids':[sid],'purpose':'regression','formal':True})
 wf.save_annotation(c['id'],{'source_type':'constructed','status':'reviewed','expectations':'不能重复扣券','author':'甲','reviewer':'乙'})
 assert wf.get(did)['members'][0]['annotation']['status']=='unannotated'
 assert wf.get(sid)['known_input']==known
 new=wf.save_dataset({'name':'正式','sample_ids':[sid],'purpose':'regression','formal':True})
 assert wf.get(new)['members'][0]['annotation']['expectations']=='不能重复扣券'
 assert wf.get(did)['hash']!=wf.get(new)['hash']

def test_full_and_missing_history_fail_before_calls(setup,monkeypatch):
 _,c,known,reply,sid,vid,jid,did=setup
 monkeypatch.setattr(wf.models,'call',lambda *a,**k:pytest.fail('no calls'))
 with pytest.raises(ValueError,match='版本或记录'):wf.create_run({'mode':'full'})
 sid2=wf.capture(c['id'],known,{'kind':'original_log','input_path':'other'},request_id='different')
 d2=wf.save_dataset({'name':'缺旧回复','sample_ids':[sid2],'purpose':'test'})
 with pytest.raises(ValueError,match='原始旧回复'):wf.create_run({'mode':'history','dataset_id':d2,'rubric_id':jid})
 assert not wf.run_list()

def test_failed_judge_retains_candidate_and_does_not_retry(setup,monkeypatch):
 _,c,known,reply,sid,vid,jid,did=setup;calls=[]
 def call(m,msg,schema):
  calls.append(m['role'])
  if m['role']=='judge':raise ValueError('连接失败')
  return reply,{'duration_ms':1}
 monkeypatch.setattr(wf.models,'call',call)
 rid=funded_run({'mode':'prompt','dataset_id':did,'rubric_id':jid,'version_id':vid});wf.work_once();assert not wf.work_once()
 r=wf.run_detail(rid);assert r['state']=='completed_with_errors'
 assert r['items'][0]['result']['reply']==reply and r['summary']['mean'] is None
 assert calls==['candidate','judge']

def test_comparison_rejects_different_rubric_and_missing_scores(setup,monkeypatch):
 _,c,known,reply,sid,vid,jid,did=setup
 monkeypatch.setattr(wf.models,'call',lambda *a,**k:(judge_value(),{}))
 old=funded_run({'mode':'history','dataset_id':did,'rubric_id':jid});wf.work_once()
 j=wf.get(jid);other=wf.save_version({'name':'另一个','model_id':j['model']['id'],'prompt':'不同规则','criteria':wf.CRITERIA,'reviewer':'人'},'rubric')
 with pytest.raises(ValueError,match='相同'):wf.create_run({'mode':'prompt','dataset_id':did,'rubric_id':other,'version_id':vid,'baseline_run_id':old})
 v=judge_value();v['scores'][0]['score']=None
 assert wf.validate_score(v,wf.CRITERIA)['total'] is None
 v['scores'].append(v['scores'][0])
 with pytest.raises(ValueError,match='维度'):wf.validate_score(v,wf.CRITERIA)

def test_log_import_binds_request_and_does_not_rebuild_reports(setup):
 _,c,known,reply,sid,vid,jid,did=setup
 root=db.ARCHIVE/'cases'/'task'/'snapshot';orig=root/'originals';orig.mkdir(parents=True)
 (root/'task.json').write_text(json.dumps({'id':c['task_id'],'context':{'platform_reports':{'must':'not rebuild'}}}))
 (orig/'input-abc.json').write_text(json.dumps(known));(orig/'output-abc.json').write_text(json.dumps(reply))
 (orig/'output-unpaired.json').write_text(json.dumps({'OLD':'do not pair'}))
 (orig/'input-read.json').write_text(json.dumps({'role':'page_info','input':{'sources':[]}}))
 r=wf.import_logs();assert r['samples']==1 and not r['errors']
 s=[x for x in wf.listing('sample') if x['request_id']=='abc'][0]
 assert s['known_input']==known
 h=[x for x in wf.listing('historical') if x['sample_id']==s['id']]
 assert len(h)==1 and h[0]['reply']==reply
 (root/'task.json').write_text(json.dumps({'id':c['task_id'],'dp_version':{'commit':'a'*40,'app_version':'new metadata'}}))
 assert wf.import_logs()['samples']==1
 assert len([x for x in wf.listing('sample') if x['request_id']=='abc'])==1
 assert len([x for x in wf.listing('historical') if x['sample_id']==s['id']])==1

def test_uploaded_known_bundle_keeps_provenance_and_real_task_binding(env):
 wf.init();b={'source_type':'constructed','input':{'sources':[],'baseline':{'amount_minor':100}},'reply':{'rows':[]}}
 cid=cases.upload([('offer.png',png()),('known.json',json.dumps(b).encode())],{'task_id':'constructed'})
 assert wf.annotation(cid)['source_type']=='constructed'
 s=wf.listing('sample')[0];assert s['provenance']['kind']=='manual' and s['known_input']==b['input']
 b.update(source_type='real',task_id='wrong',request_id='id')
 with pytest.raises(ValueError,match='不一致'):cases.upload([('offer.png',png()),('known.json',json.dumps(b).encode())],{'task_id':'correct'})
 assert not db.one('SELECT id FROM cases WHERE task_id=?',('correct',))

def test_api_exports_no_credentials_and_ui_catalog_has_three_modes(setup):
 client,*_=setup
 r=client.get('/api/workflow');assert r.status_code==200
 assert list(r.json()['modes'])==['full','prompt','history']
 assert 'secret' not in r.text and 'TEST-SECRET' not in r.text
 r=client.post('/api/workflow/runs',json={'mode':'full'});assert r.status_code==400

def test_version_edit_and_delete_preserve_old_run_snapshots(setup,monkeypatch):
 client,c,known,reply,sid,vid,jid,did=setup
 monkeypatch.setattr(wf.models,'call',lambda m,*args,**kwargs:(reply if m['role']=='candidate' else judge_value(),{}))
 rid=funded_run({'mode':'prompt','dataset_id':did,'rubric_id':jid,'version_id':vid});wf.work_once()
 before=wf.run_detail(rid)['snapshot'];old=wf.get(vid);connections=db.rows('SELECT * FROM models ORDER BY id')
 payload={'id':vid,'expected_hash':old['hash'],'name':'修改后 Core','prompt':'新提示词','model_id':old['model']['id']}
 response=client.post('/api/workflow/versions/version',json=payload);assert response.status_code==200,response.text
 new=response.json()['id'];v=wf.get(new)
 assert v['revision']==2 and v['previous_id']==vid and v['name']=='修改后 Core'
 assert [x['id'] for x in wf.listing('version')]==[new]
 assert wf.run_detail(rid)['snapshot']==before and wf.get(vid)['prompt']==old['prompt']
 assert client.post('/api/workflow/versions/version',json=payload).status_code==400
 with pytest.raises(ValueError,match='新修订'):wf.create_run({'mode':'prompt','dataset_id':did,'rubric_id':jid,'version_id':vid})
 assert client.post('/api/workflow/records/'+new+'/delete',json={'expected_hash':'stale'}).status_code==400
 response=client.post('/api/workflow/records/'+new+'/delete',json={'expected_hash':v['hash']});assert response.status_code==200
 assert not wf.listing('version') and wf.run_detail(rid)['snapshot']==before
 with pytest.raises(ValueError,match='删除'):wf.create_run({'mode':'prompt','dataset_id':did,'rubric_id':jid,'version_id':new})
 assert db.rows('SELECT * FROM models ORDER BY id')==connections
 assert 'secret' not in client.get('/api/workflow/records/'+vid).text


def test_rubric_edit_keeps_prior_scores_and_run_list_metadata(setup,monkeypatch):
 client,c,known,reply,sid,vid,jid,did=setup
 monkeypatch.setattr(wf.models,'call',lambda *a,**k:(judge_value(4),{}))
 rid=funded_run({'mode':'history','name':'旧版基线','dataset_id':did,'rubric_id':jid});wf.work_once()
 before=wf.run_detail(rid);j=wf.get(jid)
 new=wf.save_version({'id':jid,'expected_hash':j['hash'],'name':'新规则','model_id':j['model']['id'],'prompt':'调整标准','criteria':wf.CRITERIA,'reviewer':'复核人'},'rubric')
 assert wf.run_detail(rid)['summary']['mean']==80
 assert wf.run_detail(rid)['snapshot']==before['snapshot']
 assert wf.listing('rubric')[0]['id']==new
 row=wf.run_list()[0];assert row['name']=='旧版基线' and row['sample_count']==row['scored']==1 and row['mean']==80
 assert row['rubric_name']==j['name'] and 'snapshot' not in row
 response=client.post('/api/workflow/records/'+new+'/delete',json={'expected_hash':wf.get(new)['hash']});assert response.status_code==200
 assert not wf.catalog()['rubrics']
 assert client.post('/api/workflow/records/'+sid+'/delete',json={'expected_hash':wf.get(sid)['hash']}).status_code==400


def test_dataset_delete_hides_new_selection_but_preserves_samples_and_runs(setup,monkeypatch):
 client,c,known,reply,sid,vid,jid,did=setup
 monkeypatch.setattr(wf.models,'call',lambda *a,**k:(judge_value(4),{}))
 old=funded_run({'mode':'history','dataset_id':did,'rubric_id':jid});wf.work_once()
 queued=funded_run({'mode':'history','dataset_id':did,'rubric_id':jid})
 before=wf.run_detail(old);samples=wf.listing('sample');case_before=cases.get(c['id']);d=wf.get(did)
 assert client.post('/api/workflow/records/'+did+'/delete',json={'expected_hash':'stale'}).status_code==400
 assert wf.listing('dataset')
 assert client.post('/api/workflow/records/'+did+'/delete',json={'expected_hash':d['hash']}).status_code==200
 assert not wf.catalog()['datasets']
 assert wf.get(did)==d and wf.record_detail(did)['management']['deleted']==1
 assert wf.listing('sample')==samples and cases.get(c['id'])==case_before
 assert wf.run_detail(old)==before
 with pytest.raises(ValueError,match='删除'):wf.preflight({'mode':'history','dataset_id':did,'rubric_id':jid})
 with pytest.raises(ValueError,match='删除'):wf.create_run({'mode':'history','dataset_id':did,'rubric_id':jid})
 wf.work_once();assert wf.run_detail(queued)['state']=='completed'
 assert wf.run_detail(queued)['summary']['mean']==80
 assert client.get('/api/workflow/runs/'+old+'/export').status_code==200

def test_rubric_anchors_roundtrip_and_judge_packet(setup):
 _,c,known,reply,sid,vid,jid,did=setup
 rubric=wf.get(jid,'rubric')
 assert all(len(c['anchors'])==6 for c in rubric['criteria'])
 packet=wf.controls.judge_packet(wf.get(sid),wf.annotation(c['id']),rubric,reply)
 assert packet['criteria']==wf.CRITERIA
 assert 'anchors' in packet['criteria'][0]
 assert 'model' not in packet and 'human_score' not in packet['human_standard']
 bad=copy.deepcopy(wf.CRITERIA);bad[0]['anchors']=['incomplete']
 with pytest.raises(ValueError,match='六档'):
  wf.save_version({'name':'bad','model_id':rubric['model']['id'],'prompt':wf.JUDGE_PROMPT,'criteria':bad,'reviewer':'reviewer'},'rubric')
