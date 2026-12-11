import copy,json
import pytest
import cases,store as db,jobs,dp_pipeline as dp
from test_platform import env,sample,config,fake_call


def fixture_report(c):
    offer,cart=c['evidence']
    for e,ref in [(offer,'a'*32),(cart,'b'*32)]:e['original_name']='screen-'+ref+'.png'
    row={'text':'优惠券满100元减10元','label':'优惠券','amount_minor':1000,'threshold_minor':10000,
         'verification':'image_verified','evidence_ref':'a'*32,'evidence_refs':['a'*32],
         'application':'conditional','state':'AVAILABLE','observed_at':'2026-12-09'}
    report={'platform':'JD','title':'测试商品','cart_frame_ref':'b'*32,'cart_observed_at':'2026-12-09',
            'offers':[row,copy.deepcopy(row)],'offer_evidence':[{'ref':'a'*32}],
            'purchase':{'baseline':{'status':'verified','amount_minor':9999}},
            'interpretation':{'forbidden':'OLD_ANSWER_MUST_NOT_LEAK'}}
    db.execute('UPDATE cases SET historical=?,evidence=? WHERE id=?',
               (db.dumps({'platform_reports':{'source':report}}),db.dumps(c['evidence']),c['id']))
    return cases.get(c['id'])


def test_saved_report_uses_dp_dedup_and_never_gold(env):
    c=fixture_report(sample());f=dp.freeze_input(c,'source')
    assert len(f['input']['sources'])==1
    assert 'TEST_ONLY_GOLD_MARKER' not in json.dumps(f)
    assert 'OLD_ANSWER_MUST_NOT_LEAK' not in json.dumps(f)
    assert f['ocr']['execution']=='not_rerun'
    assert [i['role'] for i in f['images']]==['cart','offers']
    assert f['input']['baseline']['amount_minor']==9999
    dp.verify(f)
    f['input']['baseline']['amount_minor']=1
    with pytest.raises(ValueError,match='校验失败'):dp.verify(f)


def test_missing_or_unselected_evidence_blocks_before_api(env):
    c=sample()
    with pytest.raises(ValueError,match='缺少'):dp.freeze_input(c,'source')
    c=fixture_report(c);c['evidence'][0]['included']=False
    with pytest.raises(ValueError,match='未选中'):dp.freeze_input(c,'source')
    c=cases.get(c['id']);c['evidence'][1]['included']=False
    with pytest.raises(ValueError,match='核价截图'):dp.freeze_input(c,'source')


def test_dp_validation_keeps_price_and_falls_back_on_fabrication(env):
    data=dp.freeze_input(fixture_report(sample()),'source')['input'];source=data['sources'][0]
    raw={'identity':{'status':'match','reason':'同一商品'},'rows':[
        {'source_ids':[source['id']],'title':'优惠券减999元','description':'','condition':''}]}
    result=dp.finish(raw,data)
    assert result['baseline']['amount_minor']==9999
    assert result['rejected_rows'] and result['fallback_source_ids']==[source['id']]
    assert result['identity']['status']=='unknown'
    assert '999元' not in dp.text_projection(result)
    assert result['rows'][0]['editorial_status']=='local'


def test_full_pipeline_blocks_without_fallback(env,monkeypatch):
    c=sample();ds=cases.freeze_dataset([c['id']],'fixture')
    def forbidden(*args,**kwargs):pytest.fail('must not call model while OCR source missing')
    monkeypatch.setattr(jobs.models,'call',forbidden)
    with pytest.raises(ValueError,match='PP-OCRv6'):jobs.create({'dataset_id':ds,'mode':'dp_full'})
    assert db.one('SELECT count(*) n FROM runs')['n']==0


def test_output_pipeline_uses_frozen_dp_inputs_and_preserves_config(env,monkeypatch):
    c=fixture_report(sample());ds=cases.freeze_dataset([c['id']],'fixture')
    cm=config(env,'candidate');jm=config(env,'judge');before=db.rows('SELECT * FROM models ORDER BY id')
    rid=jobs.create({'dataset_id':ds,'mode':'dp_output','dp_side':'source',
        'baseline_model_id':cm,'candidate_model_id':cm,'judge_model_id':jm,
        'baseline_prompt':dp.output.INSTRUCTIONS,'candidate_prompt':dp.output.INSTRUCTIONS})
    observed=[]
    def call(model,messages,schema=None):
        if model['role']=='judge':return fake_call(model,messages,schema)
        observed.append(messages)
        assert schema==dp.output.SCHEMA
        assert 'TEST_ONLY_GOLD_MARKER' not in json.dumps(messages)
        data=json.loads(messages[-1]['content'][0]['text'])['input']
        assert sum(x['type']=='image_url' for x in messages[-1]['content'])==2
        assert len(data['sources'])==1
        assert data['baseline']['amount_minor']==9999
        return {'identity':{'status':'unknown','reason':'待核实'},'rows':[]}, {'mode':'live','response_id':'TEST_ONLY','duration_ms':1}
    monkeypatch.setattr(jobs.models,'call',call)
    jobs.work_once()
    run=jobs.run_detail(rid)
    assert run['state']=='completed',[(i['state'],i['error']) for i in run['items']]
    assert len(observed)==2
    for item in run['items']:
        assert [x['stage'] for x in item['calls']]==['raw_output','judge']
        assert item['output']['trace']['reading_execution']=='not_rerun'
        assert item['output']['trace']['validated_output']['fallback_source_ids']
        assert item['report']['stage_execution']['reading']=='saved_report_not_rerun'
    assert any('未重跑 OCR' in b for b in run['acceptance_blockers'])
    assert db.rows('SELECT * FROM models ORDER BY id')==before


def test_text_judge_receives_saved_evidence_without_images(env,monkeypatch):
    c=fixture_report(sample());data=dp.freeze_input(c,'source')['input']
    candidate={'case_id':c['id'],'run':{'mode':'recorded','model':'recorded-producer','prompt_sha256':'a'*64},
               'reading':dp.reading_projection(data),
               'raw_output':{'payable_minor':9999,'text':'优惠待核实'},'delivered_output':'优惠待核实'}
    db.execute('UPDATE cases SET recorded=? WHERE id=?',(db.dumps(candidate),c['id']))
    ds=cases.freeze_dataset([c['id']],'text-judge-fixture');jm=config(env,'judge')
    model=db.one('SELECT * FROM models WHERE id=?',(jm,));options=json.loads(model['options']);options['allow_images']=False
    db.execute('UPDATE models SET options=? WHERE id=?',(db.dumps(options),jm))
    calls=[]
    def text_call(model,messages,schema=None):
        assert model['role']=='judge'
        assert isinstance(messages[-1]['content'],str)
        payload=json.loads(messages[-1]['content'])
        assert payload['candidate']['reading']['business_evidence']['sources']==data['sources']
        assert 'recorded-producer' not in messages[-1]['content']
        assert payload['attached_evidence_ids']==[]
        calls.append(payload)
        return fake_call(model,messages,schema)
    monkeypatch.setattr(jobs.models,'call',text_call)
    rid=jobs.create({'dataset_id':ds,'mode':'recorded','judge_model_id':jm})
    jobs.work_once();run=jobs.run_detail(rid)
    assert run['state']=='completed' and len(calls)==1
    item=run['items'][0]
    assert item['calls'][0]['images']==[]
    assert not item['report']['model_judge']['screenshot_recognition_scored']
    assert item['report']['judge_binding_errors']==[]
    assert run['snapshot']['judge_input']=='text_evidence_only'
