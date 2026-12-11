"""Bounded XLSX import. Preview is read-only; commit revalidates the entire file."""
from __future__ import annotations
import io, math, zipfile
from pathlib import Path
from openpyxl import load_workbook
import store as db, workflow as wf

MAX_FILE = 5 * 1024 * 1024
CR_HEADERS = ['维度编号','维度名称','权重（%）','可触发严重错误','判断范围','0分','1分','2分','3分','4分','5分','严重错误判定']
SAMPLE_HEADERS = ['任务编号','来源类型','标注状态','正确答案要点','禁止结论','标注人','复核人','人工参考分']

def text(value):
    return '' if value is None else str(value).strip()

def number(value, label):
    if type(value) not in (int,float) or not math.isfinite(value):
        raise ValueError(label+'须填写数字，不能用公式或文字')
    return value

def table(wb, name, headers, limit):
    if name not in wb.sheetnames: raise ValueError('缺少工作表：'+name)
    s=wb[name]
    if s.max_row>limit+6 or s.max_column>len(headers)+1:
        raise ValueError(name+'超出模板范围或行数限制')
    if [text(s.cell(6,i+2).value) for i in range(len(headers))]!=headers:
        raise ValueError(name+'第 6 行表头不匹配，请使用下载的模板')
    if any(r.max_row>=6 for r in s.merged_cells.ranges):
        raise ValueError(name+'表头与数据不能合并单元格')
    for row in range(7,s.max_row+1):
        values=[s.cell(row,i+2).value for i in range(len(headers))]
        if any(v is not None and text(v) for v in values):yield row,values

def preview(data:bytes, filename:str):
    if not filename.lower().endswith('.xlsx'):raise ValueError('请上传 .xlsx 文件')
    if len(data)>MAX_FILE:raise ValueError('Excel 文件最多 5 MB')
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            parts=z.infolist()
            if len(parts)>200 or sum(p.file_size for p in parts)>20*1024*1024:
                raise ValueError('Excel 解压后过大')
            if any('vbaproject' in p.filename.lower() or 'externallinks/' in p.filename.lower() for p in parts):
                raise ValueError('不支持宏或外部链接')
        wb=load_workbook(io.BytesIO(data),data_only=False,keep_links=False)
    except ValueError:raise
    except Exception as e:raise ValueError('无法读取 Excel，请重新保存为 .xlsx') from e
    try:
        if len(wb.worksheets)>4:raise ValueError('工作表过多，请使用模板')
        for sheet in wb:
            if sheet.max_row>506 or sheet.max_column>20:raise ValueError('工作表超出模板范围')
            for row in sheet:
                for cell in row:
                    if cell.data_type in ('f','e'):raise ValueError(f'{sheet.title}!{cell.coordinate} 含公式或错误值，请粘贴为值')
                    if len(text(cell.value))>12000:raise ValueError(f'{sheet.title}!{cell.coordinate} 文字过长')
        criteria=[];seen=set()
        for n,v in table(wb,'评分细则',CR_HEADERS,15):
            label=f'评分细则第 {n} 行：'
            cid,name=text(v[0]),text(v[1]);weight=number(v[2],label+'权重')
            flag=text(v[3])
            if not cid or cid in seen or not name:raise ValueError(label+'编号须唯一，名称不能为空')
            if flag not in ('是','否'):raise ValueError(label+'严重错误标记须为“是”或“否”')
            if not 0<weight<=100:raise ValueError(label+'权重须大于 0 且不超过 100')
            if not text(v[4]) or any(not text(x) for x in v[5:11]):raise ValueError(label+'请填写判断范围和 0～5 分六档细则')
            if flag=='是' and not text(v[11]):raise ValueError(label+'请填写严重错误判定')
            seen.add(cid);criteria.append(dict(id=cid,name=name,weight=weight,critical=flag=='是',description=text(v[4]),anchors=[text(x) for x in v[5:11]],critical_rule=text(v[11])))
        if not criteria or sum(c['weight'] for c in criteria)!=100:raise ValueError('评分细则须有 1～15 项，权重合计为 100')
        annotations=[];seen=set()
        for n,v in table(wb,'标准样本',SAMPLE_HEADERS,500):
            label=f'标准样本第 {n} 行：';task=text(v[0])
            if not task or task in seen:raise ValueError(label+'任务编号不能为空或重复')
            case=db.one('SELECT id,title FROM cases WHERE task_id=?',(task,))
            if not case:raise ValueError(label+'任务编号不存在：'+task)
            seen.add(task);old=wf.annotation(case['id'])
            p=dict(case_id=case['id'],task_id=task,title=case['title'],source_type={'真机记录':'real','人工构造':'constructed','来源待确认':'unknown'}.get(text(v[1])),status={'已标注':'annotated','已审核':'reviewed'}.get(text(v[2])),expectations=text(v[3]),forbidden=text(v[4]),author=text(v[5]),reviewer=text(v[6]),human_score=None if v[7] is None or text(v[7])=='' else number(v[7],label+'人工参考分'),parent_case_id=old.get('parent_case_id',''),expected_annotation_hash=db.digest(old),replaces_existing=old.get('status')!='unannotated')
            try:wf.validate_annotation(case['id'],p)
            except ValueError as e:raise ValueError(label+str(e)) from e
            annotations.append(p)
        result={'criteria':criteria,'annotations':annotations,'file_sha256':db.sha(data)}
        result['preview_hash']=db.digest(result)
        return result
    finally:wb.close()

def commit(data,filename,p):
    result=preview(data,filename)
    if p.get('preview_hash')!=result['preview_hash']:raise ValueError('文件或样本标注已变化，请重新上传预览')
    rid=wf.save_version({**p,'criteria':result['criteria']},'rubric',annotations=result['annotations'])
    return {'id':rid,'annotations':len(result['annotations'])}
