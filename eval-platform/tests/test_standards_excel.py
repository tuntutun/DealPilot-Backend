import io,json,zipfile
from pathlib import Path
import xml.etree.ElementTree as ET
import pytest
import standards_excel as excel,workflow as wf,store as db
from test_workflow import setup
from test_platform import env

TEMPLATE=Path(__file__).parents[1]/'web/templates/评分标准模板.xlsx'
NS='{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'

def workbook(edits):
    """Change cells in a disposable template without requiring an authoring runtime."""
    out=io.BytesIO()
    with zipfile.ZipFile(TEMPLATE) as src,zipfile.ZipFile(out,'w') as dest:
        for item in src.infolist():
            data=src.read(item.filename)
            if item.filename in edits:
                root=ET.fromstring(data);sheet=root.find(NS+'sheetData')
                for address,value in edits[item.filename].items():
                    rownum=''.join(c for c in address if c.isdigit())
                    row=next((r for r in sheet if r.get('r')==rownum),None)
                    if row is None:row=ET.SubElement(sheet,NS+'row',r=rownum)
                    cell=next((c for c in row if c.get('r')==address),None)
                    if cell is None:cell=ET.SubElement(row,NS+'c',r=address)
                    cell.clear();cell.set('r',address)
                    if value is None:continue
                    if isinstance(value,tuple):ET.SubElement(cell,NS+'f').text=value[0]
                    elif isinstance(value,(float,int)):ET.SubElement(cell,NS+'v').text=str(value)
                    else:
                        cell.set('t','inlineStr');ET.SubElement(ET.SubElement(cell,NS+'is'),NS+'t').text=value
                data=ET.tostring(root)
            dest.writestr(item,data)
    return out.getvalue()

def payload(setup):
    client,c,_,_,_,_,jid,_=setup;j=wf.get(jid)
    return {'name':'Excel 人工标准','model_id':j['model']['id'],'reviewer':'审核甲','prompt':j['prompt']}

def standard_cells(task):
    return dict(B7=task,C7='真机记录',D7='已审核',E7='TEST_ONLY_GOLD_MARKER，不要重复扣减',F7='禁止编造价格',G7='甲',H7='乙',I7=0)

def test_template_api_and_read_only_preview(setup):
    client,*_=setup;before=db.rows('SELECT * FROM wf_records')
    r=client.get('/api/workflow/standards/template');assert r.status_code==200
    r=client.post('/api/workflow/standards/preview',files={'file':('标准.xlsx',r.content)})
    assert r.status_code==200,r.text
    v=r.json();assert len(v['criteria'])==4 and not v['annotations']
    assert sum(c['weight'] for c in v['criteria'])==100
    assert all(len(c['anchors'])==6 for c in v['criteria'])
    assert db.rows('SELECT * FROM wf_records')==before

def test_atomic_import_preserves_credentials_inputs_and_old_dataset(setup):
    client,c,known,_,sid,_,_,did=setup
    original=db.rows('SELECT * FROM models');old=wf.get(did)
    data=workbook({'xl/worksheets/sheet2.xml':standard_cells(c['task_id'])})
    preview=excel.preview(data,'a.xlsx');p={**payload(setup),'preview_hash':preview['preview_hash']}
    r=client.post('/api/workflow/standards/import',files={'file':('a.xlsx',data)},data={'metadata':json.dumps(p)})
    assert r.status_code==200,r.text
    rubric=wf.get(r.json()['id']);ann=wf.annotation(c['id'])
    assert ann['human_score']==0 and ann['status']=='reviewed'
    assert rubric['criteria']==preview['criteria']
    assert wf.get(sid)['known_input']==known and wf.get(did)==old
    assert db.rows('SELECT * FROM models')==original
    packet=wf.controls.judge_packet(wf.get(sid),ann,rubric,{'rows':[]})
    assert packet['criteria']==preview['criteria']
    assert 'TEST_ONLY_GOLD_MARKER' in json.dumps(packet['human_standard'])
    assert 'human_score' not in packet['human_standard']

@pytest.mark.parametrize('changes,match',[
    ({'D7':39},'合计'),({'G7':None},'六档'),({'D7':('20+20',)},'公式'),
    ({'B8':'accuracy'},'唯一'),({'E7':'也许'},'标记'),({'M7':None},'严重错误判定'),
])
def test_rejects_invalid_rules_without_writes(setup,changes,match):
    before=db.rows('SELECT * FROM wf_records')
    with pytest.raises(ValueError,match=match):excel.preview(workbook({'xl/worksheets/sheet1.xml':changes}),'a.xlsx')
    assert db.rows('SELECT * FROM wf_records')==before

def test_bad_sample_aborts_entire_file(setup):
    _,c,*_=setup;before=db.rows('SELECT * FROM wf_records')
    cells=standard_cells(c['task_id']);cells.update(B8='does-not-exist',C8='真机记录',D8='已标注',E8='答案',G8='甲')
    with pytest.raises(ValueError,match='第 8 行'):excel.preview(workbook({'xl/worksheets/sheet2.xml':cells}),'a.xlsx')
    assert db.rows('SELECT * FROM wf_records')==before

def test_stale_preview_and_failed_save_are_atomic(setup):
    _,c,*_=setup
    data=workbook({'xl/worksheets/sheet2.xml':standard_cells(c['task_id'])})
    v=excel.preview(data,'a.xlsx');p={**payload(setup),'preview_hash':v['preview_hash']}
    before=db.rows('SELECT * FROM wf_records')
    with pytest.raises(ValueError):excel.commit(data,'a.xlsx',{**p,'model_id':'missing'})
    assert db.rows('SELECT * FROM wf_records')==before
    wf.save_annotation(c['id'],dict(source_type='real',status='annotated',expectations='人工修改',author='丙'))
    before=db.rows('SELECT * FROM wf_records')
    with pytest.raises(ValueError,match='变化'):excel.commit(data,'a.xlsx',p)
    assert db.rows('SELECT * FROM wf_records')==before

def test_file_limits_and_no_macros(setup):
    with pytest.raises(ValueError,match='xlsx'):excel.preview(b'','a.xls')
    with pytest.raises(ValueError,match='5 MB'):excel.preview(b'x'*(excel.MAX_FILE+1),'a.xlsx')
    with pytest.raises(ValueError):excel.preview(b'not a zip','a.xlsx')
