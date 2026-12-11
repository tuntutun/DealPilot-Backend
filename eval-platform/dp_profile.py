"""Pinned DP prompts, with an explicit standalone evaluation adapter."""
import json,hashlib
from pathlib import Path
PATH=Path(__file__).parent/'profiles/dp-0.5.105.json'
SOURCE=json.loads(PATH.read_text())
ID=SOURCE['id'];SHA=hashlib.sha256(PATH.read_bytes()).hexdigest()
READING_PROMPT=SOURCE['reading_system']+'\n'+json.dumps(SOURCE['runtime_contracts'],ensure_ascii=False)+'\n【离线评测适配】本次只读优惠与核价截图，不执行购物操作。以上为 DP 原版两个读取任务的业务契约；本工作台将其合并为一次读取，按单独提供的评测 JSON Schema 返回。facts 逐条保留每项优惠的完整可见原文，conditions 保留资格和叠加限制；金额用整数分。不累加券、不推算已省金额，未知用 null。'
OUTPUT_PROMPT=SOURCE['output_prompt']

def source_input(reading,user_request):
    rows=list(dict.fromkeys([*reading.get('facts',[]),*reading.get('conditions',[])]))
    sources=[{'id':'source-'+str(i+1),'text':s,'originals':[s]} for i,s in enumerate(rows)]
    return {'user_request':user_request,'sources':sources,'price_components':[],'rules':[],'reading':reading,'adapter_note':'源条目来自本轮模型读取，未接入 App 的优惠账本去重、规则检索或 OCR。'}

def render(raw,reading,inputs):
    if not isinstance(raw,dict) or set(raw)!={'identity','rows'}:raise ValueError('DP 输出不符合 identity/rows 契约')
    identity=raw['identity']
    if not isinstance(identity,dict) or set(identity)!={'status','reason'} or identity['status'] not in ('match','mismatch','unknown') or not isinstance(identity['reason'],str):raise ValueError('DP 商品对应关系格式无效')
    if not isinstance(raw['rows'],list):raise ValueError('DP 建议 rows 应为数组')
    allowed={s['id'] for s in inputs['sources']};used=set();lines=[]
    value=reading['payable_minor'];lines.append('当前应付金额待核实。' if value is None else f'当前核价实付：{value//100}.{value%100:02d} 元。')
    if identity['status']!='match':lines.append('商品对应关系：'+identity['reason'])
    for row in raw['rows']:
        if not isinstance(row,dict) or set(row)!={'source_ids','title','description','condition'}:raise ValueError('DP 建议条目格式无效')
        refs=row['source_ids']
        if not isinstance(refs,list) or len(refs)!=1 or not isinstance(refs[0],str) or refs[0] not in allowed or refs[0] in used:raise ValueError('DP 建议必须逐项引用输入来源，不能重复或编造编号')
        used.add(refs[0])
        if any(not isinstance(row[k],str) for k in ('title','description','condition')):raise ValueError('DP 建议内容应为文字')
        lines.append('；'.join(row[k] for k in ('title','description','condition') if row[k]))
    if allowed-used:raise ValueError('DP 建议遗漏输入来源，需复核')
    text='\n'.join(lines)
    return {'payable_minor':value,'text':text,'dp_output':raw,'adapter':'dp-editorial-eval-v1'},text

def public():return {'id':ID,'sha256':SHA,'app_version':SOURCE['app_version'],'backend_commit':SOURCE['backend_commit'],'algorithm_commit':SOURCE['algorithm_commit'],'model':SOURCE['model'],'reading_prompt':READING_PROMPT,'output_prompt':OUTPUT_PROMPT,'scope':'DP 原版建议 Prompt + 原版读取契约，使用显式离线适配；非 App 原流程回放'}
