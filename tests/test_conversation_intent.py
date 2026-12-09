"""Conversation interruption and interpretation use the real single worker/generation gate."""
import copy
import threading
import time
import unittest
from unittest.mock import Mock
import test_guided_shopping as fixtures
from conversation_intent import history, initial

class ConversationTests(unittest.TestCase):
    setUp=fixtures.GuidedFlowTests.setUp
    tearDown=fixtures.GuidedFlowTests.tearDown
    semantic_reader=fixtures.GuidedFlowTests.semantic_reader

    def setup_intent(self, intent='new_task', reply='我理解了。', request='手机 256G'):
        self.intent=Mock(return_value={'status':'SUCCESS','data':{'intent':intent,'reply':reply,'resolved_request':request,
            'quantity':1,'source_platform':'AUTO','product_url':''}})
        original=self.engine.call.side_effect
        self.engine.call.side_effect=lambda role,tid,data,**kw: self.intent(role,tid,data,**kw) if data.get('subtask')=='conversation_intent' else original(role,tid,data,**kw)

    def create(self):
        self.id=self.store.create_task({'text':'手机','url':'','images':[],'quantity':1,'source_platform':'AUTO','conversation_mode':True})['id']
        self.runtime.submit(self.id)
        return self.id

    def until(self, predicate, task_id=None):
        deadline=time.monotonic()+3
        while time.monotonic()<deadline:
            t=self.store.get_task(task_id or self.id)
            if predicate(t):return t
            time.sleep(.01)
        self.fail(str(t))

    def ready(self):return self.until(lambda t:t['status']=='HUMAN_WAIT' and (t.get('manual_request') or {}).get('type')=='guided_demand')

    def test_first_message_goes_straight_to_search_term_and_one_card(self):
        # 0.5.79: intent model -> question -> intent model -> search term for one sentence.
        self.setup_intent();self.create();t=self.ready()
        calls=[c.args[2]['subtask'] for c in self.engine.call.call_args_list]
        self.assertEqual(calls,['prepare_platform_search'])
        self.intent.assert_not_called()
        self.assertEqual(t['input']['text'],'手机')
        self.assertEqual(self.bridge.operations,[])
        self.assertEqual(len(t['conversation']['messages']),2)
        self.assertTrue(any(e['kind']=='CONVERSATION_DIRECT' for e in self.store.events(self.id)))

    def test_pause_while_first_model_is_blocked_discards_late_reply_and_resume_runs_once(self):
        self.setup_intent(); entered=threading.Event(); release=threading.Event();reply=self.demand.return_value
        def blocked(*args,**kwargs):entered.set();release.wait(2);return reply
        self.demand.side_effect=blocked
        self.create();self.assertTrue(entered.wait(1));self.runtime.control(self.id,{'action':'pause'})
        release.set();time.sleep(.08)
        self.assertEqual(self.store.get_task(self.id)['status'],'PAUSED');self.assertEqual(self.bridge.operations,[])
        self.demand.side_effect=None;self.runtime.control(self.id,{'action':'resume'});t=self.ready()
        self.assertEqual(self.demand.call_count,2);self.assertEqual(t['context']['guided']['step'],'confirm_demand')

    def test_cancel_during_interpretation_never_searches(self):
        self.setup_intent(); entered=threading.Event();release=threading.Event();reply=self.demand.return_value
        self.demand.side_effect=lambda *a,**k:(entered.set(),release.wait(2),reply)[-1]
        self.create();self.assertTrue(entered.wait(1));self.runtime.control(self.id,{'action':'cancel'});release.set();time.sleep(.08)
        self.assertEqual(self.store.get_task(self.id)['status'],'CANCELLED');self.assertEqual(self.bridge.operations,[])

    def test_ambiguous_message_asks_without_search(self):
        self.setup_intent()
        self.demand.return_value['data']['missing_product']=True
        self.create()
        t=self.until(lambda t:t['status']=='HUMAN_WAIT')
        self.assertEqual(t['manual_request']['type'],'conversation_clarification')
        self.assertIn('还缺少要购买的商品',t['manual_request']['instructions'])
        self.assertEqual(self.demand.call_count,1);self.intent.assert_not_called();self.assertEqual(self.bridge.operations,[])
        self.assertEqual(t['conversation']['demand_preparation']['asked_rounds'],1)
        self.runtime.control(self.id,{'action':'pause'})
        with self.assertRaises(ValueError):self.runtime.control(self.id,{'action':'resume'})
        # The answer goes through the intent model and starts this goal without another card.
        self.intent.return_value['data'].update(intent='new_task',resolved_request='冰箱')
        self.demand.return_value['data']['missing_product']=False
        self.runtime.conversation_message(self.id,{'text':'想买冰箱','request_id':'product'})
        t=self.until(lambda t:t['status']=='HUMAN_WAIT' and t['context']['guided']['step']=='pick')
        self.assertEqual(t['conversation']['active_task_id'],self.id);self.assertEqual(t['input']['text'],'冰箱')

    def test_search_not_run_is_retried_once_without_stopping(self):
        self.setup_intent();reply=self.demand.return_value
        self.demand.side_effect=[RuntimeError('模型请求失败：豆包尚未完成火山 web_search，未把模型回答当作联网结果'),reply]
        self.id=self.store.create_task({'text':'最新的小米旗舰款顶配','url':'','images':[],'quantity':1,
                                        'source_platform':'AUTO','conversation_mode':True})['id']
        self.runtime.submit(self.id);self.ready()
        self.assertEqual(self.demand.call_count,2)
        kinds=[e['kind'] for e in self.store.events(self.id)]
        self.assertIn('GUIDED_DEMAND_RETRY',kinds);self.assertNotIn('ERROR',kinds)

    def test_answer_does_not_search_or_lose_existing_result(self):
        self.setup_intent();self.create();self.ready();self.demand.reset_mock()
        self.store.update_task(self.id,{'result':{'amount':299}})
        self.intent.return_value['data'].update(intent='answer',reply='已核实299元。',resolved_request='')
        self.runtime.conversation_message(self.id,{'text':'这个金额包含京豆吗','request_id':'answer-1'})
        t=self.until(lambda t:t['status']=='PAUSED' and not t['conversation']['pending'])
        self.assertEqual(t['result']['amount'],299);self.demand.assert_not_called()
        self.assertIn('原任务已暂停',t['conversation']['messages'][-1]['content'])

    def test_early_comparison_request_preserves_handoff_without_error_or_diagnosis(self):
        self.setup_intent();self.create();before=self.ready()
        fixtures.GuidedFlowTests.choose(self,before,'confirm_search')
        pick=self.until(lambda t:t['status']=='HUMAN_WAIT' and t['context']['guided']['step']=='pick')
        operations=list(self.bridge.operations)
        self.runtime._diagnose_async=Mock()
        self.intent.return_value['data'].update(intent='continue_comparison',resolved_request='',
                                               reply='现在为您开启京东比价。')
        self.runtime.conversation_message(self.id,{'text':'继续比较京东','request_id':'compare-too-early'})
        refused=self.until(lambda t:t['status']=='PAUSED' and not t['conversation']['pending'])
        self.assertEqual(refused['manual_request'],pick['manual_request'])
        self.assertEqual(refused['context']['guided']['step'],'pick')
        self.assertEqual(refused['side'],'SOURCE')
        self.assertEqual(refused['result'],pick['result'])
        self.assertEqual(self.bridge.operations,operations)
        self.assertIsNone(refused['error'])
        self.assertEqual(refused['conversation']['decision']['intent'],'answer')
        self.assertIn('暂未开始另一平台',refused['conversation']['messages'][-1]['content'])
        self.assertIn('先完成当前平台核价',refused['conversation']['messages'][-1]['content'])
        self.assertNotIn('现在为您开启',str(refused['conversation']))
        self.assertNotIn('ERROR',[e['kind'] for e in self.store.events(self.id)])
        self.runtime._diagnose_async.assert_not_called()
        # Refusal cannot finish the source. The original explicit finish/compare still works.
        self.runtime.control(self.id,{'action':'resume'})
        restored=self.until(lambda t:t['status']=='HUMAN_WAIT')
        self.assertEqual(restored['manual_request']['id'],pick['manual_request']['id'])
        fixtures.GuidedFlowTests.choose(self,restored,'finish')
        done=self.until(lambda t:t['status']=='COMPLETED')
        self.assertEqual(set(done['context']['platform_reports']),{'source'})
        self.bridge.platform=fixtures.JD
        fixtures.GuidedFlowTests.choose(self,done,'compare')
        target=self.until(lambda t:t['status']=='HUMAN_WAIT' and t['side']=='TARGET')
        self.assertEqual(target['context']['guided']['step'],'pick')

    def test_comparison_reply_follows_actual_handoff_acceptance(self):
        self.setup_intent();self.create();before=self.ready()
        fixtures.GuidedFlowTests.choose(self,before,'confirm_search')
        pick=self.until(lambda t:t['status']=='HUMAN_WAIT' and t['context']['guided']['step']=='pick')
        fixtures.GuidedFlowTests.choose(self,pick,'finish')
        done=self.until(lambda t:t['status']=='COMPLETED')
        original=self.runtime._conversation_continue_comparison
        seen=[]
        def accept(task_id):
            seen.append(copy.deepcopy(self.store.get_task(task_id)['conversation']))
            return original(task_id)
        self.runtime._conversation_continue_comparison=accept
        self.intent.return_value['data'].update(intent='continue_comparison',resolved_request='',
                                               reply='京东已经打开并搜到商品。')
        self.bridge.platform=fixtures.JD
        self.runtime.conversation_message(self.id,{'text':'继续比较京东','request_id':'compare-ready'})
        target=self.until(lambda t:t['status']=='HUMAN_WAIT' and t['side']=='TARGET')
        self.assertEqual(len(seen),1)
        self.assertIsNotNone(seen[0]['pending'])
        self.assertNotIn('已接收继续比价请求',str(seen[0]['messages']))
        self.assertNotIn('京东已经打开',str(target['conversation']))
        self.assertEqual(target['conversation']['decision']['intent'],'continue_comparison')
        self.assertIn('已接收继续比价请求',target['conversation']['messages'][-1]['content'])
        expected=copy.deepcopy(done['context']['platform_reports']['source'])
        expected['purchase']['baseline']['observing']=False
        self.assertEqual(target['context']['platform_reports']['source'],expected)

    def test_accepted_comparison_keeps_a_subsequent_execution_failure(self):
        self.setup_intent();self.create();before=self.ready()
        fixtures.GuidedFlowTests.choose(self,before,'confirm_search')
        self.until(lambda t:t['status']=='HUMAN_WAIT' and t['context']['guided']['step']=='pick')
        fixtures.GuidedFlowTests.choose(self,self.store.get_task(self.id),'finish')
        self.until(lambda t:t['status']=='COMPLETED')
        self.runtime._guide_search=Mock(side_effect=RuntimeError('测试：目标平台无法打开'))
        self.runtime._diagnose_async=Mock()
        self.intent.return_value['data'].update(intent='continue_comparison',resolved_request='',
                                               reply='京东已打开，搜索完成。')
        self.runtime.conversation_message(self.id,{'text':'继续比较京东','request_id':'compare-then-fail'})
        failed=self.until(lambda t:t['status']=='ERROR')
        self.assertEqual(failed['side'],'TARGET')
        self.assertEqual(failed['error'],'测试：目标平台无法打开')
        self.assertEqual(failed['context']['guided']['step'],'search')
        self.assertIsNone(failed['conversation']['pending'])
        self.assertEqual(failed['conversation']['messages'][-1]['content'],
                         '已接收继续比价请求，将从另一平台的搜索开始。')
        self.assertNotIn('京东已打开',str(failed['conversation']))
        self.assertEqual(self.runtime._guide_search.call_count,1)

    def test_missing_comparison_invitation_is_a_normal_refusal(self):
        self.setup_intent();self.create();before=self.ready()
        fixtures.GuidedFlowTests.choose(self,before,'confirm_search')
        pick=self.until(lambda t:t['status']=='HUMAN_WAIT' and t['context']['guided']['step']=='pick')
        fixtures.GuidedFlowTests.choose(self,pick,'finish')
        done=self.until(lambda t:t['status']=='COMPLETED')
        context=copy.deepcopy(done['context']);context['guided']['result_actions']['buttons']=[]
        self.store.update_task(self.id,{'context':context})
        operations=list(self.bridge.operations);self.runtime._diagnose_async=Mock()
        self.intent.return_value['data'].update(intent='continue_comparison',resolved_request='',reply='马上打开京东。')
        self.runtime.conversation_message(self.id,{'text':'继续比较京东','request_id':'compare-no-action'})
        refused=self.until(lambda t:t['status']=='COMPLETED' and not t['conversation']['pending'])
        self.assertEqual(refused['result'],done['result'])
        self.assertEqual(refused['side'],'SOURCE')
        self.assertIn('当前没有可继续的另一平台',refused['conversation']['messages'][-1]['content'])
        self.assertEqual(self.bridge.operations,operations)
        self.assertIsNone(refused['error']);self.runtime._diagnose_async.assert_not_called()

    def test_modify_resets_quotes_requires_confirmation_and_deduplicates_request(self):
        self.setup_intent();self.create();self.ready()
        old=self.store.get_task(self.id);ctx=old['context'];ctx['platform_reports']={'source':{'platform':'JD','amount':299}}
        self.store.update_task(self.id,{'context':ctx,'input':{**old['input'],'url':'https://item.jd.com/old','requirements':'旧要求'},'result':{'amount':299}})
        self.intent.return_value['data'].update(intent='modify',resolved_request='手机 512G 两件',quantity=2,source_platform='JD')
        data={'text':'改成512G，两件，京东','request_id':'modify-1'}
        self.runtime.conversation_message(self.id,data);t=self.ready()
        self.assertEqual(t['input']['quantity'],2);self.assertEqual(t['input']['url'],'');self.assertEqual(t['input']['requirements'],'')
        self.assertIsNone(t['result']);self.assertNotIn('platform_reports',t['context'])
        self.assertEqual(t['conversation']['turns'][-1]['previous_result']['result']['amount'],299)
        n=len(t['conversation']['turns']);self.runtime.conversation_message(self.id,data)
        self.assertEqual(len(self.store.get_task(self.id)['conversation']['turns']),n)
        with self.assertRaises(ValueError):self.runtime.conversation_message(self.id,{**data,'text':'不同消息'})

    def test_new_task_cancels_parent_execution_and_links_new_id(self):
        self.setup_intent();self.create();self.ready()
        self.intent.return_value['data'].update(intent='new_task',resolved_request='咖啡机')
        self.store.update_task(self.id,{'result':{'amount':299}})
        parent=self.id;self.runtime.conversation_message(parent,{'text':'另外看看咖啡机','request_id':'new-1'})
        t=self.until(lambda t:t['conversation']['active_task_id']!=parent)
        new=t['conversation']['active_task_id'];self.assertEqual(t['status'],'CANCELLED')
        self.assertIsNone(t['manual_request']);self.assertNotIn(parent,self.runtime._queue)
        self.assertTrue(self.runtime._flag(parent)['cancelled'].is_set())
        with self.assertRaises(RuntimeError):self.runtime.control(parent,{'action':'resume'})
        child=self.until(lambda t:t['status']=='HUMAN_WAIT',new)
        self.assertEqual(child['conversation']['id'],parent);self.assertEqual(child['input']['text'],'咖啡机')
        self.assertEqual(self.intent.call_count,1)
        self.assertEqual(child['conversation']['turns'][-1]['previous_result']['result']['amount'],299)

    def test_parent_cancellation_precedes_publishing_the_replacement(self):
        self.setup_intent();parent=self.create();self.ready()
        self.intent.return_value['data'].update(intent='new_task',resolved_request='咖啡机')
        update=self.store.update_task
        published=[]
        def record_publication(task_id,changes):
            updated=update(task_id,changes)
            linked=(changes.get('conversation') or {}).get('active_task_id')
            if task_id==parent and linked and linked!=parent:
                # Store readers do not acquire the runtime condition. Capture
                # exactly the state visible when the new link is published,
                # without relying on scheduler timing or a longer polling wait.
                published.append((self.runtime._flag(parent)['cancelled'].is_set(),
                                  parent in self.runtime._queue))
            return updated
        self.store.update_task=record_publication
        self.runtime.conversation_message(parent,{'text':'另外看看咖啡机','request_id':'publication-order'})
        task=self.until(lambda t:t['conversation']['active_task_id']!=parent)
        self.until(lambda t:t['status']=='HUMAN_WAIT',task['conversation']['active_task_id'])
        self.assertEqual(published,[(True,False)])

    def test_new_task_does_not_relabel_completed_previous_result(self):
        self.setup_intent();self.create();self.ready()
        self.store.update_task(self.id,{'status':'COMPLETED','manual_request':None,'result':{'amount':299}})
        self.intent.return_value['data'].update(intent='new_task',resolved_request='咖啡机')
        self.runtime.conversation_message(self.id,{'text':'接着看咖啡机','request_id':'after-done'})
        t=self.until(lambda t:t['conversation']['active_task_id']!=self.id)
        self.assertEqual(t['status'],'COMPLETED');self.assertEqual(t['result']['amount'],299)

    def test_continue_task_restores_demand_invitation_without_confirming_or_researching(self):
        self.setup_intent();self.create();before=self.ready();self.demand.reset_mock()
        self.intent.return_value['data'].update(intent='continue_task',resolved_request='')
        self.runtime.conversation_message(self.id,{'text':'继续刚才的任务','request_id':'resume-demand'})
        t=self.until(lambda t:t['status']=='HUMAN_WAIT' and not t['conversation']['pending'])
        self.assertEqual(t['manual_request'],before['manual_request'])
        self.assertEqual(t['input'],before['input']);self.demand.assert_not_called()
        self.assertEqual(self.bridge.operations,[])
        self.assertEqual(t['conversation']['decision']['intent'],'continue_task')

    def test_continue_task_restores_paused_shop_invitation_without_replaying_search(self):
        self.setup_intent();self.create();before=self.ready()
        fixtures.GuidedFlowTests.choose(self,before,'confirm_search')
        pick=self.until(lambda t:t['status']=='HUMAN_WAIT' and t['context']['guided']['step']=='pick')
        self.runtime.control(self.id,{'action':'pause'});operations=list(self.bridge.operations);self.demand.reset_mock()
        self.intent.return_value['data'].update(intent='continue_task',resolved_request='')
        self.runtime.conversation_message(self.id,{'text':'恢复刚才那个','request_id':'resume-pick'})
        t=self.until(lambda t:t['status']=='HUMAN_WAIT' and not t['conversation']['pending'])
        self.assertEqual(t['manual_request']['id'],pick['manual_request']['id'])
        self.assertEqual(t['context']['guided']['step'],'pick')
        self.assertEqual(self.bridge.operations,operations);self.demand.assert_not_called()

    def test_continue_finished_task_only_explains_and_does_not_restart(self):
        self.setup_intent();self.create();self.ready()
        self.store.update_task(self.id,{'status':'COMPLETED','manual_request':None,'result':{'amount':299}})
        self.demand.reset_mock();self.intent.return_value['data'].update(intent='continue_task',resolved_request='')
        self.runtime.conversation_message(self.id,{'text':'继续','request_id':'resume-done'})
        t=self.until(lambda t:t['status']=='COMPLETED' and not t['conversation']['pending'])
        self.assertEqual(t['result']['amount'],299);self.demand.assert_not_called()
        self.assertIn('已结束',t['conversation']['messages'][-1]['content'])

    def test_cancel_while_interpreting_continue_cannot_restore_old_invitation(self):
        self.setup_intent();self.create();self.ready();self.demand.reset_mock()
        entered=threading.Event();release=threading.Event()
        reply=copy.deepcopy(self.intent.return_value);reply['data'].update(intent='continue_task',resolved_request='')
        self.intent.side_effect=lambda *a,**k:(entered.set(),release.wait(2),reply)[-1]
        self.runtime.conversation_message(self.id,{'text':'继续原任务','request_id':'late-continue'})
        self.assertTrue(entered.wait(1));self.runtime.control(self.id,{'action':'cancel'});release.set();time.sleep(.08)
        t=self.store.get_task(self.id);self.assertEqual(t['status'],'CANCELLED');self.assertIsNone(t['manual_request'])
        self.demand.assert_not_called()

    def test_latest_five_complete_rounds_exclude_pending_and_other_conversations(self):
        self.setup_intent();self.create();self.ready()
        t=self.store.get_task(self.id);c=t['conversation'];c['turns']=[{'id':str(i),'user':{'text':str(i)},'assistant':{'text':'a'+str(i)}} for i in range(8)]
        self.store.update_task(self.id,{'conversation':c});self.intent.return_value['data'].update(intent='answer',resolved_request='')
        self.runtime.conversation_message(self.id,{'text':'最新问题','request_id':'history-1'})
        self.until(lambda t:t['status']=='PAUSED')
        request=self.intent.call_args.args[2]
        self.assertEqual([h['user'] for h in request['history']],['3','4','5','6','7'])
        self.assertEqual(request['latest_message'],'最新问题')

    def test_new_message_supersedes_blocked_old_interpretation(self):
        self.setup_intent();self.create();self.ready();self.demand.reset_mock()
        entered=threading.Event();release=threading.Event();stale=copy.deepcopy(self.intent.return_value)
        stale['data'].update(intent='modify',resolved_request='旧修改')
        def blocked(*args,**kwargs):entered.set();release.wait(2);return stale
        self.intent.side_effect=blocked
        self.runtime.conversation_message(self.id,{'text':'改成旧规格','request_id':'old'})
        self.assertTrue(entered.wait(1))
        self.runtime.conversation_message(self.id,{'text':'不，改成新规格','request_id':'new'})
        self.intent.side_effect=None;self.intent.return_value['data'].update(intent='modify',resolved_request='新修改');release.set()
        t=self.ready();self.assertEqual(t['input']['text'],'新修改');self.assertEqual(self.demand.call_count,1)
        self.assertEqual(t['conversation']['turns'][-2]['state'],'superseded')




    def test_intent_failure_is_resumable_without_searching_or_losing_message(self):
        self.setup_intent('supplement','好的。','手机 256G');self.create();self.ready();self.demand.reset_mock()
        self.intent.side_effect=RuntimeError('暂时不可用')
        self.runtime.conversation_message(self.id,{'text':'要256G','request_id':'later'})
        t=self.until(lambda t:t['status']=='ERROR')
        self.assertIsNotNone(t['conversation']['pending']);self.demand.assert_not_called()
        self.intent.side_effect=None
        self.runtime.control(self.id,{'action':'resume'});self.ready()
        self.assertEqual(self.demand.call_count,1)


    def test_history_retains_interrupted_user_message_but_excludes_current_pending(self):
        conversation={'turns':[{'id':str(i),'user':{'text':str(i)},'assistant':{'text':'a'}} for i in range(6)]}
        conversation['turns'] += [
            {'id':'interrupted','user':{'text':'改成256G'},'state':'superseded'},
            {'id':'current','user':{'text':'还要白色'},'state':'interpreting'}]
        conversation['pending']={'turn_id':'current'}
        selected=history(conversation)
        self.assertEqual(len(selected),5)
        self.assertEqual(selected[-1],{'user':'改成256G','assistant':''})
        self.assertNotIn('还要白色',[t['user'] for t in selected])


    def test_history_keeps_bounded_old_price_facts_without_evidence(self):
        c={'turns':[{'id':'old','user':{'text':'x'*3000},'assistant':{'text':'y'*3000},
            'previous_result':{'input':{'text':'原来的256G手机'},'platform_reports':{
                'source':{'platform':'JD','purchase':{'baseline':{'status':'verified','amount_minor':25999}},
                    'offer_evidence':['huge-screenshot-reference']},
                'target':{'platform':'TAOBAO_FAMILY','purchase':{'baseline':{'status':'incomplete','amount_minor':None}}}}}}]}
        row=history(c)[0]
        self.assertEqual(len(row['user']),2000);self.assertEqual(len(row['assistant']),2000)
        self.assertEqual(row['previous_quote']['quotes'][0]['amount_minor'],25999)
        self.assertEqual(row['previous_quote']['quotes'][1]['status'],'incomplete')
        self.assertIn('不是当前报价',row['previous_quote']['scope'])
        self.assertNotIn('huge-screenshot-reference',str(row))


