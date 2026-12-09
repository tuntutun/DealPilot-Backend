import copy
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'app/src/main/python'), str(ROOT/'kernel/DealPilot-Backend'), str(ROOT/'kernel/DealPilot-Algorithm')]
import offer_interpretation as output
import guided_interpretation as jobs
from offer_rule_retrieval import retrieve


def fixture():
    return json.loads((ROOT/'tests/fixtures/offer-interpretation-087.json').read_text())


def answer(data):
    return {'identity': {'status': 'unknown', 'reason': '勾选商品明细待核实'}, 'rows': [
        {'source_ids': [s['id']], 'title': s['title'], 'description': '已读取此项优惠，适用条件待核实。',
         'condition': ''} for s in data['sources']]}


class InterpretationTests(unittest.TestCase):
    def test_real_capture_dedupes_reward_but_never_subtracts_it(self):
        report=fixture(); before=copy.deepcopy(report); data=output.build(report)
        self.assertEqual(report,before)
        self.assertEqual(data['baseline']['amount_minor'],699800)
        self.assertEqual(data['baseline']['savings_minor'],50000)
        beans=[s for s in data['sources'] if s.get('reward',{}).get('unit')=='京豆']
        self.assertEqual(len(beans),1)
        self.assertEqual(len(beans[0]['evidence_refs']),4)
        self.assertEqual(beans[0]['rule_reference_value']['amount_minor'],239)
        self.assertIsNone(data['additional_savings_minor'])
        applied=[s for s in data['sources'] if s['section']=='applied']
        self.assertEqual(len(applied),1)
        self.assertIn('政府补贴',applied[0]['title'])

    def test_saving_requires_current_cart_label_and_decimal_agreement(self):
        for change in ({'evidence_ref':'older'}, {'amount_minor':5000}, {'text':'共减¥50.00'}, {'text':'最高可减¥500.00'}):
            r=fixture(); r['cart']['threshold_promotions']['discount_summary'][0].update(change)
            self.assertIsNone(output.build(r)['baseline']['savings_minor'])
        r=fixture(); r['purchase']['baseline']['status']='pending'
        self.assertIsNone(output.build(r)['baseline']['amount_minor'])
        self.assertIsNone(output.build(r)['baseline']['savings_minor'])

    def test_deduplication_retains_distinct_scope_direction_and_conditions(self):
        row=fixture()['purchase']['offer_ledger'][0]
        for changed in ({'product':'另一商品'}, {'shop':'另一店铺'}, {'scope':'SHOP'},
                        {'applied_in':'cart'}, {'source_text':row['source_text'].replace('239','238')},
                        {'source_text':row['source_text'].replace('不参与','参与')},
                        {'reward':{**row['reward'],'direction':'redeemed'}}):
            a={**row,'shop':'京东自营'}; b={**a,**changed}
            self.assertFalse(output.same_offer(a,b),changed)

    def test_role_cannot_introduce_money_omit_offer_or_reuse_source(self):
        data=output.build(fixture())
        for mutate in (lambda a:a['rows'][0].update(description='保证到账'),
                       lambda a:a['rows'][0].update(description='再省9999元'),
                       lambda a:a['rows'].append(copy.deepcopy(a['rows'][0]))):
            value=answer(data); mutate(value)
            result=output.validate(value,data)
            self.assertTrue(result['rejected_rows'])
            self.assertEqual(result['baseline'],data['baseline'])
            self.assertEqual(len(result['rows']),len(data['sources']))
            self.assertEqual(len({tuple(row['source_ids']) for row in result['rows']}),len(result['rows']))
            self.assertNotIn('保证到账',' '.join(row['description'] for row in result['rows']))
            self.assertNotIn('9999',' '.join(row['description'] for row in result['rows']))
        valid=output.validate(answer(data),data)
        self.assertEqual(valid['baseline'],data['baseline'])
        self.assertTrue(any('特殊渠道' in s for s in valid['rows'][0]['source_conditions']))
        self.assertIn('最高',valid['rows'][0]['source_conditions'][0])

    def test_rule_filters_and_unknowns(self):
        self.assertEqual(retrieve('TAOBAO_FAMILY','京豆','2026-12-01'),[])
        self.assertEqual(retrieve('JD','京豆','2026-11-30'),[])
        self.assertEqual(retrieve('JD','京豆','2027-01-09'),[])
        self.assertEqual(retrieve('JD','天猫积分','2026-12-01'),[])
        rule=retrieve('JD','京豆','2026-12-01')[0]
        self.assertIsNone(rule['effective_to'])
        self.assertIn('政府补贴',rule['text'])

    def test_fingerprint_does_not_depend_on_its_own_output(self):
        report=fixture(); digest=output.fingerprint(report)
        report['interpretation']=output.fallback(output.build(report))
        self.assertEqual(output.fingerprint(report),digest)
        with patch.object(output,'retrieve',return_value=[]):
            self.assertEqual(output.fingerprint(report),digest)
        report['cart_frame_ref']='different'
        self.assertNotEqual(output.fingerprint(report),digest)

    def test_point_reference_uses_exact_platform_and_explicit_unit(self):
        report = fixture()
        report['purchase']['offer_ledger'] = [{
            'label': '测试积分', 'text': '购后预计返40测试积分',
            'verification': 'image_verified', 'benefit_type': 'points',
            'reward': {'unit': '测试积分', 'quantity': 40, 'direction': 'earn'},
            'evidence_refs': ['test-offer'],
        }]
        # Synthetic rules exercise the adapter; no new platform rate is published.
        rules = [
            {'id': 'test-jd', 'platform': 'JD', 'point_unit': '测试积分', 'rate_minor_per_point': 3},
            {'id': 'test-tb', 'platform': 'TAOBAO_FAMILY', 'point_unit': '测试积分', 'rate_minor_per_point': 9},
            {'id': 'test-other-unit', 'platform': 'JD', 'point_unit': '另一积分', 'rate_minor_per_point': 7},
        ]
        with patch.object(output, 'retrieve', return_value=rules):
            data = output.build(report)
        reference = data['sources'][0]['rule_reference_value']
        self.assertEqual(reference['amount_minor'], 120)
        self.assertEqual(reference['rule_id'], 'test-jd')
        self.assertEqual(data['baseline']['amount_minor'], 699800)
        self.assertIsNone(data['additional_savings_minor'])

    def test_missing_ambiguous_or_invalid_point_rule_does_not_invent_value(self):
        rule = {'id': 'test-jd', 'platform': 'JD', 'point_unit': '京豆', 'rate_minor_per_point': 1}
        variants = [[], [{**rule, 'platform': 'TAOBAO_FAMILY'}],
                    [{**rule, 'point_unit': '淘金币'}],
                    [{k: v for k, v in rule.items() if k != 'point_unit'}],
                    [{**rule, 'rate_minor_per_point': True}],
                    [{**rule, 'rate_minor_per_point': -1}],
                    [rule, {**rule, 'id': 'conflicting-rule', 'rate_minor_per_point': 2}]]
        for rules in variants:
            with self.subTest(rules=rules), patch.object(output, 'retrieve', return_value=rules):
                beans = [s for s in output.build(fixture())['sources']
                         if s.get('reward', {}).get('unit') == '京豆']
                self.assertEqual(len(beans), 1)
                self.assertNotIn('rule_reference_value', beans[0])

    def test_taobao_points_have_no_reference_rate_until_a_rule_is_verified(self):
        report = fixture()
        report['platform'] = 'TAOBAO_FAMILY'
        report['purchase']['offer_ledger'] = [{
            'label': '淘金币', 'text': '预计返500淘金币', 'verification': 'image_verified',
            'benefit_type': 'points', 'reward': {'unit': '淘金币', 'quantity': 500, 'direction': 'earn'},
            'evidence_refs': ['test-offer'],
        }]
        report['cart_observed_at'] = '2026-12-08T10:00:00Z'
        report['purchase']['baseline']['observed_at'] = '2026-12-08T10:00:00Z'
        data = output.build(report)
        self.assertEqual(data['rules'], [])
        self.assertNotIn('rule_reference_value', data['sources'][0])
        self.assertEqual(data['baseline']['amount_minor'], 699800)


