"""Replay the actual b9 cart drawer, including its uncorrected ML Kit title."""
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from PIL import Image

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'app/src/main/python'),str(ROOT/'kernel/DealPilot-Backend'),str(ROOT/'kernel/DealPilot-Algorithm')]
import guided_offer_surface as viewer
import guided_pages as pages
from guided_offer_scan import OfferScan
from guided_offer_proof import read_offers
from dealpilot_algorithm.purchase import purchase_report

FIXTURES=ROOT/'tests/fixtures/cart-amount-060'
OCR=json.loads((FIXTURES/'ocr.json').read_text())


class CartAmountDrawerTests(unittest.TestCase):
    def setUp(self):
        self.words=copy.deepcopy(OCR['records'])
        self.frame={key:OCR[key] for key in ('width','height','observation_id')}
        self.frame.update(screenshot_path=str(FIXTURES/'amount-details.png'),screenshot_url='/artifacts/cart/amount-details.png')
        self.observation={'package':'com.taobao.taobao','width':1280,'height':2772,'targets':[],
                          'cart_offer_probe':True}

    def bound(self, words=None, **changes):
        return viewer.bind({**self.observation,**changes},self.frame,self.words if words is None else words)

    def altered(self, original, **changes):
        return [{**row,**changes} if row['text']==original else row for row in self.words]

    def test_actual_cart_amount_title_and_modal_boundary_bind_before_native_cart(self):
        before=copy.deepcopy(self.words)
        bound=self.bound()
        surface=bound['offer_surface']
        self.assertEqual(surface['name'],'金额明细')
        self.assertEqual(surface['kind'],'cart_amount_breakdown')
        self.assertEqual(surface['ref'],OCR['observation_id'])
        self.assertEqual(surface['bounds'],[0,490,1280,2590])
        self.assertEqual(surface['heading_bounds'],[522,560,758,617])
        self.assertTrue(bound['visual_breakdown'])
        self.assertEqual(self.words,before,'heading repair must not rewrite original OCR or money')
        # The same heading from accessibility is a sheet title, never an entry CTA.
        nodes=[{'id':'title','text':'金额明细','bounds':[522,560,758,617],'center':[640,588]},
               {'id':'close','text':'×','bounds':[1168,598,1221,651],'center':[1194,624]},
               {'id':'cart','text':'全选','bounds':[68,2598,248,2651],'center':[158,2624]},
               {'id':'checkout','text':'结算(1)','bounds':[963,2598,1115,2647],'center':[1039,2622]}]
        native={**self.observation,'targets':nodes}
        self.assertEqual(pages.page(native),'OFFER_PANEL')
        self.assertEqual(viewer.cart_discount_state(native,[]),'unknown','a native heading alone cannot prove terms expanded')
        self.assertNotIn('金额明细',pages.ENTRY)

    def test_title_glyph_alias_needs_cart_authority_context_close_and_current_pixels(self):
        for changes in ({'cart_offer_probe':False},{'package':'com.jingdong.app.mall'}):
            self.assertNotIn('offer_surface',self.bound(**changes))
        for text in ('商品总价','店鋪优惠','优惠共减¥1100合计¥7899','金颧明细'):
            self.assertNotIn('offer_surface',self.bound([r for r in self.words if r['text']!=text]),text)
        # ML Kit sometimes skips the ✕; the glyph itself is then found in the heading row's pixels.
        surface=self.bound([r for r in self.words if r['text']!='X'])['offer_surface']
        self.assertEqual(surface['close_bounds'],[1168,598,1221,651])
        self.assertNotIn('offer_surface',self.bound(self.altered('金颧明细',source_frame_ref='old')))
        self.assertNotIn('offer_surface',self.bound(self.altered('金颧明细',text='金钱明细')))
        self.assertNotIn('offer_surface',self.bound(self.words+[{'text':'请输入验证码','bounds':[100,800,500,850]}]))
        self.assertNotIn('offer_surface',self.bound(self.words+[{'text':'金颧明细','bounds':[522,700,758,757]}]))
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'empty.png';Image.new('RGB',(1280,2772),'white').save(path)
            self.frame['screenshot_path']=str(path)
            self.assertNotIn('offer_surface',self.bound(),'OCR alone cannot supply the modal edge')

    def test_only_collapsed_store_discount_gets_bounded_read_only_action(self):
        bound=self.bound();action=viewer.expand(bound,self.words,[])
        self.assertEqual(action['native_intent'],'OPEN_OFFER_SECTION')
        self.assertEqual(action['target_text'],'店铺优惠')
        # The tap lands on the row's own ∨ arrow, found in pixels right of the amount.
        self.assertEqual((action['x'],action['y']),(1214,1432))
        self.assertTrue(action['visual_breakdown_row'])
        self.assertEqual(action['visual_offer_control'],[1185,1409,1243,1455])
        self.assertEqual(action['cart_discount_amount_bounds'],[982,1396,1226,1452])
        self.assertEqual(action['visual_offer_ref'],OCR['observation_id'])
        self.assertTrue(viewer.inside(action['visual_offer_control'],bound['offer_surface']['bounds']))
        self.assertEqual(viewer.cart_discount_state(bound,self.words),'collapsed')
        self.assertFalse(viewer.content_ended(bound,self.words),'blank area is not proof of expanded terms')
        self.assertIsNone(viewer.expand(bound,self.words,['店铺优惠']))

    def test_unknown_zero_claim_or_wrong_row_cannot_become_expansion_or_completed_coverage(self):
        bound=self.bound()
        # OCR losing the arrow does not matter: the arrow is read from pixels.
        self.assertEqual(viewer.expand(bound,self.altered('-¥1100 v',text='-¥1100'),[])['target_text'],'店铺优惠')
        variants=[self.altered('-¥1100 v',text=text) for text in ('¥1100 v','领取 -¥1100 v','-¥1100 结算')]
        variants += [self.altered('-¥1100 v',bounds=[982,1534,1226,1590]),
                     self.altered('-¥1100 v',source_frame_ref='old'),
                     self.altered('店鋪优惠',text='领券享店铺优惠'),
                     self.altered('店鋪优惠',bounds=[125,2600,322,2654]),
                     self.words+[{'text':'-¥1100 v','bounds':[982,1400,1226,1455]}]]
        for words in variants:
            self.assertIsNone(viewer.expand(bound,words,[]))
            self.assertEqual(viewer.cart_discount_state(bound,words),'unknown')
            self.assertFalse(viewer.content_ended(bound,words))
        self.assertIsNone(viewer.cart_discount_state({},self.words))

    def test_up_arrow_is_required_to_mark_the_store_section_expanded(self):
        # The same sheet with the store row's arrow pointing up (∧), as after expanding.
        # OCR text still says "v": the pixels decide.
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'expanded.png'
            with Image.open(self.frame['screenshot_path']) as image:
                image=image.convert('RGB');box=(1192,1416,1236,1448)
                image.paste(image.crop(box).transpose(Image.FLIP_TOP_BOTTOM),box[:2]);image.save(path)
            self.frame['screenshot_path']=str(path)
            bound=self.bound()
            self.assertEqual(viewer.cart_discount_state(bound,self.words),'expanded')
            self.assertIsNone(viewer.expand(bound,self.words,[]),'never collapse an already open section')
            self.assertTrue(viewer.content_ended(bound,self.words))

    def test_saved_drawer_is_queued_with_provenance_and_never_subtracted_from_cart_quote(self):
        bound=self.bound();runtime=Mock();runtime._frame_words.return_value=self.words
        context={'guided':{}}
        scan=OfferScan(runtime,'test-task',context,1,scope='cart')
        scan.save(bound,self.frame,'金额明细',viewer.signature(bound,self.frame))
        evidence=context['guided']['offer_evidence']
        self.assertEqual(len(evidence),1)
        self.assertEqual(evidence[0]['ref'],OCR['observation_id'])
        self.assertEqual(evidence[0]['scope'],'cart')
        self.assertEqual(runtime._queue_reading.call_args.args[-1]['surface']['name'],'金额明细')
        facts,_=read_offers({'surface':bound['offer_surface']},self.words,[],OCR['observation_id'],
                           {'width':1280,'height':2772})
        report=purchase_report({'offers':facts['offers'],'cart_frame_ref':'verified-cart',
            'cart':{'quote_scope':'user_selected_cart','basket_total_minor':789900,'selected_count':1}},quote_verified=True)
        self.assertEqual(report['baseline']['amount_minor'],789900)
        self.assertFalse(report['opportunities'],'drawer summary is not an additional ¥1100 discount')
        self.assertFalse(report['offer_ledger'],'OCR aggregate alone is not a verified independent offer')

    def test_bottom_and_stationary_drawer_never_complete_unread_store_section(self):
        for bottom in (False,True):
            for known_arrow in (False,True):
                with self.subTest(bottom=bottom,known_arrow=known_arrow):
                    words=self.words if known_arrow else self.altered('-¥1100 v',text='-¥1100')
                    bound=self.bound(words);runtime=Mock();runtime._frame_words.return_value=words
                    context={'guided':{}}
                    scan=OfferScan(runtime,'test-task',context,1,scope='cart')
                    scan.package=bound['package']
                    scan.read=Mock(return_value=bound);scan.probe=Mock(return_value=(bound,self.frame))
                    # Native may reject the expansion; a later harmless scroll
                    # may be stationary. Neither outcome proves hidden details.
                    scan.action=Mock(side_effect=lambda _o,action,_key: action['native_intent']=='SCROLL_OFFER_CONTENT')
                    with patch('guided_pages.at_bottom',return_value=bottom):
                        scan.browse(bound,'金额明细',self.frame)
                    self.assertNotIn('金额明细',scan.completed_routes)
                    self.assertTrue(any('尚未核实展开' in issue for issue in scan.issues))
                    self.assertEqual(context['guided']['offer_evidence'][0]['ref'],OCR['observation_id'])
                    self.assertTrue(all(call.args[1]['native_intent'] in {'OPEN_OFFER_SECTION','SCROLL_OFFER_CONTENT'}
                                        for call in scan.action.call_args_list))

    def test_sent_expand_without_new_visible_arrow_does_not_prove_completion(self):
        bound=self.bound();runtime=Mock();runtime._frame_words.return_value=self.words
        scan=OfferScan(runtime,'test-task',{'guided':{}},1,scope='cart');scan.package=bound['package']
        scan.read=Mock(return_value=bound);scan.probe=Mock(return_value=(bound,self.frame))
        scan.action=Mock(return_value=True)
        with patch('guided_pages.at_bottom',return_value=True):
            scan.browse(bound,'金额明细',self.frame)
        self.assertNotIn('金额明细',scan.completed_routes)
        self.assertTrue(any('展开效果未确认' in issue for issue in scan.issues))
        self.assertEqual(sum(call.args[1]['native_intent']=='OPEN_OFFER_SECTION' for call in scan.action.call_args_list),1)

    def test_fresh_cart_scope_can_expand_again_but_same_scope_never_replays(self):
        for accepted in (True,False):
            with self.subTest(accepted=accepted):
                # A prior detail expansion must not suppress either cart capture.
                context={'guided':{'offer_expanded_controls':['店铺优惠']}}
                def tour(frame):
                    bound=viewer.bind(self.observation,frame,self.words)
                    runtime=Mock();runtime._frame_words.return_value=self.words
                    runtime._guide_action.return_value=accepted
                    scope='cart:'+frame['observation_id']
                    scan=OfferScan(runtime,'test-task',context,1,scope=scope);scan.package=bound['package']
                    scan.read=Mock(return_value=bound);scan.probe=Mock(return_value=(bound,frame))
                    with patch('guided_pages.at_bottom',return_value=True):
                        scan.browse(bound,'金额明细',frame)
                    return scope,runtime,scan
                first_scope,first,scan=tour(self.frame)
                self.assertEqual(first._guide_action.call_count,1)
                self.assertEqual(first._guide_action.call_args.kwargs['key'],
                                 first_scope+':offer-expand:金额明细:店铺优惠')
                self.assertNotIn('金额明细',scan.completed_routes,'a sent/uncertain action is not proof of expansion')
                _,same_scope,_=tour(self.frame)
                same_scope._guide_action.assert_not_called()
                new_frame={**self.frame,'observation_id':'b'*32,'screenshot_url':'/artifacts/cart/refreshed.png'}
                new_scope,refreshed,_=tour(new_frame)
                self.assertEqual(refreshed._guide_action.call_count,1)
                self.assertEqual(refreshed._guide_action.call_args.kwargs['key'],
                                 new_scope+':offer-expand:金额明细:店铺优惠')
                self.assertEqual(context['guided']['offer_expanded_controls_by_scope'],
                                 {first_scope:['店铺优惠'],new_scope:['店铺优惠']})
                self.assertEqual(context['guided']['offer_expanded_controls'],['店铺优惠'])

    def test_detail_scope_keeps_legacy_expansion_record(self):
        bound=self.bound();runtime=Mock();runtime._frame_words.return_value=self.words
        context={'guided':{'offer_expanded_controls':['店铺优惠']}}
        scan=OfferScan(runtime,'test-task',context,1);scan.package=bound['package']
        with patch('guided_pages.at_bottom',return_value=True):
            scan.browse(bound,'金额明细',self.frame)
        runtime._guide_action.assert_not_called()
        self.assertNotIn('offer_expanded_controls_by_scope',context['guided'])


if __name__=='__main__':
    unittest.main()