class IntentTransportTests(unittest.TestCase):
    import test_mobile_host as model_fixtures
    setUp=model_fixtures.ModelAdapterTests.setUp
    tearDown=model_fixtures.ModelAdapterTests.tearDown

    def test_doubao_receives_five_rounds_and_never_web_search(self):
        answer={'intent':'answer','reply':'已见京豆可抵2.59元。','resolved_request':'',
                'quantity':1,'source_platform':'AUTO','product_url':'','cancel_authorization':'not_requested'}
        self.responses.append(answer)
        from PIL import Image
        directory=self.store.data_dir/'tasks'/self.task['id'];directory.mkdir(parents=True,exist_ok=True)
        image=directory/'user-photo.png';Image.new('RGB',(8,8),'white').save(image)
        result=self.engine.call('demand',self.task['id'],{'subtask':'conversation_intent',
            'history':[{'user':str(i),'assistant':'a'} for i in range(10)],'latest_message':'京豆是多少？',
            'current_task':{},'observed_result':{},'initial':False,
            'clarification_policy':{'asked_rounds':1,'max_rounds':1}},images=[str(image)])
        sent=self.requests[0]
        self.assertFalse(sent['web_search']);self.assertEqual(len(sent['input']['history']),5)
        self.assertEqual(sent['response_mode'],'structure');self.assertEqual(result['data'],answer)
        self.assertTrue(sent['direct_image_result']);self.assertEqual(len(sent['images']),1)
        self.assertEqual(sent['input']['clarification_policy'],{'asked_rounds':1,'max_rounds':1})

    def test_intent_role_event_does_not_publish_unaccepted_model_action(self):
        answer={'intent':'continue_comparison','reply':'现在为您开启京东比价。','resolved_request':'',
                'quantity':1,'source_platform':'AUTO','product_url':'','cancel_authorization':'not_requested'}
        self.responses.append(answer)
        result=self.engine.call('demand',self.task['id'],{'subtask':'conversation_intent',
            'history':[],'latest_message':'继续京东比价','current_task':{},'observed_result':{},'initial':False})
        self.assertEqual(result['data'],answer)
        event=next(e for e in self.store.events(self.task['id']) if e['kind']=='ROLE_END')
        self.assertEqual(event['message'],'已理解你的消息，正在核对当前任务状态。')
        self.assertNotIn('开启京东',event['message'])

