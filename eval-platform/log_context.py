"""Extract business context from saved DP tasks, without creating golden answers."""
import copy,json,sqlite3
from pathlib import Path
import store as db

KEY='_eval_log_context'

def text(value):return value.strip() if isinstance(value,str) else ''
def pick(value,keys):
    return {k:copy.deepcopy(value[k]) for k in keys if isinstance(value,dict) and value.get(k) is not None}

def extract(task,source):
    if not isinstance(task,dict) or not isinstance(task.get('id'),str):raise ValueError('任务日志缺少有效任务编号')
    inputs=task.get('input') or {};context=task.get('context') or {}
    if not isinstance(inputs,dict) or not isinstance(context,dict):raise ValueError('任务 input/context 应为对象')
    question=text(inputs.get('text'));requirements=text(inputs.get('requirements'))
    messages=[]
    conversation=task.get('conversation') or {}
    if not isinstance(conversation,dict):raise ValueError('任务 conversation 应为对象')
    for i,m in enumerate(conversation.get('messages') or []):
        if not isinstance(m,dict) or m.get('role')!='user':continue
        # Do not borrow messages from another task in a shared conversation.
        if m.get('task_id')!=task.get('id'):continue
        content=text(m.get('content'))
        if content:messages.append({'text':content,'field':f'conversation.messages[{i}].content',
                                   'at':m.get('created_at') or m.get('timestamp') or 'unknown'})
    request=question+('\n补充要求：'+requirements if requirements else '')
    result=task.get('result') or {}
    if not isinstance(result,dict):raise ValueError('任务 result 应为对象')
    reports=context.get('platform_reports') or result.get('platform_reports') or {}
    if not isinstance(reports,dict):raise ValueError('任务平台报告应为对象')
    platforms=[]
    for side,report in reports.items():
        if side not in ('source','target') or not isinstance(report,dict):continue
        detail=report.get('detail_facts') or {};cart=report.get('cart') or {}
        fields=('title','shop','spec','quantity','selected','row_evidence','details_missing')
        items=[pick(r,fields) for r in cart.get('selected_items') or [] if isinstance(r,dict)]
        # These are logged observations, not user declarations or correct answers.
        platforms.append({'side':side,'platform':report.get('platform') or 'unknown',
            'product':pick(detail,('title','shop','visible_attributes')) or pick(report,('title',)),
            'selection':pick(report.get('add_evidence') or {},('spec','quantity','selection_frame_ref','receipt_frame_ref','receipt_source')),
            'cart_items':items,'cart_frame_ref':report.get('cart_frame_ref'),
            'selection_scope':pick(cart,('quote_scope','selected_count','expected_quantity','user_handoff')),
            'source_field':'context.platform_reports.'+side,
            'provenance':'logged_observation_not_gold'})
    missing=[]
    if not question:missing.append('日志未保存原始用户问题')
    if not platforms:missing.append('日志未保存商品与平台报告')
    for row in platforms:
        if not row['cart_items'] and not row['selection']:
            missing.append(row['platform']+'：未保存可还原的商品选择明细')
    return {'version':1,'task_id':task.get('id'),'source':source,
            'task_sha256':db.digest(task),'task_updated_at':task.get('updated_at') or 'unknown',
            'question':question,'question_field':'input.text','request_text':request,
            'declared_input':pick(inputs,('text','url','requirements','quantity','source_platform')),
            'user_messages':messages,'platforms':platforms,'missing':missing,
            'conflicts':[], 'note':'商品与选择信息为原日志观测，不自动作为人工正确答案；后续消息未自动拼入初始问题。'}

def archive_tasks(cases):
    wanted={c['task_id'] for c in cases};found={};errors=[]
    def add(task,source):
        if not isinstance(task,dict) or task.get('id') not in wanted:return
        found.setdefault(task['id'],[]).append(extract(task,source))
    for path in sorted((db.ARCHIVE/'cases').glob('**/task.json')):
        if not path.resolve().is_relative_to(db.ARCHIVE):continue
        try:add(json.loads(path.read_text()),str(path.relative_to(db.ARCHIVE)))
        except (ValueError,OSError,TypeError):errors.append('无法读取任务日志：'+path.name)
    # Follow only known local log-database roots, in read-only mode. Never open
    # arbitrary paths or inspect credential/config tables from uploaded metadata.
    paths=set((db.ARCHIVE/'imports').glob('**/database/tasks.sqlite3'))
    legacy=(db.BASE.parent/'product-ui-validation').resolve()
    for c in cases:
        raw=(c.get('historical') or {}).get('source')
        if isinstance(raw,str):
            path=Path(raw).resolve()
            if path.name=='tasks.sqlite3' and path.is_relative_to(legacy) and path.is_file():paths.add(path)
    for path in sorted(paths):
        try:
            with sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True) as con:
                for tid in wanted:
                    row=con.execute('SELECT data_json FROM tasks WHERE id=?',(tid,)).fetchone()
                    if row:add(json.loads(row[0]),str(path)+':tasks/'+tid)
        except (sqlite3.Error,ValueError,OSError,TypeError):errors.append('无法读取日志数据库：'+path.name)
    resolved={}
    for tid,versions in found.items():
        versions.sort(key=lambda x:str(x['task_updated_at']),reverse=True)
        chosen=versions[0]
        questions={v['question'] for v in versions if v['question']}
        if len(questions)>1:
            chosen['conflicts'].append('同一任务的不同日志版本中，原始问题不一致；请核对版本')
            chosen['request_text']=''
        resolved[tid]=chosen
    return resolved,errors

def backfill(ids=None):
    rows=[db.case(r) for r in db.rows('SELECT * FROM cases') if not ids or r['id'] in ids]
    found,errors=archive_tasks(rows);summary={'updated':0,'questions_filled':0,'preserved':0,'missing':0,'conflicts':0,'errors':errors}
    for c in rows:
        ctx=found.get(c['task_id'])
        if not ctx:summary['missing']+=1;continue
        if c['status']=='approved':summary['preserved']+=1;continue
        history=copy.deepcopy(c['historical']);history[KEY]=ctx
        request=c['user_request'];filled=False
        if not request.strip() and ctx['request_text']:
            request=ctx['request_text'];filled=True
        summary['conflicts']+=bool(ctx['conflicts'])
        if history==c['historical'] and request==c['user_request']:continue
        n=db.execute("UPDATE cases SET historical=?,user_request=?,revision=revision+1,updated_at=? WHERE id=? AND revision=? AND status='draft'",
                     (db.dumps(history),request,db.now(),c['id'],c['revision']))
        if n:
            summary['updated']+=1;summary['questions_filled']+=filled
            db.audit('case.context_import',c['id'],{'source':ctx['source'],'task_sha256':ctx['task_sha256'],'question_filled':filled})
        else:summary['preserved']+=1
    return summary

def model_input(c):
    # Do not feed downstream cart/OCR/model observations into screenshot reading.
    # Keep only original declared inputs, frozen with the case version.
    ctx=c.get('business_context') or (c.get('historical') or {}).get(KEY) or {}
    if ctx.get('conflicts'):return {}
    return pick(ctx.get('declared_input') or {},('url','requirements','quantity','source_platform'))
