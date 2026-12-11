"""Experiment provenance and durable, per-currency admission control."""
from __future__ import annotations
import copy, json, math, os, re, subprocess
from datetime import datetime, timezone
from pathlib import Path
from decimal import Decimal, ROUND_CEILING
import store as db
import dp_pipeline

REPOSITORY='https://github.com/tuntutun/DealPilot-Backend.git'
class BudgetStop(ValueError):pass

def init():
 with db.connect() as c:
  c.execute('''CREATE TABLE IF NOT EXISTS wf_cost_ledger(
   id TEXT PRIMARY KEY,run_id TEXT,item_id TEXT,stage TEXT,currency TEXT,
   reserved REAL,charged REAL,state TEXT,created_at TEXT,details TEXT)''')

def compatible_code(saved):
 current=dp_pipeline.identity()
 return {k:v['sha256'] for k,v in saved.get('files',{}).items()}=={k:v['sha256'] for k,v in current['files'].items()} and saved.get('adaptations')==current.get('adaptations')

def target():
 path=db.DATA/'dp-target.json'
 if path.exists():return json.loads(path.read_text())
 v=json.loads((db.BASE/'profiles/dp-current-source.json').read_text())
 return {'repository':REPOSITORY,'branch':'test','commit':v['commit'],'app_version':v.get('app_version'),
         'checked_at':v.get('verified_at'),'verification':'bundled_reference'}

def refresh_target():
 try:
  r=subprocess.run(['git','ls-remote',REPOSITORY,'refs/heads/test'],capture_output=True,text=True,timeout=25,
                   env={**os.environ,'GIT_TERMINAL_PROMPT':'0'},
                   cwd=(db.BASE.parent/'DealPilot-BaXianAPP-Backend') if (db.BASE.parent/'DealPilot-BaXianAPP-Backend'/'.git').exists() else db.BASE)
  sha=r.stdout.split()[0] if r.returncode==0 and r.stdout.strip() else ''
  if not re.fullmatch('[a-f0-9]{40}',sha):raise ValueError()
 except (OSError,subprocess.TimeoutExpired,ValueError):
  raise ValueError('暂时无法核对 GitHub test；保留上次核对记录，不会将缓存标为最新') from None
 old=target()
 v={'repository':REPOSITORY,'branch':'test','commit':sha,'checked_at':db.now(),'verification':'git_ls_remote',
    'app_version':old.get('app_version') if old.get('commit')==sha else None}
 tmp=db.DATA/'dp-target.tmp';tmp.write_text(db.dumps(v));tmp.replace(db.DATA/'dp-target.json')
 return v

def source_version(provenance):
 commit=provenance.get('dp_commit')
 if commit and not re.fullmatch('[a-fA-F0-9]{40}',str(commit)):raise ValueError('dp_commit 应为完整的 40 位 Git 提交号；不确定时留空')
 return {'commit':commit.lower() if commit else None,'app_version':provenance.get('app_version') or None,
         'basis':provenance.get('verification') or provenance.get('kind','unknown')}

def versions(snap,mode):
 runtime=dp_pipeline.identity();t=target();warnings=[]
 if runtime['backend_commit']!=t.get('commit'):
  warnings.append('平台执行代码与目标 test 提交不同；本轮按已记录版本执行。')
 try:age=(datetime.now(timezone.utc)-datetime.fromisoformat(t['checked_at'].replace('Z','+00:00')).replace(tzinfo=timezone.utc)).total_seconds()
 except (ValueError,KeyError,TypeError):age=1e9
 if age>86400 or t.get('verification')!='git_ls_remote':warnings.append('目标 test 不是最近 24 小时在线核对的结果，请点击核对 GitHub test。')
 sources=[]
 for m in snap['dataset']['members']:
  s=m['sample'];v=source_version(s.get('provenance',{}))
  sources.append({'sample_id':s['id'],'title':s['title'],'known_hash':s['known_hash'],**v})
 unknown=sum(not s['commit'] for s in sources);different=sum(bool(s['commit']) and s['commit']!=t.get('commit') for s in sources)
 if unknown:warnings.append(f'{unknown} 条已知条件没有记录 DP 提交号，来源版本未知。')
 if different:warnings.append(f'{different} 条已知条件与目标 test 提交不同；PR #92 等读取变化不会自动补入旧条件。')
 return {'execution':runtime,'execution_used':mode in ('prompt','full'),'target':t,'known_sources':sources,'warnings':warnings}

def finite(v):return type(v) in (int,float) and math.isfinite(v)
def amount(v):return float(Decimal(str(v)).quantize(Decimal('.00000001'),rounding=ROUND_CEILING))
def options(m):return json.loads(m['options']) if isinstance(m['options'],str) else m['options']

