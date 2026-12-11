import io,json,zipfile,sqlite3,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import pytest
from PIL import Image
from fastapi.testclient import TestClient
import store as db,cases,jobs,models,app
from evaluation.judge import RUBRIC_VERSION
from evaluation.dataset import canonical

@pytest.fixture
def env(tmp_path,monkeypatch):
    root=tmp_path/'archive';scope=root/'优惠核价评测';data=scope/'平台数据'
    for k,v in [('ARCHIVE',root),('SCOPE',scope),('DATA',data)]:monkeypatch.setattr(db,k,v)
    db.init();jobs.STOP.clear()
    client=TestClient(app.app);client.headers['X-CSRF-Token']=app.CSRF
    return client

def png(color='black'):
    out=io.BytesIO();Image.new('RGB',(12,20),color).save(out,format='PNG');return out.getvalue()

def sample():
    cid=cases.upload([('offer.png',png()),('checkout.png',png('white'))],{'task_id':'fixture-task','source_id':'TEST','evidence':[{'file':'offer.png','stage':'offer'},{'file':'checkout.png','stage':'checkout'}]})
    c=cases.get(cid)
    payload={'revision':c['revision'],'user_request':'核对实付款及优惠是否计入','author':'测试标注人','reviewer':'测试审核人','human_confirmed':True,'reference':{**cases.blank_ref(),'price':'99.99','discount':'10','included':'included','conditions':'TEST_ONLY_GOLD_MARKER','requirements':'说明优惠不能重复扣减'}}
    return cases.update(cid,payload,True)

def frozen():
    c=sample();return c,cases.freeze_dataset([c['id']],'测试开发集')

def config(client,role):
    r=client.post('/api/models',json={'role':role,'name':'fixture-'+role,'endpoint':'https://example.invalid/v1/chat/completions','model':'fixture-'+role,'api_key':'TEST-SECRET-'+role,'options':{'allow_images':True,'json_mode':'strict','max_tokens':4096,'token_field':'max_completion_tokens'}})
    assert r.status_code==200,r.text
    return r.json()['id']

def queue(client,dsid,mode='compare'):
    p={'dataset_id':dsid,'mode':mode,'baseline_prompt':'基线','candidate_prompt':'候选','name':'测试运行'}
    if mode=='compare':p.update(baseline_model_id=config(client,'candidate'),candidate_model_id=db.one("SELECT id FROM models WHERE role='candidate'")['id'])
    if mode!='rules':p['judge_model_id']=config(client,'judge')
    return jobs.create(p)  # Legacy worker coverage; public paid endpoint is retired.

def fake_call(model,messages,schema=None):
    meta={'mode':'live','response_id':'TEST-ONLY','duration_ms':10,'usage':{'prompt_tokens':100,'completion_tokens':10},'estimated_cost':None,'cost_currency':'CNY'}
    if model['role']=='candidate':
        if schema==models.READING_SCHEMA:
            assert 'TEST_ONLY_GOLD_MARKER' not in json.dumps(messages)
            assert sum(x.get('type')=='image_url' for x in messages[-1]['content'])==2
            return {'payable_minor':9999,'discount_minor':1000,'included':'included','facts':[],'conditions':['TEST_ONLY_GOLD_MARKER'],'unknowns':[]},meta
        # The reading can contain extracted facts; gold is never directly passed.
        return {'payable_minor':9999,'text':'实付 99.99 元，优惠 10 元已计入，不可重复扣减。'},meta
    content=messages[-1]['content']
    p=json.loads(content if isinstance(content,str) else content[0]['text'])
    if isinstance(content,str):assert p['evidence_basis']=='text_evidence_only' and not p['screenshots_attached']
    else:assert sum(x.get('type')=='image_url' for x in content)==2
    assert 'run' not in p['candidate'] and 'fixture-candidate' not in json.dumps(p)
    result={'rubric_version':RUBRIC_VERSION,'case_id':p['case_id'],'stages':{}}
    for stage,info in p['stages'].items():
        out=p['candidate'][stage];quote=out if isinstance(out,str) else canonical(out).decode()
        result['stages'][stage]={'criteria':[{'id':c['id'],'kind':c['kind'],'verdict':'pass','reason':'测试替身验证管线，不代表模型能力','finding_type':'observed','candidate_path':'','candidate_quote':quote,'evidence_ids':c.get('evidence_ids',[])} for c in info['expected_criteria']]}
    return result,meta

