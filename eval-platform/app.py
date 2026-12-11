from __future__ import annotations
import io,json,os,secrets,zipfile,sqlite3,fcntl
from pathlib import Path
from contextlib import asynccontextmanager
from urllib.parse import urlsplit,quote
from fastapi import FastAPI,Request,HTTPException
from fastapi.responses import FileResponse,JSONResponse,Response,RedirectResponse,HTMLResponse
from fastapi.staticfiles import StaticFiles
import store as db,cases,jobs,models,dp_profile,dp_pipeline,workflow,standards_excel,auth,phone_cases

CSRF=secrets.token_urlsafe(32);WEB=db.BASE/'web';MAX_BODY=105*1024*1024
@asynccontextmanager
async def lifespan(app):
    auth.check_config();db.DATA.mkdir(parents=True,exist_ok=True)
    lock=(db.DATA/'server.lock').open('a')
    try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:raise RuntimeError('同一资料库已有平台实例运行')
    db.init();workflow.init();models.seed_managed();db.execute("UPDATE runs SET state='interrupted',error='旧入口不具备预算控制，请到测试与实验重新发起' WHERE state='queued'");worker=jobs.start();workflow_worker=workflow.start();phone_cases.STOP.clear()
    phone_worker=phone_cases.start() if phone_cases.enabled() else None
    try:yield
    finally:
        phone_cases.STOP.set()
        workflow.STOP.set();workflow.WAKE.set();workflow_worker.join(timeout=1);jobs.STOP.set();jobs.WAKE.set();worker.join(timeout=1);fcntl.flock(lock,fcntl.LOCK_UN);lock.close()
app=FastAPI(title='DealPilot Local Evaluation',docs_url=None,redoc_url=None,openapi_url=None,lifespan=lifespan)

@app.middleware('http')
async def boundary(request:Request,call_next):
    host=request.headers.get('host','');path=request.url.path
    if auth.enabled():
        # Server mode: only the configured public address (nginx passes Host through); /healthz for local probes.
        if host!=auth.public_host() and path!='/healthz':return JSONResponse({'error':'访问地址无效'},403)
        if path!='/healthz' and not path.startswith('/auth/'):
            user=auth.current_user(request.cookies)
            if not user:
                if path.startswith('/api/') or request.method not in ('GET','HEAD'):return JSONResponse({'error':'请先用飞书登录','login':'/auth/login'},401)
                return RedirectResponse('/auth/login?next='+quote(path),302)
            request.state.user=user
    elif host.split(':')[0] not in ('127.0.0.1','localhost','testserver'):return JSONResponse({'error':'仅允许本机访问'},403)
    origin=request.headers.get('origin')
    if origin and (urlsplit(origin).netloc!=request.headers.get('host') or urlsplit(origin).scheme not in ('http','https')):return JSONResponse({'error':'跨站请求已拒绝'},403)
    if request.method not in ('GET','HEAD','OPTIONS'):
        if request.headers.get('x-csrf-token')!=CSRF:return JSONResponse({'error':'页面会话已过期，请刷新'},403)
        try:length=int(request.headers.get('content-length','0'))
        except ValueError:return JSONResponse({'error':'请求长度无效'},400)
        if length>MAX_BODY:return JSONResponse({'error':'单次上传最多 100 MB'},413)
    response=await call_next(request)
    response.headers.update({'X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer','X-Frame-Options':'DENY','Cache-Control':'no-store','Content-Security-Policy':"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; connect-src 'self'; frame-ancestors 'none'"})
    return response

@app.get('/healthz')
def healthz():return {'ok':True,'auth':'feishu' if auth.enabled() else 'local'}

def _cookie(r,name,value,age,path):r.set_cookie(name,value,max_age=age,httponly=True,secure=True,samesite='lax',path=path)
@app.get('/auth/login')
def auth_login(request:Request):
    if not auth.enabled():return RedirectResponse('/',302)
    url,state=auth.login_redirect(request.query_params.get('next'))
    r=RedirectResponse(url,302);_cookie(r,auth.STATE_COOKIE,state,auth.STATE_SECONDS,'/auth');return r
@app.get(auth.CALLBACK)
def auth_callback(request:Request):
    if not auth.enabled():return RedirectResponse('/',302)
    q=request.query_params
    try:user,nxt=auth.finish_login(q.get('code'),q.get('state'),request.cookies.get(auth.STATE_COOKIE))
    except auth.LoginError as e:return HTMLResponse(auth.page('飞书登录失败',str(e)),403)
    value,age=auth.session_cookie(user);db.audit('auth.login',user['open_id'],{'name':user['name']})
    r=RedirectResponse(nxt,302);_cookie(r,auth.SESSION_COOKIE,value,age,'/');r.delete_cookie(auth.STATE_COOKIE,path='/auth');return r
