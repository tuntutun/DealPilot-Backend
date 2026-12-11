import copy,json,sqlite3
from pathlib import Path
import pytest
import cases,store as db,log_context as logs
from test_platform import env,png


def task(tid='logs-task'):
    return {'id':tid,'updated_at':'2026-12-09T10:00:00+08:00',
            'input':{'text':'帮我比较这台手机','requirements':'只看512GB','quantity':1,'source_platform':'JD','api_key':'NEVER_COPY_SECRET'},
            'conversation':{'messages':[{'role':'user','content':'只看512GB','task_id':tid},
                {'role':'user','content':'OTHER_TASK_LEAK','task_id':'other'},{'role':'assistant','content':'OLD_ANSWER_LEAK','task_id':tid}]},
            'context':{'platform_reports':{'source':{'platform':'JD','title':'商品',
                'cart':{'selected_items':[{'title':'手机','spec':'512GB','quantity':1,'payable_minor':12345}]},
                'interpretation':{'answer':'NOT_GOLD'}}}}}


def saved_case(tid='logs-task'):
    return cases.get(cases.upload([('offer.png',png()),('cart.png',png('white'))],
        {'task_id':tid,'evidence':[{'file':'offer.png','stage':'offer'},{'file':'cart.png','stage':'checkout'}]}))


def save_log(t):
    p=db.ARCHIVE/'cases'/'one'/'task.json';p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(t))


def test_task_log_upload_autofills_question_and_observations(env):
    t=task();cid=cases.upload([('offer.png',png()),('task.json',json.dumps(t).encode())],{})
    c=cases.get(cid)
    assert c['task_id']==t['id'] and c['user_request']=='帮我比较这台手机\n补充要求：只看512GB'
    b=c['business_context'];assert b['platforms'][0]['cart_items'][0]['spec']=='512GB'
    assert b['platforms'][0]['provenance']=='logged_observation_not_gold'
    assert 'NEVER_COPY_SECRET' not in json.dumps(b) and 'OTHER_TASK_LEAK' not in json.dumps(b)
    assert 'OLD_ANSWER_LEAK' not in json.dumps(b)
    assert c['reference']==cases.blank_ref()
    assert logs.model_input(c)=={'requirements':'只看512GB','quantity':1,'source_platform':'JD'}
    assert 'cart_items' not in json.dumps(logs.model_input(c))


def test_backfill_draft_only_preserves_manual_and_reference(env):
    c=saved_case();save_log(task());before=copy.deepcopy(c['reference'])
    result=logs.backfill();assert result['questions_filled']==1
    got=cases.get(c['id']);assert got['reference']==before and got['revision']==c['revision']+1
    db.execute('UPDATE cases SET user_request=? WHERE id=?',('人工修改问题',c['id']))
    t=task();t['updated_at']='2026-12-10';save_log(t);logs.backfill()
    assert cases.get(c['id'])['user_request']=='人工修改问题'
    db.execute("UPDATE cases SET status='approved' WHERE id=?",(c['id'],))
    old=db.one('SELECT * FROM cases WHERE id=?',(c['id'],));t['input']['text']='新的问题';save_log(t)
    logs.backfill();assert db.one('SELECT * FROM cases WHERE id=?',(c['id'],))==old


def test_conflicting_source_versions_not_silently_selected(env):
    c=saved_case();save_log(task());other=task();other['input']['text']='不同问题'
    p=db.ARCHIVE/'cases'/'two'/'task.json';p.parent.mkdir(parents=True);p.write_text(json.dumps(other))
    stats=logs.backfill();assert stats['conflicts']==1 and stats['questions_filled']==0
    assert cases.get(c['id'])['user_request']==''


def test_sqlite_archive_readonly_and_task_id_bound(env):
    c=saved_case();p=db.ARCHIVE/'imports'/'one'/'database'/'tasks.sqlite3';p.parent.mkdir(parents=True)
    with sqlite3.connect(p) as con:
        con.execute('CREATE TABLE tasks(id TEXT,data_json TEXT)')
        con.execute('INSERT INTO tasks VALUES(?,?)',('logs-task',json.dumps(task())))
    before=p.read_bytes();stats=logs.backfill()
    assert stats['questions_filled']==1 and p.read_bytes()==before
    assert cases.get(c['id'])['business_context']['source'].endswith(':tasks/logs-task')


def test_mismatched_uploaded_task_rejected(env):
    with pytest.raises(ValueError,match='编号不一致'):
        cases.upload([('offer.png',png()),('task.json',json.dumps(task()).encode())],{'task_id':'other'})