def test_boundary_and_secrets(env):
    assert env.post('/api/models',headers={'X-CSRF-Token':'wrong'},json={}).status_code==403
    assert env.get('/api/bootstrap',headers={'Origin':'https://evil.invalid'}).status_code==403
    assert env.get('/api/bootstrap',headers={'Host':'evil.invalid'}).status_code==403
    mid=config(env,'judge');public=env.get('/api/bootstrap').text
    assert 'TEST-SECRET' not in public and '"secret"' not in public
    row=db.one('SELECT * FROM models WHERE id=?',(mid,));assert row['secret']!='TEST-SECRET-judge';assert db.decode(row['secret'])=='TEST-SECRET-judge'

def test_upload_archive_unknown_date_and_traversal(env):
    r=env.post('/api/import/upload',files=[('files',('a.png',png(),'image/png'))],data={'metadata':json.dumps({'title':'上传测试'})})
    assert r.status_code==200,r.text
    c=cases.get(r.json()['id']);assert c['captured_at']=='unknown' and c['evidence'][0]['date_basis']=='unknown'
    assert env.get('/api/cases/'+c['id']+'/images/'+c['evidence'][0]['id']).content==png()
    b=io.BytesIO()
    with zipfile.ZipFile(b,'w') as z:z.writestr('../outside.png',png())
    with pytest.raises(ValueError,match='不安全'):cases.upload([('evil.zip',b.getvalue())],{})

def test_approval_versions_and_immutable_freeze(env):
    c,d=frozen();before=db.one('SELECT manifest FROM datasets WHERE id=?',(d,))['manifest']
    with pytest.raises(ValueError,match='其他页面'):cases.update(c['id'],{'revision':1})
    cases.update(c['id'],{'revision':c['revision'],'title':'修订'})
    assert db.one('SELECT manifest FROM datasets WHERE id=?',(d,))['manifest']==before
    with pytest.raises(ValueError,match='已审核'):cases.freeze_dataset([c['id']],'不可冻结')

def test_images_hash_and_missing_stage(env):
    c=sample();e=c['evidence'][0];(db.ARCHIVE/e['path']).write_bytes(png('red'))
    with pytest.raises(ValueError):cases.freeze_dataset([c['id']],'篡改图')
    r=env.get('/api/cases/'+c['id']+'/images/'+e['id']);assert r.status_code==400
    with pytest.raises(ValueError,match='同时选中'):cases.update(c['id'],{'revision':c['revision'],'human_confirmed':True,'evidence':[{'id':e['id'],'included':False}]},True)

def test_live_pipeline_provenance_acceptance_stale(env,monkeypatch):
    c,d=frozen();rid=queue(env,d);monkeypatch.setattr(models,'call',fake_call)
    assert jobs.work_once();r=jobs.run_detail(rid)
    assert r['state']=='completed',r
    assert r['total_calls']==6 and not r['acceptance_blockers'],r
    assert all(i['report']['assessment']=='pass' for i in r['items']),r
    assert r['release_eligible'] is False and r['costs']['CNY']['unpriced_calls']==6
    exported=env.get('/api/runs/'+rid+'/export');assert 'TEST-SECRET' not in exported.text and '"secret"' not in exported.text
    assert env.post('/api/runs/'+rid+'/accept',json={'confirmed':True,'reviewer':'测试复核人'}).status_code==200
    cases.update(c['id'],{'revision':c['revision']})
    assert any('标准已修改' in x for x in jobs.run_detail(rid)['acceptance_blockers'])
    assert env.post('/api/runs/'+rid+'/accept',json={'confirmed':True,'reviewer':'测试复核人'}).status_code==400

