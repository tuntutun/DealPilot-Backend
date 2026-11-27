"""A purchase goal gets one clarification; explicit start searches, never purchases."""
import copy
import threading
import time
import unittest

import test_guided_shopping as flow
import test_conversation_intent as conversations
from conversation_intent import explicit_search_start, demand_decision


class DemandClarificationTests(unittest.TestCase):
    setUp = conversations.ConversationTests.setUp
    tearDown = conversations.ConversationTests.tearDown
    semantic_reader = conversations.ConversationTests.semantic_reader
    setup_intent = conversations.ConversationTests.setup_intent
    create = conversations.ConversationTests.create
    until = conversations.ConversationTests.until
    ready = conversations.ConversationTests.ready

    def clarification(self, request='手机 256G'):
        # The first message goes to the demand card; an optional question comes from
        # a later message the intent model reads.
        self.setup_intent('clarify', '有预算偏好吗？', request)
        self.create()
        self.ready()
        self.demand.reset_mock()
        self.runtime.conversation_message(self.id,{'text':'想买个手机','request_id':'ask'})
        return self.until(lambda t:t['status']=='HUMAN_WAIT' and not t['conversation']['pending']
                          and t['manual_request']['type']=='conversation_clarification')

    def pick(self):
        return self.until(lambda t:t['status']=='HUMAN_WAIT' and t['context']['guided']['step']=='pick')

    def send(self, text, intent='continue_task', request='', request_id='next'):
        self.intent.return_value['data'].update(intent=intent,resolved_request=request,reply='原来的澄清问题')
        return self.runtime.conversation_message(self.id,{'text':text,'request_id':request_id})

    def test_no_more_details_after_clarification_searches_once_without_second_confirmation(self):
        self.clarification()
        self.send('不用补充，直接开始')
        task=self.pick()
        self.assertEqual(task['input']['text'],'手机 256G')
        self.assertEqual(task['conversation']['decision']['intent'],'start_search')
        self.assertEqual(self.demand.call_count,1)
        self.assertTrue(self.demand.call_args.args[2]['web_search'])
        self.assertEqual(self.intent.call_args.args[2]['clarification_policy']['asked_rounds'],1)
        self.assertEqual(task['conversation']['active_task_id'],self.id)
        # Only the first message's card; the answered question does not bring another.
        self.assertEqual(sum(e['kind']=='GUIDED_HANDOFF' and e['data'].get('step')=='confirm_demand'
                             for e in self.store.events(self.id)),1)
        self.assertNotIn('ADD_SELECTED_SKU',self.bridge.operations)
        self.assertNotIn('OPEN_CART',self.bridge.operations)
        self.runtime.conversation_message(self.id,{'text':'不用补充，直接开始','request_id':'next'})
        self.assertEqual(self.demand.call_count,1)

    def test_second_optional_question_uses_answered_constraints_instead(self):
        self.clarification()
        self.send('3000元以内','clarify','手机 256G，预算3000元以内')
        task=self.pick()
        self.assertIn('3000元以内',task['input']['text'])
        self.assertNotIn('原来的澄清问题',task['conversation']['messages'][-1]['content'])
        self.assertEqual(task['conversation']['demand_preparation']['asked_rounds'],1)
        self.assertEqual(self.demand.call_count,1)

    def test_first_explicit_start_skips_optional_questions_and_demand_card(self):
        self.setup_intent()
        self.id=self.store.create_task({'text':'手机 256G，直接开始','url':'','images':[],
            'quantity':1,'source_platform':'AUTO','conversation_mode':True})['id']
        self.runtime.submit(self.id)
        task=self.pick()
        self.intent.assert_not_called()
        self.assertEqual(self.demand.call_count,1)
        self.assertTrue(self.demand.call_args.args[2]['web_search'])
        self.assertEqual(task['conversation']['decision']['intent'],'start_search')

    def test_missing_product_is_not_invented_from_a_start_command(self):
        self.setup_intent('start_search','开始','')
        self.id=self.store.create_task({'text':'直接开始','url':'','images':[],
            'quantity':1,'source_platform':'AUTO','conversation_mode':True})['id']
        self.runtime.submit(self.id)
        task=self.until(lambda t:t['status']=='HUMAN_WAIT')
        self.assertIn('还缺少要购买的商品',task['manual_request']['instructions'])
        self.demand.assert_not_called()
        self.assertEqual(self.bridge.operations,[])
        self.send('不补充')
        task=self.until(lambda t:t['status']=='HUMAN_WAIT' and not t['conversation']['pending'])
        self.assertIn('商品',task['manual_request']['instructions'])
        self.demand.assert_not_called()
        self.assertEqual(self.bridge.operations,[])

    def test_supplying_the_missing_product_answers_the_only_required_question(self):
        self.clarification('')
        self.send('想买冰箱','new_task','冰箱')
        task=self.pick()
        self.assertEqual(task['input']['text'],'冰箱')
        self.assertEqual(task['conversation']['active_task_id'],self.id)
        self.assertEqual(self.demand.call_count,1)
        self.assertTrue(self.demand.call_args.args[2]['web_search'])

    def test_short_direct_command_can_correct_a_repeated_clarify_decision(self):
        self.clarification('冰箱，京东，2台')
        task=self.store.get_task(self.id)
        prep=task['conversation']['demand_preparation']
        prep['known_input'].update(quantity=2,source_platform='JD')
        self.store.update_task(self.id,{'conversation':task['conversation']})
        self.bridge.platform=flow.JD
        self.send('按现有条件搜索','clarify','')
        task=self.pick()
        self.assertEqual(task['input']['quantity'],2)
        self.assertEqual(task['input']['source_platform'],'JD')
        self.assertEqual(task['input']['text'],'冰箱，京东，2台')

    def test_existing_demand_card_accepts_direct_start_without_another_card(self):
        self.setup_intent();self.create();self.ready()
        self.demand.reset_mock()
        self.send('直接开始')
        self.pick()
        self.assertEqual(self.demand.call_count,1)
        self.assertTrue(self.demand.call_args.args[2]['web_search'])

    def test_start_search_cannot_skip_existing_product_selection_invitation(self):
        self.setup_intent();self.create();review=self.ready()
        flow.GuidedFlowTests.choose(self,review,'confirm_search')
        before=self.pick();operations=list(self.bridge.operations)
        self.demand.reset_mock()
        self.send('直接开始','start_search','手机 256G')
        task=self.until(lambda t:t['status']=='HUMAN_WAIT' and not t['conversation']['pending'])
        self.assertEqual(task['manual_request'],before['manual_request'])
        self.assertEqual(task['context']['guided']['step'],'pick')
        self.assertEqual(self.bridge.operations,operations)
        self.demand.assert_not_called()

    def test_answer_about_clarification_does_not_imply_search(self):
        self.clarification()
        self.send('为什么需要预算？','answer','')
        self.until(lambda t:t['status']=='PAUSED' and not t['conversation']['pending'])
        self.demand.assert_not_called()
        self.assertEqual(self.bridge.operations,[])

    def test_clarification_during_product_selection_is_not_a_new_demand_handoff(self):
        self.setup_intent();self.create();review=self.ready()
        flow.GuidedFlowTests.choose(self,review,'confirm_search')
        self.pick();operations=list(self.bridge.operations);self.demand.reset_mock()
        self.send('你说的是哪个？','clarify','')
        self.until(lambda t:t['status']=='HUMAN_WAIT' and not t['conversation']['pending'])
        self.send('直接开始','start_search','手机 256G',request_id='after-shop-question')
        task=self.until(lambda t:t['status']=='HUMAN_WAIT' and not t['conversation']['pending'])
        self.assertEqual(task['context']['guided']['step'],'pick')
        self.assertEqual(self.bridge.operations,operations)
        self.demand.assert_not_called()

    def test_cancel_during_start_interpretation_discards_late_search_decision(self):
        self.clarification()
        entered=threading.Event();release=threading.Event()
        reply=copy.deepcopy(self.intent.return_value)
        reply['data'].update(intent='start_search',resolved_request='手机 256G')
        self.intent.side_effect=lambda *a,**k:(entered.set(),release.wait(2),reply)[-1]
        self.runtime.conversation_message(self.id,{'text':'直接开始','request_id':'cancel-start'})
        self.assertTrue(entered.wait(1));self.runtime.control(self.id,{'action':'cancel'})
        release.set();time.sleep(.08)
        self.assertEqual(self.store.get_task(self.id)['status'],'CANCELLED')
        self.demand.assert_not_called()
        self.assertEqual(self.bridge.operations,[])

    def test_pause_during_research_never_opens_the_shopping_app_on_late_reply(self):
        self.setup_intent('start_search','开始检索','手机')
        entered=threading.Event();release=threading.Event();reply=self.demand.return_value
        self.demand.side_effect=lambda *a,**k:(entered.set(),release.wait(2),reply)[-1]
        self.create();self.assertTrue(entered.wait(1))
        self.runtime.control(self.id,{'action':'pause'});release.set();time.sleep(.08)
        self.assertEqual(self.store.get_task(self.id)['status'],'PAUSED')
        self.assertEqual(self.bridge.operations,[])

    def test_mate90_normal_first_message_retains_one_review_and_one_web_search(self):
        self.setup_intent()
        self.id=self.store.create_task({'text':'购买最新的华为mate90手机','url':'','images':[],
            'quantity':1,'source_platform':'AUTO','conversation_mode':True})['id']
        self.runtime.submit(self.id);self.ready()
        self.intent.assert_not_called()
        self.assertEqual(self.demand.call_count,1)
        self.assertTrue(self.demand.call_args.args[2]['web_search'])
        self.assertEqual(self.bridge.operations,[])


