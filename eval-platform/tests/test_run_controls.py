import copy,json
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import pytest
from test_workflow import setup,judge_value
from test_platform import env
import workflow as wf,run_controls as rc,store as db

def params(setup,mode='prompt',limits=None,max_calls=None):
 _,_,_,_,_,v,j,d=setup
 snap=wf.prepare_run({'mode':mode,'dataset_id':d,'rubric_id':j,'version_id':v})
 ms=[snap['rubric']['model']]+([snap['version']['model']] if mode=='prompt' else [])
 p={'name':'预算验证','mode':mode,'dataset_id':d,'rubric_id':j,'version_id':v,
    'prices':{m['id']:{'input_price':1,'output_price':2,'currency':'CNY'} for m in ms},
    'budget':{'limits':limits or {'CNY':10}},'ack_version_warnings':True}
 if max_calls is not None:p['budget']['max_calls']=max_calls
 return p

def submit(p):
 q=wf.preflight(p);assert not q['errors'],q
 return wf.create_run({**p,'quote_hash':q['quote_hash']})

def mock_call(m,msg,schema):
 return ({'identity':{'status':'unknown','reason':'未知'},'rows':[]} if m['role']=='candidate' else judge_value()),{'usage':{'prompt_tokens':100,'completion_tokens':20}}

def test_preview_missing_prices_and_budget_cannot_submit(setup,monkeypatch):
 monkeypatch.setattr(wf.models,'call',lambda *a:pytest.fail('preview must not call'))
 p=params(setup);p.pop('prices');p.pop('budget');q=wf.preflight(p)
 assert q['planned_calls']==2 and q['estimated_upper']=={} and len(q['errors'])>=3
 with pytest.raises(ValueError,match='单价'):wf.create_run({**p,'quote_hash':q['quote_hash']})
 assert not wf.run_list()

@pytest.mark.parametrize('bad',[0,-1,None,'10',float('inf'),float('nan'),True])
def test_invalid_limits_rejected(setup,bad):
 p=params(setup,limits={'CNY':bad})
 # Non-finite JSON is rejected at the HTTP boundary/serialization too.
 with pytest.raises(ValueError):
  q=wf.preflight(p);wf.create_run({**p,'quote_hash':q['quote_hash']})
 assert not wf.run_list()

def test_no_preview_stale_preview_and_warning_ack_rejected(setup):
 p=params(setup)
 with pytest.raises(ValueError,match='预览'):wf.create_run(p)
 q=wf.preflight(p)
 with pytest.raises(ValueError,match='确认'):wf.create_run({**p,'quote_hash':q['quote_hash'],'ack_version_warnings':False})
 p['budget']['limits']['CNY']=9
 with pytest.raises(ValueError,match='预览'):wf.create_run({**p,'quote_hash':q['quote_hash']})
 assert not wf.run_list()

def test_first_call_cannot_fit_no_network(setup,monkeypatch):
 monkeypatch.setattr(wf.models,'call',lambda *a:pytest.fail('budget must block'))
 p=params(setup,limits={'CNY':.00000001});q=wf.preflight(p);assert q['partial_expected']
 rid=submit(p);wf.work_once();r=wf.run_detail(rid)
 assert r['state']=='budget_exhausted' and r['budget_usage']['calls']==0
 assert r['summary']['mean'] is None


def test_call_cap_preserves_reply_and_unknown_cost_reserve(setup,monkeypatch):
 calls=[]
 def call(*a):calls.append(a);return mock_call(*a)[0],{}  # missing usage is not free
 monkeypatch.setattr(wf.models,'call',call)
 rid=submit(params(setup,max_calls=1));wf.work_once();r=wf.run_detail(rid)
 assert len(calls)==1 and r['state']=='budget_exhausted'
 assert r['items'][0]['result']['reply']['rows']==[]
 assert r['budget_usage']['unsettled_reserve']['CNY']>0
 assert r['summary']['mean'] is None
 wf.init();assert wf.run_detail(rid)['budget_usage']==r['budget_usage'];assert not wf.work_once()


def test_timeout_retains_reservation_and_never_retries(setup,monkeypatch):
 calls=[]
 def call(*a):calls.append(a);raise ValueError('timeout')
 monkeypatch.setattr(wf.models,'call',call)
 rid=submit(params(setup));wf.work_once();r=wf.run_detail(rid)
 assert r['state']=='completed_with_errors' and len(calls)==1
 assert r['budget_usage']['entries'][0]['state']=='uncertain'
 assert r['budget_usage']['occupied']['CNY']>0
 assert not wf.work_once()


