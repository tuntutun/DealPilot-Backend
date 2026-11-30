"""Offer drawer continuity and bounded text matching from the 0.5.86 incident."""
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'app/src/main/python'),str(ROOT/'kernel/DealPilot-Backend'),str(ROOT/'kernel/DealPilot-Algorithm')]
import guided_offer_surface as viewer
from guided_offer_scan import OfferScan
from guided_offer_proof import read_offers
from guided_offer_regions import texts_match
from test_jd_offer_evidence import TabRuntime

DATA=json.loads((ROOT/'tests/fixtures/offer-read-087.json').read_text())['pages']


class OfferReadReplayTests(unittest.TestCase):
    def test_real_gift_and_financing_typography_keeps_full_terms_without_cash_saving(self):
        page=DATA[0]
        facts,_=read_offers({},page['records'],page['offers'],page['ref'],page)
        rows={r['label']:r for r in facts['offers']}
        self.assertFalse(rows['下单享赠品']['checks'])
        payment=rows['国家贴息白条12期免息']
        self.assertIsNone(payment['amount_minor'])
        self.assertEqual(payment['benefit_basis'],'financing_fee')
        self.assertIn('665.04',payment['text'])
        self.assertEqual(payment['application'],'conditional')

    def test_consumption_coupon_name_ocr_error_does_not_discard_exact_amounts(self):
        page=DATA[1]
        facts,_=read_offers({},page['records'],page['offers'],page['ref'],page)
        row=next(r for r in facts['offers'] if r['label']=='家电数码消费券')
        self.assertEqual((row['amount_minor'],row['threshold_minor']),(50000,500000))
        self.assertFalse(row['checks'])
        self.assertEqual(row['evidence_ref'],page['ref'])
        self.assertEqual(row['application'],'conditional')

    def test_name_tolerance_cannot_change_money_eligibility_or_negation(self):
        raw='满5000元减500元家电教码消费券'
        self.assertTrue(texts_match('满5000元减500元家电数码消费券',raw))
        for claim in ['满500元减500元家电数码消费券','满5000元减50元家电数码消费券',
                      '满5000元减500元家电数码消费券已使用','满5000元减500元会员家电数码消费券']:
            self.assertFalse(texts_match(claim,raw),claim)
        self.assertFalse(texts_match('满5000元减500元家电数码消费券可用',raw+'不可用'))
        self.assertFalse(texts_match('最高省息费665.04元','最高省息费66504元'))
        for left,right in [('仅限新客','仅限老客'),('限首次使用','限再次使用'),('无使用门槛','有使用门槛')]:
            self.assertFalse(texts_match(raw+left,raw+right))

    def test_unmatched_coupon_numbers_remain_pending(self):
        page=copy.deepcopy(DATA[1])
        for row in page['records']:
            row['text']=row['text'].replace('减500元','减50元')
        facts,_=read_offers({},page['records'],page['offers'],page['ref'],page)
        self.assertFalse(any(r['label']=='家电数码消费券' and not r['checks'] for r in facts['offers']))

    def test_real_plus_section_is_same_drawer_without_coupon_keyword(self):
        page=DATA[2]
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'viewer.png'
            im=Image.new('RGB',(1280,2772),(90,90,90));draw=ImageDraw.Draw(im)
            draw.rectangle((0,453,1279,2719),fill='white')
            draw.rectangle((690,685,732,692),fill=(255,20,55));im.save(path)
            frame={**page,'observation_id':page['ref'],'screenshot_path':str(path)}
            observation={'package':'com.jingdong.app.mall','targets':[],'width':1280,'height':2772}
            bound=viewer.bind(observation,frame,page['records'])
            self.assertEqual(bound['offer_surface']['name'],'京东优惠明细')
            self.assertEqual(viewer.tabs(bound,frame,page['records'])['selected'],'开通立享')
            for records in ([r for r in page['records'] if r['text']!='X'],
                            [*page['records'],{'text':'京东验证','bounds':[100,800,400,850]}]):
                self.assertIsNone(viewer.identify(observation,frame,records))

    def test_more_expands_only_short_label_inside_saved_offer_drawer(self):
        observation={'offer_surface':{'ref':'f','bounds':[0,450,1280,2700]}}
        for text in ['查看更多(1) <','查看更多（2）','查看更多']:
            row={'text':text,'bounds':[544,2361,777,2397]}
            action=viewer.expand(observation,[row],[])
            self.assertEqual(action['target_text'],'查看更多')
            self.assertEqual(action['visual_offer_ref'],'f')
            self.assertIsNone(viewer.expand(observation,[row],['查看更多']))
        for text in ['查看更多商品','查看更多并领券','查看更多开通','查看更多(1)购买']:
            self.assertIsNone(viewer.expand(observation,[{'text':text,'bounds':[544,2361,777,2397]}],[]))
        self.assertIsNone(viewer.expand(observation,[{'text':'查看更多(1)','bounds':[10,100,300,140]}],[]))

    def test_scroll_to_membership_does_not_abort_other_tabs(self):
        class MembershipRuntime(TabRuntime):
            def _frame_words(self,frame):
                if frame['observation_id'].startswith('开通立享'):
                    return DATA[2]['records']
                return self.records
            def _guide_action(self,*args,**kwargs):
                result=super()._guide_action(*args,**kwargs)
                if args[4].get('type')=='swipe' and self.active=='可再享优惠':
                    self.active='开通立享'
                return result
        with tempfile.TemporaryDirectory() as folder:
            runtime=MembershipRuntime(folder)
            context={'guided':{'query':'商品','platform':'JD'}}
            scan=OfferScan(runtime,'task',context,1);scan.package='com.jingdong.app.mall'
            frame=runtime.frames[runtime.active]
            observation=viewer.bind(runtime._guide_read(),frame,runtime.records)
            with patch('guided_pages.page',return_value='OFFER_PANEL'),patch('guided_pages.at_bottom',return_value=True):
                scan.browse(observation,'优惠',frame)
            coverage=scan.tab_coverage['优惠']
            self.assertEqual(set(coverage['visited']),set(viewer.OFFER_TABS))
            self.assertFalse(any('页面已切换' in issue for issue in scan.issues))
            self.assertTrue(any(row.get('tab')=='开通立享' for row in context['guided']['offer_evidence']))
            self.assertFalse(any(a.get('target_text') in {'立即开通','一键开通'} for a in runtime.actions))

    def test_each_tab_has_its_own_more_action_and_failed_expansion_stays_partial(self):
        for accepts in (True,False):
            with self.subTest(accepts=accepts),tempfile.TemporaryDirectory() as folder:
                class MoreRuntime(TabRuntime):
                    def __init__(self,folder):
                        super().__init__(folder);self.opened=[]
                        self.records.append({'text':'查看更多(1)','bounds':[540,2300,780,2350]})
                    def _guide_action(self,*args,**kwargs):
                        action=args[4]
                        if action.get('target_text')=='查看更多':
                            self.opened.append(self.active)
                            self.actions.append(action)
                            return accepts
                        return super()._guide_action(*args,**kwargs)
                runtime=MoreRuntime(folder);context={'guided':{'query':'商品','platform':'JD'}}
                scan=OfferScan(runtime,'task',context,1);scan.package='com.jingdong.app.mall'
                frame=runtime.frames[runtime.active]
                observation=viewer.bind(runtime._guide_read(),frame,runtime.records)
                with patch('guided_pages.page',return_value='OFFER_PANEL'),patch('guided_pages.at_bottom',return_value=True):
                    scan.browse(observation,'优惠',frame)
                self.assertCountEqual(runtime.opened,viewer.OFFER_TABS)
                # A sent tap without changed pixels does not prove expansion.
                self.assertEqual(scan.tab_coverage['优惠']['completed'],[])
                self.assertNotIn('优惠',scan.completed_routes)


if __name__=='__main__':unittest.main()