def price_for(m,overrides):
 o=options(m);p=overrides.get(m['id'],{})
 if not isinstance(p,dict):raise ValueError('价格配置格式错误')
 return {k:p.get(k,o.get(k,'CNY' if k=='currency' else None)) for k in ('input_price','output_price','currency')}

def price_valid(p):return p['currency'] in ('CNY','USD') and all(finite(p[k]) and p[k]>0 for k in ('input_price','output_price'))

def bound(m,messages,schema,p,extra_bytes=0):
 # Text-only requests: UTF-8 bytes deliberately overestimate typical token counts.
 # Extra framing/schema margin is charged at the same rate, cache discounts ignored.
 from models import request_payload
 payload=request_payload(m,messages,schema)
 output_tokens=options(m).get('max_tokens',4096)
 if type(output_tokens)!=int or not 0<output_tokens<=1000000:raise ValueError('模型输出 token 上限无效')
 input_tokens=len(db.dumps(payload).encode('utf-8'))+2048+extra_bytes
 return {'input_token_allowance':input_tokens,'output_token_limit':output_tokens,
         'amount':amount((Decimal(input_tokens)*Decimal(str(p['input_price']))+Decimal(output_tokens)*Decimal(str(p['output_price'])))/1000000),
         'currency':p['currency']}

def plan(snap,mode,p,judge_schema):
 overrides=p.get('prices') or {}
 if not isinstance(overrides,dict):raise ValueError('价格配置格式错误')
 ms=([snap['version']['model']] if mode in ('prompt','full') else [])+[snap['rubric']['model']]
 prices={m['id']:price_for(m,overrides) for m in ms};errors=[]
 for m in ms:
  if not price_valid(prices[m['id']]):errors.append(m['name']+'：请填写有效币种及大于 0 的输入、输出单价（每百万 token）')
 from full_pipeline import max_read_calls
 reading_calls=sum(max_read_calls(m['sample']['full_source']) for m in snap['dataset']['members']) if mode=='full' else 0
 calls=len(snap['dataset']['members'])*(2 if mode in ('prompt','full') else 1)+reading_calls
 totals={};items=[]
 if not errors:
  from dp_runtime import output
  for member in snap['dataset']['members']:
   s=member['sample'];extra=0
   upstream_extra=0
   if mode=='full':
    import full_pipeline
    m=snap['version']['model'];source=s['full_source'];output_limit=options(m).get('max_tokens',4096)
    for e in source['evidence']:
     request=full_pipeline.reading_request(source,e,[]);schema=full_pipeline.roles.schema_for('page_info',request['subtask'])
     # Unknown OCR text and possible repair payload are bounded conservatively
     # for preview. Each real request is independently admitted before sending.
     for _ in range(2 if e['stage']=='offer' else 1):
      b=bound(m,full_pipeline.messages(request,e),schema,prices[m['id']],131072+output_limit*16)
      items.append({'sample_id':s['id'],'stage':'doubao_read',**b})
    upstream_extra=len(source['evidence'])*(131072+output_limit*16)
   if mode in ('prompt','full'):
    v=snap['version'];m=v['model'];b=bound(m,[{'role':'system','content':v['prompt']},{'role':'user','content':db.dumps(s['known_input'])}],output.SCHEMA,prices[m['id']],upstream_extra)
    items.append({'sample_id':s['id'],'stage':'doubao',**b});extra=options(m).get('max_tokens',4096)*16+upstream_extra
    reply={}
   else:reply=snap['history'][s['id']]['reply']
   packet=judge_packet(s,member['annotation'],snap['rubric'],reply)
   m=snap['rubric']['model'];b=bound(m,[{'role':'system','content':snap['rubric']['prompt']},{'role':'user','content':db.dumps(packet)}],judge_schema,prices[m['id']],extra)
   items.append({'sample_id':s['id'],'stage':'judge',**b})
  for item in items:totals[item['currency']]=amount(totals.get(item['currency'],0)+item['amount'])
 budget=p.get('budget') or {};limits=budget.get('limits',{}) if isinstance(budget,dict) else {}
 if not isinstance(limits,dict):raise ValueError('费用限额格式错误')
 currencies=sorted({x['currency'] for x in prices.values() if x['currency'] in ('CNY','USD')})
 max_calls=budget.get('max_calls',calls) if isinstance(budget,dict) else calls
 if type(max_calls)!=int or not 1<=max_calls<=max(calls,1):errors.append('调用上限应为 1 到预计总调用次数之间的整数')
 for cur in currencies:
  if not finite(limits.get(cur)) or limits[cur]<=0:errors.append(f'请填写大于 0 的 {cur} 实验费用上限')
 policy={'limits':{k:limits.get(k) for k in currencies},'max_calls':max_calls,'prices':prices,'method':'utf8_bytes_plus_2048; candidate_reply_16_bytes_per_output_token', 'version':1}
 provenance=versions(snap,mode)
 if mode=='full':
  provenance['full_execution']=snap['full_identity']
  provenance['warnings']=[w for w in provenance['warnings'] if '条已知条件' not in w]
  provenance['warnings'].append('本轮从已选截图重新识别；没有手机无障碍树和 ML Kit 回退，未显示或未展开的内容不会补造。')
 result={'sample_count':len(snap['dataset']['members']),'planned_calls':calls,'stage_calls':{'doubao_read':reading_calls,'doubao':len(snap['dataset']['members']) if mode in ('prompt','full') else 0,'judge':len(snap['dataset']['members'])},
         'estimated_upper':totals,'call_estimates':items,'budget':policy,'errors':errors,'versions':provenance,
         'partial_expected':max_calls<calls or any(finite(limits.get(k)) and limits[k]<v for k,v in totals.items())}
 result['quote_hash']=db.digest({'preview':result,'mode':mode,'dataset':snap['dataset']['hash'],'rubric':snap['rubric']['hash'],'core':(snap.get('version') or {}).get('hash'),'history':snap['history'],'baseline':snap.get('baseline_run_id'),'full_identity':snap.get('full_identity')})
 return result