def test_separate_currency_limits_frozen_prices_and_unchanged_connections(setup,monkeypatch):
 before=db.rows('SELECT * FROM models ORDER BY id');p=params(setup)
 judge=wf.get(p['rubric_id'])['model']['id'];p['prices'][judge]['currency']='USD';p['budget']['limits']['USD']=1
 q=wf.preflight(p);assert set(q['estimated_upper'])=={'CNY','USD'}
 monkeypatch.setattr(wf.models,'call',mock_call)
 rid=submit(p);wf.work_once();r=wf.run_detail(rid)
 assert r['state']=='completed' and r['budget_usage']['calls']==2
 assert r['budget_usage']['reported_cost']=={'CNY':.00014,'USD':.00014}
 assert db.rows('SELECT * FROM models ORDER BY id')==before
 assert r['snapshot']['provenance']['execution']['backend_commit']==wf.dp_pipeline.identity()['backend_commit']
 assert r['snapshot']['provenance']['known_sources'][0]['commit'] is None
 assert 'TEST-SECRET' not in db.dumps(r)


def test_reported_overrun_stops_remaining_calls(setup,monkeypatch):
 seen=[]
 def call(*a):seen.append(1);return mock_call(*a)[0],{'usage':{'prompt_tokens':10**9,'completion_tokens':1}}
 monkeypatch.setattr(wf.models,'call',call)
 rid=submit(params(setup));wf.work_once();r=wf.run_detail(rid)
 assert len(seen)==1 and r['state']=='budget_exhausted'
 assert 'budget_warning' in r['items'][0]['result']


def test_new_target_invalidates_preview_and_history_has_provenance(setup,monkeypatch):
 p=params(setup,'history');q=wf.preflight(p);old=rc.target()
 monkeypatch.setattr(rc,'target',lambda:{**old,'commit':'b'*40})
 with pytest.raises(ValueError,match='预览'):wf.create_run({**p,'quote_hash':q['quote_hash']})
 monkeypatch.setattr(wf.models,'call',mock_call)
 rid=submit(p);wf.work_once();r=wf.run_detail(rid)
 assert r['snapshot']['provenance']['execution_used'] is False
 assert r['snapshot']['provenance']['target']['commit']=='b'*40
 assert r['budget_usage']['calls']==1


def test_known_version_is_declared_not_inferred(setup):
 _,c,known,reply,*_=setup
 sid=wf.capture(c['id'],known,{'kind':'original_log','dp_commit':'a'*40,'app_version':'old'},reply,request_id='old')
 p=params(setup);p['dataset_id']=wf.save_dataset({'name':'旧版集','sample_ids':[sid],'purpose':'regression'})
 q=wf.preflight(p)
 assert q['versions']['known_sources'][0]['commit']=='a'*40
 assert any('PR #92' in w for w in q['versions']['warnings'])
 with pytest.raises(ValueError,match='40 位'):wf.capture(c['id'],known,{'kind':'original_log','dp_commit':'a6a617a'})


def test_atomic_reservation_and_unsubmitted_budget_cannot_be_bypassed(setup):
 p=params(setup,max_calls=1);rid=submit(p);snap=json.loads(db.one('SELECT snapshot FROM wf_runs WHERE id=?',(rid,))['snapshot'])
 db.execute("UPDATE wf_runs SET state='running' WHERE id=?",(rid,));item=db.one('SELECT * FROM wf_items WHERE run_id=?',(rid,))
 def reserve():
  try:return rc.reserve(item,snap,snap['version']['model'],[{'role':'user','content':'test'}],None,'doubao')
  except rc.BudgetStop:return None
 with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(lambda _:reserve(),range(2)))
 assert sum(bool(x) for x in results)==1
 assert rc.ledger_summary(rid)['calls']==1
 response=setup[0].post('/api/runs',json={'mode':'compare'})
 assert response.status_code==400 and '预算' in response.text


def test_source_revision_change_with_identical_modules_remains_compatible(setup):
 v=copy.deepcopy(wf.dp_pipeline.identity());v['backend_commit']='f'*40;v['app_version']='older'
 assert rc.compatible_code(v)
 v['files']['output.py']['sha256']='f'*64
 assert not rc.compatible_code(v)