class MemoryStore:
    def __init__(self,path,report):
        self.data_dir=Path(path); self.events=[]
        self.task={'id':'t','status':'COMPLETED','context':{'offer_interpretation_enabled':True,
            'platform_reports':{'source':report}},'result':{'platform_reports':{'source':report}}}
    def get_task(self, task_id): return copy.deepcopy(self.task)
    def update_task(self, task_id, patch): self.task.update(copy.deepcopy(patch)); return self.get_task(task_id)
    def event(self,*args,**kwargs): self.events.append((args,kwargs))


class BackgroundTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.store=MemoryStore(self.temp.name,fixture()); self.queued=[]
        self.engine=Mock()
        self.engine.call.side_effect=lambda role,task,payload,**kw:{'data':answer(payload)}
        self.runtime=SimpleNamespace(store=self.store,engine=self.engine,_condition=threading.RLock(),
            _stopping=threading.Event(),_submit_background=lambda fn,*args,**kw:self.queued.append((fn,args)))
    def tearDown(self): self.temp.cleanup()
    def flush(self):
        fn,args=self.queued.pop(0); fn(*args)
    def test_result_reentry_calls_once_and_never_moves_device(self):
        jobs.resume(self.runtime,'t'); jobs.resume(self.runtime,'t')
        self.assertEqual(len(self.queued),1); self.flush(); jobs.resume(self.runtime,'t')
        self.engine.call.assert_called_once()
        result=self.store.task['result']['platform_reports']['source']['interpretation']
        self.assertEqual(result['state'],'ready'); self.assertEqual(result['baseline']['amount_minor'],699800)
        self.assertEqual(result['identity']['status'],'unknown')
    def test_waits_for_all_saved_readings(self):
        self.store.task['context']['guided_readings']={'source':{'offers':{'state':'pending'}}}
        jobs.resume(self.runtime,'t'); self.assertFalse(self.queued)
        self.store.task['context']['guided_readings']['source']['offers']['state']='partial'
        jobs.resume(self.runtime,'t'); self.assertEqual(len(self.queued),1)
    def test_rule_diagnostics_are_logged_once_without_blocking_output(self):
        jobs.resume(self.runtime, 't'); jobs.resume(self.runtime, 't')
        events = [fields['data'] for args, fields in self.store.events if args[1] == 'OFFER_RULE_RETRIEVAL']
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]['status'], 'matched')
        self.assertEqual(events[0]['rule_ids'], ['jd.beans.redemption.20261201'])
        self.assertEqual(len(self.queued), 1)
        self.assertNotIn('rule_diagnostics', self.queued[0][1][-1])
    def test_rule_log_failure_keeps_quote_and_still_queues_output(self):
        with patch.object(self.store, 'event', side_effect=RuntimeError('diagnostic unavailable')):
            jobs.resume(self.runtime, 't')
        self.assertEqual(len(self.queued), 1)
        result = self.store.task['result']['platform_reports']['source']['interpretation']
        self.assertEqual(result['baseline']['amount_minor'], 699800)
        self.assertEqual(result['baseline']['savings_minor'], 50000)
    def test_changed_cart_cannot_receive_stale_output(self):
        jobs.resume(self.runtime,'t')
        self.store.task['context']['platform_reports']['source']['cart_frame_ref']='new-cart'
        self.flush(); self.engine.call.assert_not_called()
        jobs.resume(self.runtime,'t'); self.assertEqual(len(self.queued),1)
    def test_mid_call_cancellation_does_not_write_result(self):
        def cancel(*args,**kwargs):
            self.store.task['status']='CANCELLED'
            return {'data':answer(args[2])}
        self.engine.call.side_effect=cancel
        jobs.resume(self.runtime,'t'); self.flush()
        self.assertEqual(self.store.task['status'],'CANCELLED')
        self.assertNotEqual(self.store.task['context']['offer_interpretations']['source']['result']['state'],'ready')
    def test_timeout_falls_back_without_repeating_or_changing_quote(self):
        self.engine.call.side_effect=TimeoutError('timeout')
        jobs.resume(self.runtime,'t'); self.flush(); jobs.resume(self.runtime,'t')
        self.engine.call.assert_called_once()
        result=self.store.task['result']['platform_reports']['source']['interpretation']
        self.assertEqual(result['state'],'fallback'); self.assertEqual(result['baseline']['amount_minor'],699800)
    def test_restart_and_old_tasks_do_not_mass_replay(self):
        jobs.resume(self.runtime,'t'); self.runtime._interpretation_jobs.clear()
        jobs.resume(self.runtime,'t')
        self.assertEqual(len(self.queued),1)
        self.assertEqual(self.store.task['context']['offer_interpretations']['source']['result']['state'],'fallback')
        self.store.task['context'].pop('offer_interpretation_enabled')
        self.store.task['context'].pop('offer_interpretations')
        jobs.resume(self.runtime,'t'); self.assertEqual(len(self.queued),1)