class WorkbenchPauseTests(unittest.TestCase):
    setUp=fixtures.GuidedFlowTests.setUp
    tearDown=fixtures.GuidedFlowTests.tearDown
    semantic_reader=fixtures.GuidedFlowTests.semantic_reader
    task=fixtures.GuidedFlowTests.task
    wait=fixtures.GuidedFlowTests.wait
    choose=fixtures.GuidedFlowTests.choose
    confirm_review=fixtures.GuidedFlowTests.confirm_review

    def test_returning_to_dp_pauses_shop_and_stale_callback_does_not_pause_new_task(self):
        import mobile_host
        from unittest.mock import patch
        self.task();self.wait('pick')
        with patch.object(mobile_host,'_host',{'runtime':self.runtime,'store':self.store}):
            import json
            response=json.loads(mobile_host.workbench_entered('wrong-task'))
            self.assertEqual(response['reason'],'task_changed')
            self.assertEqual(self.store.get_task(self.id)['status'],'HUMAN_WAIT')
            response=json.loads(mobile_host.workbench_entered(self.id))
            self.assertTrue(response['paused'])
            self.assertEqual(self.store.get_task(self.id)['status'],'PAUSED')
            self.assertFalse(json.loads(mobile_host.workbench_entered(self.id))['paused'])

    def test_demand_is_not_paused_by_opening_dp(self):
        import mobile_host,json
        from unittest.mock import patch
        self.task(confirm=False);self.wait('confirm_demand')
        with patch.object(mobile_host,'_host',{'runtime':self.runtime,'store':self.store}):
            self.assertFalse(json.loads(mobile_host.workbench_entered(self.id))['paused'])
        self.assertEqual(self.store.get_task(self.id)['status'],'HUMAN_WAIT')