@app.get('/auth/logout')
def auth_logout():
    r=HTMLResponse(auth.page('已退出登录','如需继续使用，请重新用飞书登录。',('/auth/login','用飞书登录')));r.delete_cookie(auth.SESSION_COOKIE,path='/');return r

@app.exception_handler(zipfile.BadZipFile)
@app.exception_handler(ValueError)
async def bad(request,exc):return JSONResponse({'error':str(exc)},400)
@app.exception_handler(HTTPException)
async def http_error(request,exc):return JSONResponse({'error':str(exc.detail)},exc.status_code)

@app.get('/api/workflow/standards/template')
def standards_template():
    return FileResponse(WEB/'templates'/'评分标准模板.xlsx',filename='评分标准模板.xlsx')

async def read_standards_file(request):
    form=await request.form(max_files=1,max_fields=1,max_part_size=standards_excel.MAX_FILE)
    f=form.get('file')
    if not hasattr(f,'read'):raise ValueError('请选择 Excel 文件')
    return form,await f.read(standards_excel.MAX_FILE+1),f.filename or ''

@app.post('/api/workflow/standards/preview')
async def standards_preview(request:Request):
    _,data,name=await read_standards_file(request)
    return standards_excel.preview(data,name)

@app.post('/api/workflow/standards/import')
async def standards_import(request:Request):
    form,data,name=await read_standards_file(request)
    return standards_excel.commit(data,name,json.loads(form.get('metadata','{}')))

@app.get('/api/bootstrap')
def bootstrap(request:Request):
    user=getattr(request.state,'user',None)
    counts={x['status']:x['n'] for x in db.rows('SELECT status,count(*) n FROM cases GROUP BY status')}
    return {'dp_profile':dp_profile.public(),'csrf':CSRF,'version':'0.1.0-local','archive':str(db.SCOPE),'data':str(db.DATA),'counts':counts,'models':[models.public_model(x) for x in db.rows('SELECT * FROM models')],'default_prompt':models.DEFAULT_PROMPT,'reading_prompt':models.READING_PROMPT,'privacy':('服务器部署；飞书企业账号登录' if auth.enabled() else '本机访问')+'；无手机自动同步；模型调用需配置并确认图片发送目的地','auth':'feishu' if auth.enabled() else 'local','user':user['name'] if user else None,'keys_from_env':models.keys_from_env(),'managed_models':models.managed(),'phone_sync':phone_cases.enabled(),'key_envs':models.key_env_names(),'scope':'三个入口：完整链路截图回放、模型 / Prompt 回归、历史版本复评。Judge 只依据同轮文字条件评分，不重新读图。'}
@app.get('/api/cases')
def list_cases():
    return [{**{k:v for k,v in c.items() if k not in ('evidence','reference','recorded','historical')},'images':len(c['evidence']),'selected_images':sum(bool(e.get('included',True)) for e in c['evidence']),'stages':sorted({e['stage'] for e in c['evidence'] if e.get('included',True)}),'has_recorded':bool(c['recorded'])} for c in [db.case(x) for x in db.rows('SELECT * FROM cases ORDER BY updated_at DESC')]]

@app.get('/api/dp-pipeline')
def pipeline_status():return dp_pipeline.status()
@app.get('/api/cases/{cid}')
def get_case(cid:str):return cases.get(cid)
@app.post('/api/import/archive')
def archive_import():return cases.import_archive()
@app.post('/api/import/phone')
def phone_import():
    if not phone_cases.enabled():raise HTTPException(404,'未开启真机任务同步')
    return phone_cases.import_phone()
@app.post('/api/import/upload')
async def upload(request:Request):
    form=await request.form(max_files=45,max_fields=20,max_part_size=MAX_BODY)
    files=[];total=0
    for f in form.getlist('files'):
        if not hasattr(f,'read'):continue
        data=await f.read(100*1024*1024+1);total+=len(data)
        if total>100*1024*1024:raise ValueError('上传包总计不能超过 100 MB')
        files.append((f.filename,data))
    metadata=json.loads(form.get('metadata','{}'))
    return {'id':cases.upload(files,metadata)}