class ExplicitStartTests(unittest.TestCase):
    def test_short_start_commands_and_negations_are_distinct(self):
        for text in ('直接开始','不用补充，直接开始','不补充','按现有条件搜索','请直接搜吧',
                     '开始吧','继续搜索','那就开始吧','按你建议','就按你的建议来','随便'):
            self.assertTrue(explicit_search_start(text),text)
        for text in ('不要直接开始','为什么直接开始？','不补充也能搜索吗？','先不要搜索','继续刚才那个'):
            self.assertFalse(explicit_search_start(text),text)

    def test_optional_decline_after_one_question_keeps_goal_without_inventing_brand(self):
        policy={'preparing':True,'asked_rounds':1,'waiting_for_clarification':True,
                'known_request':'冰箱，2台','known_input':{'quantity':2,'source_platform':'AUTO','product_url':''}}
        decision={'intent':'clarify','resolved_request':'','reply':'请补充商品或品牌',
                  'quantity':1,'source_platform':'AUTO','product_url':''}
        for text in ('按你建议','随便','开始吧','继续搜索','没有其他要求'):
            with self.subTest(text=text):
                result=demand_decision(decision,policy,text)
                self.assertEqual(result['intent'],'start_search')
                self.assertEqual(result['resolved_request'],'冰箱，2台')
                self.assertEqual(result['quantity'],2)
        for text in ('换另一个吧','那个牌子的吧','不要搜索'):
            with self.subTest(text=text):
                result=demand_decision(decision,policy,text)
                self.assertEqual(result['intent'],'clarify')
                self.assertEqual(result['resolved_request'],'')
        missing={**policy,'known_request':'','known_input':{}}
        self.assertEqual(demand_decision(decision,missing,'随便')['intent'],'clarify')


if __name__=='__main__':unittest.main()