class MessageApiTests(unittest.TestCase):
    setUp=fixtures.GuidedFlowTests.setUp
    tearDown=fixtures.GuidedFlowTests.tearDown
    semantic_reader=fixtures.GuidedFlowTests.semantic_reader
    setup_intent=ConversationTests.setup_intent
    create=ConversationTests.create
    ready=ConversationTests.ready
    until=ConversationTests.until

    def test_http_message_is_async_and_image_retry_is_idempotent(self):
        import base64, http.client, json, io
        from PIL import Image
        from server import make_server
        self.setup_intent();self.create();self.ready()
        self.intent.return_value['data'].update(intent='answer',resolved_request='')
        server=make_server(self.store,self.runtime,port=0)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        image=io.BytesIO();Image.new('RGB',(3,3),'white').save(image,format='PNG')
        body={'text':'看一下这张图','request_id':'image-retry','images':[{'name':'photo.png','type':'image/png',
                'data':base64.b64encode(image.getvalue()).decode()}]}
        def post(payload):
            connection=http.client.HTTPConnection('127.0.0.1',server.server_port)
            connection.request('POST','/api/tasks/'+self.id+'/messages',json.dumps(payload),{'Content-Type':'application/json'})
            response=connection.getresponse();status=response.status;data=json.loads(response.read());connection.close()
            return status,data
        try:
            status,data=post(body);self.assertEqual(status,202);self.assertEqual(data['task']['id'],self.id)
            self.until(lambda t:t['status']=='PAUSED')
            status,data=post(body);self.assertEqual(status,202)
            self.assertEqual(len(data['conversation']['turns']),2)
            images=list((self.store.data_dir/'tasks'/self.id).glob('message-*.png'))
            self.assertEqual(len(images),1)
            status,data=post({**body,'text':'different'});self.assertEqual(status,400)
            self.assertEqual(self.intent.call_count,1)
            self.store.set_task_archived(self.id,True)
            status,data=post({**body,'request_id':'archived-message'});self.assertEqual(status,409)
            self.assertEqual(data['error'],'conversation_conflict')
        finally:
            server.shutdown();server.server_close();thread.join()