def test_hard_rule_failure_and_issue(env,monkeypatch):
    c,d=frozen();rid=queue(env,d)
    def wrong(model,messages,schema=None):
        out,meta=fake_call(model,messages,schema)
        if schema==models.READING_SCHEMA:out['payable_minor']=8999
        return out,meta
    monkeypatch.setattr(models,'call',wrong);jobs.work_once();r=jobs.run_detail(rid)
    assert all(i['report']['assessment']=='fail' for i in r['items']),r
    assert len(db.rows('SELECT * FROM issues'))==2
    assert env.post('/api/runs/'+rid+'/accept',json={'confirmed':True,'reviewer':'测试'}).status_code==400
    issue=db.one('SELECT * FROM issues')
    assert env.post('/api/issues/'+issue['id']+'/review',json={'status':'resolved','reviewer':'测试','note':'不能关闭','verified_run_id':rid}).status_code==400

def test_api_failure_not_success_and_cancel_restart(env,monkeypatch):
    c,d=frozen();rid=queue(env,d)
    def fail(*a,**kw):raise ValueError('模型接口返回 HTTP 401；未自动重试')
    monkeypatch.setattr(models,'call',fail);jobs.work_once();r=jobs.run_detail(rid)
    assert r['state']=='completed_with_errors' and r['total_calls']==2
    assert len(db.rows('SELECT * FROM issues'))==2
    rid2=queue(env,d);assert env.post('/api/runs/'+rid2+'/cancel',json={}).status_code==200
    assert not jobs.work_once();assert all(i['state']=='cancelled' for i in jobs.run_detail(rid2)['items'])
    db.execute("UPDATE runs SET state='running' WHERE id=?",(rid2,));db.init();assert jobs.run_detail(rid2)['state']=='interrupted';assert not jobs.work_once()

def test_backup_restore(env,tmp_path):
    sample();r=env.post('/api/backups',json={});assert r.status_code==200,r.text
    b=r.json();assert b['integrity']=='ok' and b['cases']==1
    dest=tmp_path/'restored.sqlite3'
    with sqlite3.connect(b['path']) as src,sqlite3.connect(dest) as dst:src.backup(dst)
    with sqlite3.connect(dest) as c:assert c.execute('PRAGMA integrity_check').fetchone()[0]=='ok';assert c.execute('SELECT count(*) FROM cases').fetchone()[0]==1

def test_transport_payload_and_missing_cost(env,monkeypatch):
    mid=config(env,'judge');m=db.one('SELECT * FROM models WHERE id=?',(mid,));captured={}
    class Resp:
        def __enter__(self):return self
        def __exit__(self,*a):pass
        def read(self,*a):return json.dumps({'choices':[{'finish_reason':'stop','message':{'content':'{"x":1}'}}]}).encode()
    class Opener:
        def open(self,r,**kw):captured.update(json.loads(r.data));return Resp()
    monkeypatch.setattr(models.urllib.request,'build_opener',lambda *a:Opener())
    out,meta=models.call(m,[{'role':'user','content':'test'}],{'type':'object'})
    assert captured['max_completion_tokens']==4096 and 'max_tokens' not in captured
    assert 'temperature' not in captured and out=={'x':1} and meta['estimated_cost'] is None


def test_invalid_uploads_return_actionable_errors(env):
    for filename,data in [('bad.png',b'not an image'),('bad.zip',b'not a zip')]:
        r=env.post('/api/import/upload',files=[('files',(filename,data))])
        assert r.status_code==400 and r.json()['error']
    assert not db.rows('SELECT * FROM cases')