def judge_packet(s,a,rubric,reply):
 return {'known_input':s['known_input'],'reply':reply,'human_standard':{'expectations':a['expectations'],'forbidden':a['forbidden']},'criteria':rubric['criteria']}

def ledger_summary(rid):
 rows=db.rows('SELECT * FROM wf_cost_ledger WHERE run_id=?',(rid,));totals={};actual={};uncertain={}
 for r in rows:
  cur=r['currency'];totals[cur]=amount(totals.get(cur,0)+(r['charged'] if r['charged'] is not None else r['reserved']))
  if r['charged'] is not None:actual[cur]=amount(actual.get(cur,0)+r['charged'])
  else:uncertain[cur]=amount(uncertain.get(cur,0)+r['reserved'])
 return {'calls':len(rows),'occupied':totals,'reported_cost':actual,'unsettled_reserve':uncertain,'entries':rows}

def reserve(item,snap,m,msg,schema,stage):
 policy=snap.get('cost_control')
 if not policy:raise BudgetStop('旧实验未设置费用上限；请重新发起带预算的实验')
 p=policy['prices'][m['id']];b=bound(m,msg,schema,p);cur=b['currency'];rid=item['run_id'];reason=''
 with db.connect() as c:
  c.execute('BEGIN IMMEDIATE')
  state=c.execute('SELECT state FROM wf_runs WHERE id=?',(rid,)).fetchone()['state']
  if state!='running':raise BudgetStop('实验已停止；未继续调用')
  rows=c.execute('SELECT * FROM wf_cost_ledger WHERE run_id=?',(rid,)).fetchall()
  used=sum(Decimal(str(r['charged'] if r['charged'] is not None else r['reserved'])) for r in rows if r['currency']==cur)
  if len(rows)>=policy['max_calls']:reason='已达到本次实验的调用次数上限'
  elif used+Decimal(str(b['amount']))>Decimal(str(policy['limits'][cur])):reason=f'{cur} 剩余额度不足以预留下一次 {stage} 调用，已停止后续调用'
  if reason:c.execute("UPDATE wf_runs SET state='budget_exhausted',updated_at=? WHERE id=?",(db.now(),rid))
  else:
   lid=db.ident('COST');c.execute('INSERT INTO wf_cost_ledger VALUES(?,?,?,?,?,?,?,?,?,?)',(lid,rid,item['id'],stage,cur,b['amount'],None,'reserved',db.now(),db.dumps(b)))
 if reason:raise BudgetStop(reason)
 return lid

def settle(lid,meta,price):
 row=db.one('SELECT * FROM wf_cost_ledger WHERE id=?',(lid,));usage=meta.get('usage') or {};actual=None
 if all(type(usage.get(k)) is int and usage[k]>=0 for k in ('prompt_tokens','completion_tokens')):
  actual=amount((Decimal(usage['prompt_tokens'])*Decimal(str(price['input_price']))+Decimal(usage['completion_tokens'])*Decimal(str(price['output_price'])))/1000000)
 db.execute('UPDATE wf_cost_ledger SET charged=?,state=? WHERE id=?',(actual,'settled' if actual is not None else 'usage_unknown',lid))
 if actual is not None and actual>row['reserved']:
  db.execute("UPDATE wf_runs SET state='budget_exhausted',updated_at=? WHERE id=?",(db.now(),row['run_id']))
  return '供应商返回用量超过本次预留估算，已停止后续调用；请核对单价和账单'
 return None