@app.post('/api/cases/{cid}/save')
async def save_case(cid:str,request:Request):return cases.update(cid,await request.json())
@app.post('/api/cases/{cid}/approve')
async def approve_case(cid:str,request:Request):return cases.update(cid,await request.json(),True)
@app.get('/api/cases/{cid}/images/{eid}')
def image(cid:str,eid:str):
    c=cases.get(cid);e=next((e for e in c['evidence'] if e['id']==eid),None)
    if not e:raise HTTPException(404,'图片不存在')
    path=(db.ARCHIVE/e['path']).resolve()
    if not path.is_relative_to(db.ARCHIVE) or not path.is_file():raise ValueError('原图缺失或越界')
    data=path.read_bytes()
    if db.sha(data)!=e['sha256']:raise ValueError('原图校验失败')
    return Response(data,media_type=cases.image_info(data))
@app.get('/api/datasets')
def datasets():
    return [{'id':d['id'],'name':d['name'],'created_at':d['created_at'],'cases':len(json.loads(d['manifest'])['cases']),'hash':json.loads(d['manifest'])['manifest_sha256']} for d in db.rows('SELECT * FROM datasets ORDER BY created_at DESC')]
@app.post('/api/datasets')
async def create_dataset(request:Request):
    p=await request.json();return {'id':cases.freeze_dataset(p.get('case_ids'),p.get('name'))}
@app.post('/api/models')
async def save_model(request:Request):
    if models.managed():raise HTTPException(403,'服务器部署的模型连接由服务器配置管理，页面不能修改')
    p=await request.json();role=p.get('role')
    if role not in ('candidate','judge'):raise ValueError('模型角色无效')
    endpoint=models.endpoint_valid(str(p.get('endpoint','')).strip());name=str(p.get('name','')).strip();model=str(p.get('model','')).strip()
    if not name or not model or len(model)>160:raise ValueError('请输入连接名称和模型 ID')
    mid=p.get('id') or db.ident('MODEL');old=db.one('SELECT * FROM models WHERE id=?',(mid,));key=str(p.get('api_key','')).strip()
    if key.startswith('env:'):secret=models.env_ref(key)
    elif key and models.keys_from_env():raise ValueError('服务器部署不保存密钥明文；请填写 env:EVAL_KEY_名称，密钥由服务器环境变量提供')
    else:secret=db.encode(key) if key else (old['secret'] if old else '')
    if not secret:raise ValueError('首次保存需要填写 API 密钥')
    o=p.get('options',{});opts={'allow_images':bool(o.get('allow_images')),'json_mode':o.get('json_mode','strict'),'timeout':int(o.get('timeout',90)),'max_tokens':int(o.get('max_tokens',4096)),'temperature':o.get('temperature'),'token_field':o.get('token_field','max_tokens'),'input_price':o.get('input_price'),'output_price':o.get('output_price'),'currency':o.get('currency','CNY')}
    if opts['token_field'] not in ('max_tokens','max_completion_tokens') or opts['currency'] not in ('CNY','USD') or opts['json_mode'] not in ('strict','json') or not 10<=opts['timeout']<=180 or not 256<=opts['max_tokens']<=16000:raise ValueError('输出格式、超时或 token 上限无效')
    if opts['temperature'] is not None and not 0<=float(opts['temperature'])<=2:raise ValueError('温度应在 0～2 或留空')
    for k in ('input_price','output_price'):
        if opts[k] is not None and (not isinstance(opts[k],(int,float)) or opts[k]<0):raise ValueError('价格应为非负数字或留空')
    db.execute('INSERT INTO models VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET role=excluded.role,name=excluded.name,endpoint=excluded.endpoint,model=excluded.model,secret=excluded.secret,options=excluded.options,updated_at=excluded.updated_at',(mid,role,name,endpoint,model,secret,db.dumps(opts),db.now()))
    db.audit('model.save',mid,{'role':role,'model':model});return models.public_model(db.one('SELECT * FROM models WHERE id=?',(mid,)))
@app.post('/api/models/{mid}/test')
def test_model(mid:str):
    m=jobs.model_by_id(mid);opts=json.loads(m['options']);opts['max_tokens']=1024;m['options']=opts
    _,meta=models.call(m,[{'role':'user','content':'Reply with OK.'}]);return {'ok':True,'call':meta,'note':'仅验证文字连接；视觉和结构化响应将在正式运行中校验'}
@app.post('/api/runs')
async def create_run(request:Request):
    raise ValueError('旧运行入口已停用；请在测试与实验中预览费用、设置预算后发起实验')
