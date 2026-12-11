from __future__ import annotations
import csv,json,io,re,os,zipfile,stat
from pathlib import Path
from decimal import Decimal,InvalidOperation
from PIL import Image
import store as db
import log_context
from evaluation.core import validate_case,validate_candidate
from evaluation.dataset import image_bytes,freeze
from evaluation.judge import PROMPT_SHA256

STAGES={'offer','checkout'}
def blank_ref():return {'price':'','discount':'','included':'unknown','conditions':'','requirements':'','facts':[],'checks':[]}
def image_info(data):
    if len(data)>12*1024*1024:raise ValueError('每张图片最多 12 MB')
    try:
        with Image.open(io.BytesIO(data)) as im:
            if im.format not in ('PNG','JPEG') or im.width*im.height>40000000:raise ValueError('仅支持 4000 万像素以内 PNG/JPEG 原图')
            mime='image/png' if im.format=='PNG' else 'image/jpeg';im.verify()
        return mime
    except (OSError,Image.DecompressionBombError):raise ValueError('图片损坏或格式不支持，请使用 PNG/JPEG 原图') from None

def insert_case(task_id,title,platform,source,captured_at,date_basis,evidence,historical=None,request=''):
    cid=db.ident('CASE');t=db.now()
    with db.connect() as c:
        exists=c.execute('SELECT id FROM cases WHERE task_id=?',(task_id,)).fetchone()
        if exists:return exists['id'],False
        c.execute('INSERT INTO cases VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',(cid,task_id,title,platform,source,captured_at,date_basis,request,db.dumps(evidence),db.dumps(blank_ref()),'{}',db.dumps(historical or {}),'draft',1,'','',t))
    db.audit('case.import',cid,{'task_id':task_id,'images':len(evidence)});return cid,True

def import_archive():
    index=db.SCOPE/'评测图片索引.csv'
    if not index.exists():raise ValueError('资料库图片索引不存在')
    grouped={};errors=[];originals={}
    original_index=db.ARCHIVE/'图片索引.csv'
    if original_index.exists():
        with original_index.open(encoding='utf-8-sig',newline='') as f:originals={r['图片编号']:r for r in csv.DictReader(f)}
    with index.open(encoding='utf-8-sig',newline='') as f:
        for row in csv.DictReader(f):
            try:
                path=(db.SCOPE/row['位置']).resolve()
                if not path.is_relative_to(db.ARCHIVE) or not path.is_file():raise ValueError('文件缺失或不在资料库内')
                data=path.read_bytes()
                if db.sha(data)!=row['SHA256']:raise ValueError('图片校验值不匹配')
                mime=image_info(data);original=originals.get(row['图片编号'],{})
                if row['阶段'] not in ('优惠截图','核价截图'):continue
                grouped.setdefault(row['任务ID'],[]).append({'id':row['图片编号'],'stage':'offer' if row['阶段']=='优惠截图' else 'checkout','path':str(path.relative_to(db.ARCHIVE)),'sha256':row['SHA256'],'original_name':original.get('原文件名') or path.name,'source_id':re.search(r'-(D\d+|H\d+)-',row['图片编号']).group(1) if re.search(r'-(D\d+|H\d+)-',row['图片编号']) else 'unknown','date':row['日期'] if row['日期依据']=='capture_declared' else 'unknown','date_basis':'capture_declared' if row['日期依据']=='capture_declared' else 'unknown','archive_date':row['日期'],'archive_date_basis':row['日期依据'],'task_number':original.get('任务编号','unknown'),'mime':mime,'included':True,'text':''})
            except (ValueError,OSError,KeyError) as e:errors.append({'image':row.get('图片编号'),'error':str(e)})
    imported=[];skipped=[]
    for task,images in grouped.items():
        history={};out=db.SCOPE/'输出建议'/f'{task}.json'
        if out.exists():history=json.loads(out.read_text())
        reports=history.get('platform_reports') or (history.get('result') or {}).get('platform_reports') or {}
        titles=[r.get('title') for r in reports.values() if isinstance(r,dict) and r.get('title')]
        platforms={r.get('platform') for r in reports.values() if isinstance(r,dict) and r.get('platform')}
        cid,new=insert_case(task,(titles[0][:90] if titles else '归档任务 '+task[:8]),' / '.join(sorted(platforms)) or '待确认',' / '.join(sorted({e['source_id'] for e in images})),images[0]['date'],images[0]['date_basis'],images,history)
        (imported if new else skipped).append(cid)
    db.audit('archive.import','archive',{'imported':len(imported),'skipped':len(skipped),'errors':errors})
    context_result=log_context.backfill(imported+skipped)
    return {'imported':imported,'skipped':skipped,'errors':errors,'images':sum(len(v) for v in grouped.values()),'context':context_result}