def test_responses_adapter_images_schema_usage(env,monkeypatch):
    mid=config(env,'candidate');m=db.one('SELECT * FROM models WHERE id=?',(mid,));m['endpoint']='https://ark.cn-beijing.volces.com/api/v3/responses';captured={}
    class Resp:
        def __enter__(self):return self
        def __exit__(self,*a):pass
        def read(self,*a):return json.dumps({'status':'completed','id':'test-response','output':[{'type':'message','role':'assistant','content':[{'type':'output_text','text':'{"x":1}'}]}],'usage':{'input_tokens':123,'output_tokens':45}}).encode()
    class Opener:
        def open(self,r,**kw):captured.update(json.loads(r.data));return Resp()
    monkeypatch.setattr(models.urllib.request,'build_opener',lambda *a:Opener())
    out,meta=models.call(m,[{'role':'system','content':'原版 Prompt'},{'role':'user','content':[{'type':'text','text':'evidence'},{'type':'image_url','image_url':{'url':'data:image/png;base64,AAAA'}}]}],{'type':'object'})
    assert out=={'x':1} and meta['usage']['prompt_tokens']==123
    assert captured['thinking']=={'type':'disabled'} and captured['store'] is False
    assert captured['instructions']=='原版 Prompt' and captured['text']['format']['strict'] is True
    assert captured['input'][0]['content'][1]['type']=='input_image'
    assert 'messages' not in captured and 'max_tokens' not in captured


def test_dp_prompt_profile_used_and_frozen(env,monkeypatch):
    import dp_profile
    c,d=frozen();cm=config(env,'candidate');jm=config(env,'judge')
    rid=jobs.create({'dataset_id':d,'mode':'compare','prompt_profile':dp_profile.ID,'baseline_model_id':cm,'candidate_model_id':cm,'judge_model_id':jm,'baseline_prompt':dp_profile.OUTPUT_PROMPT,'candidate_prompt':dp_profile.OUTPUT_PROMPT})
    stages=[]
    def inner_call(m,messages,schema=None):
        if m['role']=='candidate' and schema==dp_profile.SOURCE['output_schema']:
            assert messages[0]['content']==dp_profile.OUTPUT_PROMPT
            data=json.loads(messages[1]['content'][0]['text'])['input'];assert data['sources']
            stages.append('dp-output')
            return {'identity':{'status':'unknown','reason':'测试案例'},'rows':[{'source_ids':[s['id']],'title':s['text'],'description':'','condition':''} for s in data['sources']]},{'mode':'live','duration_ms':1}
        if m['role']=='candidate':assert messages[0]['content']==dp_profile.READING_PROMPT
        return fake_call(m,messages,schema)
    def call(*args,**kwargs):
        try:return inner_call(*args,**kwargs)
        except Exception as e:raise ValueError('test provider: '+str(e)) from e
    monkeypatch.setattr(models,'call',call);jobs.work_once();result=jobs.run_detail(rid)
    assert result['state']=='completed',[(i['error'],[c['stage'] for c in i['calls']]) for i in result['items']]
    assert stages==['dp-output','dp-output'] and result['snapshot']['renderer']=='dp-editorial-eval-v1'
    assert result['snapshot']['prompt_profile']['sha256']==dp_profile.SHA
    assert result['items'][0]['output']['raw_output']['dp_output']['rows']
    assert not result['release_eligible']


def test_dp_output_rejects_invented_or_duplicate_sources(env):
    import dp_profile
    reading={'facts':['优惠券原文'],'conditions':[],'payable_minor':1000}
    data=dp_profile.source_input(reading,'问题')
    raw={'identity':{'status':'unknown','reason':'未核实'},'rows':[{'source_ids':['invented'],'title':'优惠','description':'','condition':''}]}
    with pytest.raises(ValueError,match='编造'):dp_profile.render(raw,reading,data)
    raw['rows'][0]['source_ids']=['source-1'];raw['rows'].append(dict(raw['rows'][0]))
    with pytest.raises(ValueError,match='重复'):dp_profile.render(raw,reading,data)