@app.get('/api/runs')
def runs():return [{**x,'accepted':bool(x['accepted'])} for x in db.rows('SELECT id,name,dataset_id,state,progress,total,error,created_at,updated_at,accepted FROM runs ORDER BY created_at DESC')]
@app.get('/api/runs/{rid}')
def run(rid:str):return jobs.run_detail(rid)
@app.post('/api/runs/{rid}/cancel')
def cancel(rid:str):
    db.execute("UPDATE runs SET state=CASE WHEN state='queued' THEN 'cancelled' ELSE 'cancelling' END,updated_at=? WHERE id=? AND state IN ('queued','running')",(db.now(),rid));db.execute("UPDATE items SET state='cancelled' WHERE run_id=? AND state='queued' AND EXISTS(SELECT 1 FROM runs WHERE id=? AND state='cancelled')",(rid,rid));db.audit('run.cancel',rid);return {'ok':True}
@app.post('/api/runs/{rid}/accept')
async def accept(rid:str,request:Request):
    p=await request.json()
    if not p.get('confirmed') or not str(p.get('reviewer','')).strip():raise ValueError('请填写复核人并确认逐案检查')
    with db.connect() as con:
        con.execute('BEGIN IMMEDIATE')
        r=jobs.run_detail(rid)
        if r['acceptance_blockers']:raise ValueError('；'.join(r['acceptance_blockers']))
        record={'reviewer':p['reviewer'],'note':p.get('note',''),'at':db.now(),'run_id':rid,'manifest_sha256':r['snapshot']['manifest']['manifest_sha256'],'kind':'development_acceptance'}
        con.execute('UPDATE runs SET accepted=? WHERE id=?',(db.dumps(record),rid))
    db.audit('run.accept',rid,record);return record

@app.get('/api/runs/{rid}/export')
def export(rid:str):
    return Response(db.dumps(jobs.run_detail(rid)),media_type='application/json',headers={'Content-Disposition':f'attachment; filename="{rid}.json"'})
@app.get('/api/issues')
def issues():return db.rows('SELECT i.*,c.title FROM issues i JOIN cases c ON i.case_id=c.id ORDER BY i.updated_at DESC')
@app.post('/api/issues/{iid}/review')
async def review_issue(iid:str,request:Request):
    p=await request.json();status=p.get('status')
    if status not in ('open','confirmed','judge_error','resolved'):raise ValueError('问题状态无效')
    if not p.get('note') or not p.get('reviewer'):raise ValueError('请填写复核人和依据')
    if status=='resolved':
        issue=db.one('SELECT * FROM issues WHERE id=?',(iid,));rid=p.get('verified_run_id');r=jobs.run_detail(rid)
        if not issue or not r['accepted'] or r['acceptance_blockers'] or not any(i['case_id']==issue['case_id'] and i['arm'] in ('candidate','recorded') and i['report'].get('assessment')=='pass' for i in r['items']):raise ValueError('关闭问题需关联同案例通过且已人工验收的新运行')
    db.execute('UPDATE issues SET status=?,review=?,updated_at=? WHERE id=?',(status,db.dumps(p),db.now(),iid));db.audit('issue.review',iid,p);return {'ok':True}
@app.post('/api/backups')
def backup():
    bid=db.ident('BACKUP');dest=db.DATA/'backups'/(bid+'.sqlite3')
    with db.connect() as source,sqlite3.connect(dest) as target:source.backup(target)
    os.chmod(dest,0o600)
    with sqlite3.connect(dest) as c:
        integrity=c.execute('PRAGMA integrity_check').fetchone()[0];count=c.execute('SELECT count(*) FROM cases').fetchone()[0]
    if integrity!='ok':raise ValueError('备份完整性校验失败')
    record={'id':bid,'path':str(dest),'cases':count,'sha256':db.sha(dest.read_bytes()),'integrity':integrity,'created_at':db.now(),'scope':'数据库备份，原图与 secrets.key 须随完整资料库单独保全'}
    (dest.with_suffix('.json')).write_text(db.dumps(record));db.audit('backup.create',bid,record);return record
@app.get('/api/backups')
def backups():return [json.loads(p.read_text()) for p in sorted((db.DATA/'backups').glob('*.json'),reverse=True)]
@app.get('/api/upload-template')
def template():
    return Response(db.dumps({'task_id':'你的原始任务编号','source_id':'unknown','captured_at':'unknown','platform':'京东','title':'示例任务说明','user_request':'请核实当前实付和优惠条件','evidence':[{'file':'offer.png','stage':'offer'},{'file':'checkout.png','stage':'checkout'}]}),media_type='application/json',headers={'Content-Disposition':'attachment; filename="manifest.json"'})
@app.get('/')
def home():return FileResponse(WEB/'index.html')
app.mount('/static',StaticFiles(directory=WEB),name='static')