class FinishedFlowTests(unittest.TestCase):
    """Exercise the real completion hook with interpretation enabled."""
    def test_real_finish_releases_phone_while_editor_is_still_running(self):
        import test_comparison_completion as completion
        import time
        harness=completion.ComparisonCompletionTests()
        harness.setUp()
        release=threading.Event(); started=threading.Event()
        try:
            harness.engine.supports_offer_interpretation=True
            def delayed(role, task_id, payload, **kwargs):
                self.assertEqual(role,'offer_interpreter')
                started.set(); release.wait(2)
                return {'data':answer(payload)}
            harness.engine.call.side_effect=delayed
            done=harness.finish(harness.make_task(side='SOURCE'))
            self.assertTrue(started.wait(1))
            self.assertEqual(done['status'],'COMPLETED')
            self.assertEqual(harness.runtime._device_status['owner'],'NONE')
            self.assertFalse(done['context']['guided']['cart_observing'])
            release.set()
            for _ in range(100):
                task=harness.store.get_task(harness.id)
                result=task['result']['platform_reports']['source'].get('interpretation',{})
                if result.get('state')=='ready': break
                time.sleep(.01)
            self.assertEqual(result['state'],'ready')
            self.assertEqual(task['context']['guided']['step'],'result')
            self.assertEqual(task['status'],'COMPLETED')
            self.assertEqual(harness.bridge.operations,[])
            harness.engine.call.assert_called_once()
        finally:
            release.set(); harness.tearDown()


if __name__=='__main__': unittest.main()