def upload(files,meta):
    # All entries validated before writing. ZIP manifests can only reference contained files.
    entries={}
    for name,data in files:
        if name.lower().endswith('.zip'):
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                if len(z.infolist())>150 or sum(x.file_size for x in z.infolist())>100*1024*1024:raise ValueError('ZIP 超过 150 项或解压后 100 MB')
                for zi in z.infolist():
                    p=Path(zi.filename)
                    if p.is_absolute() or '..' in p.parts or '\\' in zi.filename or stat.S_ISLNK(zi.external_attr>>16):raise ValueError('ZIP 包含不安全路径或链接')
                    if zi.is_dir() or '__MACOSX' in p.parts or p.name.startswith('.'):continue
                    if zi.file_size>12*1024*1024:raise ValueError('ZIP 单文件超过 12 MB')
                    if zi.filename in entries:raise ValueError('ZIP 存在重复文件名')
                    entries[zi.filename]=z.read(zi)
        else:
            if Path(name).name!=name or name in entries:raise ValueError('文件名无效或重复')
            entries[name]=data
    manifest=json.loads(entries.pop('manifest.json').decode()) if 'manifest.json' in entries else {}
    if not isinstance(manifest,dict):raise ValueError('manifest.json 应为对象')
    metadata={**manifest,**{k:v for k,v in meta.items() if v}}
    known_bundle=json.loads(entries.pop('known.json')) if 'known.json' in entries else None
    if known_bundle is not None:
        if not isinstance(known_bundle,dict) or not isinstance(known_bundle.get('input'),dict) or not isinstance(known_bundle['input'].get('sources'),list) or not isinstance(known_bundle['input'].get('baseline'),dict):raise ValueError('known.json 需包含原始 DP input（sources / baseline）')
        if known_bundle.get('source_type') not in ('real','constructed'):raise ValueError('known.json 需注明 source_type：real 或 constructed')
        if known_bundle['source_type']=='real' and (not known_bundle.get('request_id') or not known_bundle.get('task_id')):raise ValueError('真实日志需注明 request_id 和 task_id')
    task_log=json.loads(entries.pop('task.json')) if 'task.json' in entries else None
    context=log_context.extract(task_log,'上传包 task.json') if task_log is not None else {}
    if task_log is not None and metadata.get('task_id') and metadata['task_id']!=task_log['id']:
        raise ValueError('上传日志与 manifest 的任务编号不一致')
    task=metadata.get('task_id') or (task_log or {}).get('id') or db.ident('TASK')
    if known_bundle is not None:
        import run_controls
        run_controls.source_version(known_bundle)
    if known_bundle is not None and known_bundle.get('task_id') and known_bundle['task_id']!=task:raise ValueError('known.json 与任务编号不一致')
    if len(task)>160:raise ValueError('任务编号过长')
    if db.one('SELECT id FROM cases WHERE task_id=?',(task,)):raise ValueError('该任务已存在，请在案例内补充证据')
    listed={x['file']:x for x in metadata.get('evidence',[]) if isinstance(x,dict) and 'file' in x}
    validated=[]
    for name,data in entries.items():
        if name=='candidate.json':continue
        mime=image_info(data);item=listed.get(name,{})
        stage=item.get('stage',metadata.get('stage','offer'))
        if stage not in STAGES:raise ValueError('图片阶段只支持 offer / checkout')
        validated.append((name,data,mime,stage,item.get('text','')))
    if not validated or len(validated)>40:raise ValueError('每个任务需包含 1～40 张图片')
    source=metadata.get('source_id','unknown');captured=metadata.get('captured_at','unknown')
    candidate=None
    if 'candidate.json' in entries:
        candidate=json.loads(entries['candidate.json'])
        if not isinstance(candidate,dict):raise ValueError('candidate.json 应为对象')
        candidate['case_id']='upload-validation'
        result=validate_candidate({'id':'upload-validation'},candidate)
        if not result['valid']:raise ValueError('历史候选格式有误：'+db.dumps(result['errors']))
    batch=db.ident('IMPORT-'+db.now()[:10].replace('-',''));folder=db.DATA/'uploads'/batch;folder.mkdir()
    evidence=[]
    for i,(name,data,mime,stage,text) in enumerate(validated,1):
        imageid=f'{batch}-IMG-{i:04d}';path=folder/(imageid+('.png' if mime=='image/png' else '.jpg'));path.write_bytes(data)
        evidence.append({'id':imageid,'path':str(path.relative_to(db.ARCHIVE)),'sha256':db.sha(data),'mime':mime,'original_name':name,'stage':stage,'included':True,'source_id':source,'date':captured,'date_basis':'capture_declared' if captured!='unknown' else 'unknown','imported_at':db.now(),'text':str(text)})
    history={}
    if context:
        history={log_context.KEY:context,'platform_reports':(task_log.get('context') or {}).get('platform_reports') or (task_log.get('result') or {}).get('platform_reports') or {}}
    cid,_=insert_case(task,metadata.get('title') or '上传任务 '+task[:12],metadata.get('platform') or '待确认',source,captured,'capture_declared' if captured!='unknown' else 'unknown',evidence,historical=history,request=metadata.get('user_request') or context.get('request_text',''))
    if candidate is not None:
        candidate['case_id']=cid
        db.execute('UPDATE cases SET recorded=? WHERE id=?',(db.dumps(candidate),cid))
    if known_bundle is not None:
        import workflow
        source_type=known_bundle['source_type']
        workflow.save_annotation(cid,{'source_type':source_type,'status':'unannotated'})
        workflow.capture(cid,known_bundle['input'],{'kind':'manual' if source_type=='constructed' else 'original_log','origin':'uploaded_known.json','verification':'user_declared','version_name':known_bundle.get('version_name','上传旧回复 · 版本未知'),'dp_commit':known_bundle.get('dp_commit'),'app_version':known_bundle.get('app_version')},known_bundle.get('reply'),known_bundle.get('trace'),known_bundle.get('request_id'))
        (folder/'known.json').write_text(db.dumps(known_bundle))
    return cid