@app.post('/api/cases/{cid}/append')
async def append_images(cid:str,request:Request):
    form=await request.form();files=[];total=0
    for f in form.getlist('files'):
        data=await f.read(12*1024*1024+1);total+=len(data)
        if total>100*1024*1024:raise ValueError('图片总计超过 100 MB')
        files.append((f.filename,data))
    return cases.append_evidence(cid,files,form.get('stage'),form.get('revision'))

@app.get('/api/workflow')
def workflow_catalog():return workflow.catalog()
@app.post('/api/workflow/import-logs')
def workflow_import():return workflow.import_logs()
@app.post('/api/workflow/versions/{kind}')
async def workflow_version(kind:str,request:Request):
    if kind not in ('version','rubric'):raise ValueError('版本类型无效')
    return {'id':workflow.save_version(await request.json(),kind)}
@app.get('/api/workflow/cases/{cid}')
def workflow_case(cid:str):return {'annotation':workflow.annotation(cid),'samples':[s for s in workflow.catalog()['samples'] if s['case_id']==cid]}
@app.post('/api/workflow/cases/{cid}')
async def workflow_annotation(cid:str,request:Request):return {'id':workflow.save_annotation(cid,await request.json())}
@app.post('/api/workflow/datasets')
async def workflow_dataset(request:Request):return {'id':workflow.save_dataset(await request.json())}
@app.post('/api/workflow/preflight')
async def workflow_preflight(request:Request):return workflow.preflight(await request.json())
@app.post('/api/workflow/dp-target/refresh')
def workflow_refresh_target():return workflow.controls.refresh_target()

@app.post('/api/workflow/runs')
async def workflow_run_create(request:Request):return {'id':workflow.create_run(await request.json())}
@app.get('/api/workflow/runs/{rid}')
def workflow_run_get(rid:str):return workflow.run_detail(rid)
@app.get('/api/workflow/runs/{rid}/export')
def workflow_run_export(rid:str):return Response(db.dumps(workflow.run_detail(rid)),media_type='application/json',headers={'Content-Disposition':f'attachment; filename="{rid}.json"'})
@app.post('/api/workflow/runs/{rid}/cancel')
def workflow_cancel(rid:str):
    db.execute("UPDATE wf_runs SET state=CASE WHEN state='queued' THEN 'cancelled' ELSE 'cancelling' END WHERE id=? AND state IN ('queued','running')",(rid,))
    db.execute("UPDATE wf_items SET state='cancelled' WHERE run_id=? AND state='queued' AND EXISTS(SELECT 1 FROM wf_runs WHERE id=? AND state='cancelled')",(rid,rid));return {'ok':True}
@app.get('/api/workflow/compare/{new_id}/{old_id}')
def workflow_compare(new_id:str,old_id:str):return workflow.compare(new_id,old_id)
@app.post('/api/workflow/review/{iid}')
async def workflow_review(iid:str,request:Request):
    p=await request.json()
    if not db.one('SELECT id FROM wf_items WHERE id=?',(iid,)):raise ValueError('结果不存在')
    if p.get('status') not in ('pending','model','code','judge','upstream','resolved'):raise ValueError('归因类型无效')
    if not str(p.get('reviewer','')).strip() or not str(p.get('note','')).strip():raise ValueError('请填写复核人和依据')
    if p['status']=='resolved':
        r=workflow.run_detail(p.get('verified_run_id'));old=db.one('SELECT sample_id FROM wf_items WHERE id=?',(iid,))
        if r['state']!='completed' or r['mode']!='prompt' or not any(i['sample_id']==old['sample_id'] and i['result'].get('score',{}).get('total')==100 and not i['result'].get('score',{}).get('critical_failure') for i in r['items']):raise ValueError('关闭需关联同一样本通过的新回归运行')
    p={k:p.get(k,'') for k in ('status','reviewer','note','verified_run_id')};p['at']=db.now()
    db.execute('INSERT INTO wf_reviews VALUES(?,?) ON CONFLICT(item_id) DO UPDATE SET body=excluded.body',(iid,db.dumps(p)));return {'ok':True}
@app.get('/api/workflow/guide')
def workflow_guide():return FileResponse(db.BASE/'本地应用使用说明.md',filename='本地应用使用说明.md')

@app.get('/api/workflow/records/{rid}')
def workflow_record_detail(rid:str):return workflow.record_detail(rid)
@app.post('/api/workflow/records/{rid}/delete')
async def workflow_record_delete(rid:str,request:Request):
    p=await request.json();return workflow.delete_version(rid,p.get('expected_hash'))
