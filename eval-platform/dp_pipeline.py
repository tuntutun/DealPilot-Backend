"""DP output-stage replay and shared validation for screenshot evaluations.

Never infer OCR/model outputs from human reference annotations. The saved report
is a frozen upstream input, not a newly executed screenshot reading.
"""
from __future__ import annotations
import copy, json, re
from pathlib import Path
import store as db
from dp_runtime import output

ROOT=Path(__file__).parent/'dp_runtime'
SOURCE=json.loads((ROOT/'SOURCE.json').read_text())
FULL='dp_full';OUTPUT='dp_output'
BLOCKER='GitHub test 已接入 PP-OCRv6 tiny 主流程（0.5.109）；评测平台的完整读图、业务整理回放仍待接通，当前可使用固定条件回归。'

def identity():
    for name,record in SOURCE['files'].items():
        if db.sha((ROOT/name).read_bytes())!=record['sha256']:
            raise ValueError('DP 输出模块已变化，需要重新核对源版本')
    return {**SOURCE,'sha256':db.digest(SOURCE)}

def status():
    import full_pipeline
    full=full_pipeline.status()
    return {'full_ready':full['ready'],'blocker':full['note'],'output_ready':True,
            'source':identity(),'output_prompt':output.INSTRUCTIONS,
            'stages':[
                {'name':'OCR 识别','state':'已接通' if full['ready'] else '不可用','detail':'本机 PP-OCRv6 tiny；无 Android ML Kit 回退'},
                {'name':'豆包读取与证据校验','state':'已接通','detail':'DP 同源优惠读取、购物车读取、坐标与文字核验'},
                {'name':'优惠整理与结论输出','state':'已接通','detail':'保存本轮已知条件，再调用所选 Core 生成结论'},
                {'name':'规则与 OpenAI Judge','state':'已接通','detail':'Judge 仅接收文字条件、待评结论和人工标准'}]}

def ref_for(e):
    match=re.fullmatch(r'screen-([a-f0-9]{32})\.(?:png|jpe?g)',e.get('original_name',''),re.I)
    return match.group(1).lower() if match else None

def freeze_input(case,side):
    if side not in ('source','target'):raise ValueError('请选择原任务中的源平台或对比平台')
    history=case.get('historical') or {}
    reports=history.get('platform_reports') or (history.get('result') or {}).get('platform_reports') or {}
    report=copy.deepcopy(reports.get(side))
    if not isinstance(report,dict) or not report:
        raise ValueError(case['title']+' 缺少该平台的 DP 原报告；仅有截图无法进行输出阶段回放')
    # Only known business evidence fields are copied; no saved model conclusion,
    # human golden answer, account configuration, or arbitrary task context.
    fields=('platform','title','purchase','cart','cart_frame_ref','cart_observed_at',
            'offers','offer_rules','offer_evidence','offer_coverage','offer_status','detail_facts')
    report={k:report[k] for k in fields if k in report}
    report.pop('interpretation',None)
    diagnostics={};data=output.build(report,rule_diagnostics=diagnostics)
    if not data['sources'] and data['baseline']['amount_minor'] is None:
        raise ValueError(case['title']+' 原报告没有可回放的优惠事实或核价结果')
    selected={ref_for(e):e for e in case['evidence'] if e.get('included',True) and ref_for(e)}
    # Every report fact must remain grounded in selected evidence, including
    # price components and the fixed cart baseline. Never silently trim facts.
    required=set()
    for row in [*data['sources'],*data['price_components']]:
        refs=set(row.get('evidence_refs') or [])
        if not refs or not refs.intersection(selected):
            raise ValueError(case['title']+' 的原报告存在未选中证据的优惠项，请补选对应截图；不会自动发送未选图片')
        required.update(refs.intersection(selected))
    cart=report.get('cart_frame_ref')
    if data['baseline']['amount_minor'] is not None:
        if cart not in selected:raise ValueError('请选中原报告对应的核价截图，再回放 DP 输出')
        required.add(cart)
    # DP order: cart, then offer evidence. Detail images are intentionally not
    # imported: this workspace excludes upstream product browsing screenshots.
    ordered=list(dict.fromkeys([cart]+[r.get('ref') for r in report.get('offer_evidence',[])]))
    refs=[ref for ref in ordered if ref in selected]
    if not required.issubset(set(refs[:8])):
        raise ValueError('原报告的必要证据超出 DP 输出阶段最多 8 张图片的范围，请拆分案例')
    refs=refs[:8]
    images=[{'id':selected[ref]['id'],'ref':ref,'sha256':selected[ref]['sha256'],
             'role':'cart' if ref==cart else 'offers'} for ref in refs]
    data.update(image_roles=[{'ref':i['ref'],'role':i['role']} for i in images],
                subtask='explain_saved_offers',fingerprint=output.fingerprint(report))
    frozen={'side':side,'report':report,'input':data,'images':images,
            'rule_diagnostics':diagnostics,'upstream':'saved_dp_report',
            'ocr':{'execution':'not_rerun','model':'unknown'},
            'identity_review':'detail_image_excluded_by_evaluation_scope'}
    frozen['sha256']=db.digest(frozen)
    return frozen

def verify(frozen):
    data={k:v for k,v in frozen.items() if k!='sha256'}
    if db.digest(data)!=frozen.get('sha256'):raise ValueError('DP 回放输入校验失败，请重新创建实验')

def reading_projection(data):
    # This is a scorecard view of saved evidence, never an OCR execution result.
    return {'payable_minor':data['baseline']['amount_minor'],
            'discount_minor':data['baseline']['savings_minor'],
            'included':'unknown',
            'facts':[r['text'] for r in data['sources']],
            'conditions':[], 'unknowns':['本模式未重跑 OCR 和截图读取；优惠是否计入不能从是否有已省金额推断'],
            'business_evidence':{k:copy.deepcopy(data[k]) for k in ('baseline','sources','price_components','rules','coverage','detail_product','cart_items') if k in data}}

def text_projection(result):
    """Scorecard text only; not a claim to reproduce the Android renderer."""
    value=result['baseline']['amount_minor']
    lines=['当前应付金额待核实。' if value is None else f'当前核价实付：{value//100}.{value%100:02d} 元。']
    lines.append('商品对应关系：'+result['identity']['reason'])
    for row in result['rows']:
        lines.append('；'.join(str(row.get(k) or '') for k in ('title','description','condition') if row.get(k)))
        lines.extend(row.get('source_conditions') or [])
    return '\n'.join(lines)

def finish(answer,data):
    result=output.validate(answer,data)
    # Same guard as DP guided_interpretation.run: missing cart/detail images
    # cannot authorize a product-match assertion.
    if not {'cart','detail'}.issubset({x['role'] for x in data['image_roles']}):
        result['identity']=copy.deepcopy(data['identity'])
    return result