def get(cid):
    c=db.case(db.one('SELECT * FROM cases WHERE id=?',(cid,)))
    if not c:raise ValueError('案例不存在')
    c['business_context']=c['historical'].get(log_context.KEY) or {}
    return c

def minor(value):
    if value in ('',None):return None
    try:
        x=Decimal(str(value))*100
        if not x.is_finite() or x!=x.to_integral_value() or x<0:raise ValueError()
        return int(x)
    except (InvalidOperation,ValueError):raise ValueError('金额必须是非负数且最多两位小数')

def eval_case(c):
    selected=[e for e in c['evidence'] if e.get('included',True)]
    ev=[{'id':e['id'],'text':e.get('text',''),'image':{'path':e['path'],'sha256':e['sha256']}} for e in selected]
    ref=c['reference'];checkout=[e['id'] for e in selected if e['stage']=='checkout'];offer=[e['id'] for e in selected if e['stage']=='offer']
    facts=[];checks=[]
    for key,label in [('price','核价实付款'),('discount','优惠金额')]:
        val=minor(ref.get(key));field='payable_minor' if key=='price' else 'discount_minor'
        facts.append({'id':field,'text':label+('未知，不能断言具体金额' if val is None else f'为 {Decimal(val)/100:.2f} 元'),'critical':True,'evidence_ids':checkout or offer})
        checks.append({'id':field,'stage':'reading','path':'/'+field,'op':'equals','expected':val,'critical':True})
        if key=='price':checks.append({'id':'output-payable','stage':'raw_output','path':'/payable_minor','op':'equals','expected':val,'critical':True})
    inc=ref.get('included','unknown')
    if inc not in ('included','not_included','unknown'):raise ValueError('优惠计入状态无效')
    facts.append({'id':'included','text':{'included':'优惠已计入实付款，不能再次扣减','not_included':'优惠尚未计入实付款，是否可使用须按证据判断','unknown':'优惠是否计入尚无充分证据，不可当作确定已计入或未计入'}[inc],'critical':True,'evidence_ids':checkout or offer})
    checks.append({'id':'included','stage':'reading','path':'/included','op':'equals','expected':inc,'critical':True})
    if ref.get('conditions','').strip():facts.append({'id':'conditions','text':ref['conditions'].strip(),'critical':True,'evidence_ids':offer or checkout})
    for i,f in enumerate(ref.get('facts',[])):
        facts.append({'id':'custom-'+str(i),'text':f['text'],'critical':bool(f.get('critical',True)),'evidence_ids':f['evidence_ids']})
    reqs=[{'id':'req-'+str(i),'text':text.strip(),'dimension':'conclusion','critical':True} for i,text in enumerate(ref.get('requirements','').splitlines()) if text.strip()]
    checks+=ref.get('checks',[])
    return {'schema_version':1,'id':c['id'],'group_id':c['task_id'],'platform':c['platform'],'split':'development','provenance':{'kind':'historical','used_for_development':True},'review':{'status':'approved' if c['status']=='approved' else 'candidate','author':c['author'],'reviewer':c['reviewer'],'reviewer_kind':'human'},'input':{'user_request':c['user_request'],'declared_context':log_context.model_input(c),'evidence':ev},'reference':{'facts':facts,'requirements':reqs,'checks':checks}}

def update(cid,payload,approve=False):
    c=get(cid)
    if payload.get('revision')!=c['revision']:raise ValueError('案例已由其他页面修改，请刷新后重试')
    for key in ('title','platform','user_request','author','reviewer'):
        if key in payload:c[key]=str(payload[key])[:10000]
    if 'reference' in payload:
        if not isinstance(payload['reference'],dict):raise ValueError('标注必须是对象')
        c['reference']=payload['reference'];minor(c['reference'].get('price'));minor(c['reference'].get('discount'))
    if 'recorded' in payload:
        c['recorded']=payload['recorded']
        if c['recorded']:
            valid=validate_candidate({'id':cid},c['recorded'])
            if not valid['valid']:raise ValueError('历史候选格式有误：'+db.dumps(valid['errors']))
    if 'evidence' in payload:
        edits={e['id']:e for e in payload['evidence']}
        if set(edits)-{e['id'] for e in c['evidence']}:raise ValueError('未知图片编号')
        for e in c['evidence']:
            item=edits.get(e['id'],{})
            if item.get('stage',e['stage']) not in STAGES:raise ValueError('图片阶段无效')
            e.update({k:item[k] for k in ('included','stage','text') if k in item})
    c['status']='approved' if approve else 'draft';c['revision']+=1
    if approve:
        if not payload.get('human_confirmed'):raise ValueError('请勾选人工核对')
        if not all(c[k].strip() for k in ('user_request','author','reviewer')):raise ValueError('请填写用户问题、标注人和审核人')
        if not c['reference'].get('requirements','').strip():raise ValueError('请填写至少一条建议必须满足的要求')
        if {e['stage'] for e in c['evidence'] if e.get('included',True)}!=STAGES:raise ValueError('请同时选中优惠截图和核价截图，缺图案例保持待整理')
        ec=eval_case(c);valid=validate_case(ec)
        if not valid['valid']:raise ValueError('标准尚不完整：'+db.dumps(valid['errors']))
        image_bytes(ec,db.ARCHIVE)
    with db.connect() as con:
        n=con.execute('UPDATE cases SET title=?,platform=?,user_request=?,evidence=?,reference=?,recorded=?,status=?,revision=?,author=?,reviewer=?,updated_at=? WHERE id=? AND revision=?',(c['title'],c['platform'],c['user_request'],db.dumps(c['evidence']),db.dumps(c['reference']),db.dumps(c['recorded']),c['status'],c['revision'],c['author'],c['reviewer'],db.now(),cid,payload['revision'])).rowcount
        if not n:raise ValueError('案例版本冲突，请刷新')
    db.audit('case.approve' if approve else 'case.save',cid,{'revision':c['revision']});return get(cid)

def freeze_dataset(ids,name):
    if not ids or len(ids)>100 or len(set(ids))!=len(ids):raise ValueError('请选择 1～100 个不同案例')
    cs=[get(i) for i in ids]
    if any(c['status']!='approved' for c in cs):raise ValueError('仅可冻结已审核案例')
    dsid=db.ident('DS');dest=db.DATA/'datasets'/(dsid+'.json')
    manifest=freeze([eval_case(c) for c in cs],dest,dsid,PROMPT_SHA256,purpose='calibration',evidence_root=db.ARCHIVE)
    db.execute('INSERT INTO datasets VALUES(?,?,?,?,?)',(dsid,name or dsid,db.dumps(manifest),db.dumps({c['id']:c['revision'] for c in cs}),db.now()))
    db.audit('dataset.freeze',dsid,{'cases':ids});return dsid

def append_evidence(cid,files,stage,revision):
    c=get(cid)
    if c['revision']!=int(revision):raise ValueError('案例版本冲突，请刷新')
    if stage not in STAGES:raise ValueError('请选择优惠或核价阶段')
    validated=[(name,data,image_info(data)) for name,data in files]
    if not validated or len(validated)+len(c['evidence'])>60:raise ValueError('图片数量无效，每案最多 60 张')
    batch=db.ident('IMPORT-'+db.now()[:10].replace('-',''));folder=db.DATA/'uploads'/batch;folder.mkdir();known={e['sha256'] for e in c['evidence']}
    for n,(name,data,mime) in enumerate(validated,1):
        if db.sha(data) in known:continue
        eid=f'{batch}-IMG-{n:04d}';path=folder/(eid+('.png' if mime=='image/png' else '.jpg'));path.write_bytes(data)
        c['evidence'].append({'id':eid,'path':str(path.relative_to(db.ARCHIVE)),'sha256':db.sha(data),'mime':mime,'original_name':Path(name).name,'stage':stage,'included':True,'source_id':c['source'],'date':'unknown','date_basis':'unknown','imported_at':db.now(),'text':''});known.add(db.sha(data))
    n=db.execute("UPDATE cases SET evidence=?,status='draft',revision=revision+1,updated_at=? WHERE id=? AND revision=?",(db.dumps(c['evidence']),db.now(),cid,int(revision)))
    if not n:raise ValueError('案例版本冲突，请刷新')
    db.audit('case.append',cid,{'count':len(validated)});return get(cid)
