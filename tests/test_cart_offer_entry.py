"""Opaque cart footer replay: read-only details must stay separate from checkout."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import test_mobile_host as adapter
from PIL import Image, ImageDraw
import guided_offer_surface as viewer
import guided_cart_footer as footer
import guided_pages as pages
from guided_offer_scan import OfferScan

FIXTURE=json.loads((Path(__file__).parent/'fixtures/cart-offer-entry-055.json').read_text())


def frame(ref='cart'):
    return {'width':1280,'height':2772,'observation_id':ref,'screenshot_path':'saved.png',
        'screenshot_url':'/artifacts/redacted.png','package':'com.taobao.taobao','targets':[],
        'verified_cart_photo':ref=='cart','native_state':{'observerEpoch':'fixture','packageName':'com.taobao.taobao',
            'windowId':7,'width':1280,'height':2772,'screenReady':True}}


class CartOfferEntryTests(unittest.TestCase):
    def test_cart_recognition_rejects_malformed_geometry_without_rewriting_valid_pixels(self):
        malformed=[None,{},'text',{'text':123,'bounds':[10,2500,200,2600]}]
        for bounds in (None,'1234',[10,20,30],[10,20,30,40,50],
                       {'x':10,'y':20,'width':30,'height':40},
                       {'left':10,'top':20,'right':30},[10,2500,'300',2600],
                       [True,2500,300,2600],[300,2500,100,2600]):
            malformed.append({'text':'结算(1)','bounds':bounds})
        self.assertEqual(footer.checkout_records(malformed,2772),[])
        self.assertIsNone(pages.cart_photo_kind(frame(),malformed))
        self.assertEqual(pages.cart_photo_kind(frame(),FIXTURE['records']+malformed),'cart_screenshot')
        self.assertEqual(viewer.cart_entry(frame(),FIXTURE['records']),
                         viewer.cart_entry(frame(),FIXTURE['records']+[r for r in malformed if isinstance(r,dict)]))
        # The historical native shape is normalized using named edges, not dict order.
        native={'text':'领券结算(1)','bounds':{'bottom':2623,'left':912,'right':1168,'top':2574}}
        self.assertEqual(footer.checkout_records([native],2772)[0]['bounds'],[912,2574,1168,2623])
        self.assertIsNone(pages.cart_photo_kind(frame(),[native]))
        self.assertEqual(FIXTURE['records'][4]['bounds'],[912,2574,1168,2623])

    def test_real_merged_ocr_details_targets_only_left_hand_link(self):
        action=viewer.cart_entry(frame(),FIXTURE['records'])
        self.assertEqual(action['target_text'],'查看明细')
        self.assertEqual(action['visual_offer_ref'],'cart')
        self.assertEqual(action['x'],684)
        self.assertEqual(action['y'],2660)
        self.assertLess(action['visual_cart_offer_entry'][2],action['cart_checkout_bounds'][0]-50)

    def test_checkout_purchase_mixed_ambiguous_or_moved_link_is_never_a_target(self):
        for label in ('领券结算(1)','领券查看明细','查看明细并结算','查看明细立即购买'):
            rows=copy.deepcopy(FIXTURE['records']);rows[3]['text']=label
            self.assertIsNone(viewer.cart_entry(frame(),rows),label)
        for bounds in ([850,2641,1200,2679],[435,1641,792,1679]):
            rows=copy.deepcopy(FIXTURE['records']);rows[3]['bounds']=bounds
            self.assertIsNone(viewer.cart_entry(frame(),rows))
        self.assertIsNone(viewer.cart_entry(frame(),FIXTURE['records']+[FIXTURE['records'][3]]))
        self.assertIsNone(viewer.cart_entry(frame(),FIXTURE['records'][1:]))

    def test_opaque_viewer_is_saved_then_closed_and_cart_pixels_reverified(self):
        with tempfile.TemporaryDirectory() as temp:
            cart=frame();panel=frame('panel');restored=frame('restored')
            restored.pop('verified_cart_photo',None)
            panel.pop('verified_cart_photo',None)
            for f in (cart,panel,restored):
                f['screenshot_path']=str(Path(temp)/(f['observation_id']+'.png'))
                image=Image.new('RGB',(1280,2772),'#888888')
                ImageDraw.Draw(image).rectangle((0,1400,1280,2772),fill='white')
                image.save(f['screenshot_path'])
            words=[{'text':'优惠明细','bounds':[510,1450,740,1500]},
                {'text':'X','bounds':[1160,1440,1200,1480]},
                {'text':'店铺优惠 已减20元','bounds':[100,1600,700,1650]},
                {'text':'已到底部','bounds':[500,1750,700,1790]}]
            runtime=Mock()
            runtime._frame_words.side_effect=lambda f: words if f['observation_id']=='panel' else FIXTURE['records']
            runtime._guide_read.side_effect=[panel,restored]
            runtime._handoff_frame.side_effect=lambda *args,**kw:(args[3],args[3])
            runtime._guide_action.return_value=True
            guide={'query':'redacted','command_id':'cmd','step':'read_cart'}
            scan=OfferScan(runtime,'task',{'guided':guide},1,scope='cart:cart')
            scan.cart(cart,cart)
            actions=[c.args[4] for c in runtime._guide_action.call_args_list]
            self.assertEqual([a['native_intent'] for a in actions],['OPEN_DISCOUNT_PANEL','CLOSE_OFFER_VIEW'])
            self.assertEqual(guide['offer_evidence'][0]['ref'],'panel')
            self.assertEqual(guide['offer_evidence'][0]['scope'],'cart:cart')
            self.assertTrue(scan.observation['verified_cart_photo'])
            self.assertEqual(guide['cart_offer_coverage'],'complete')

    def test_missing_entry_is_pending_not_claim_of_absence(self):
        runtime=Mock();runtime._frame_words.return_value=[]
        guide={};scan=OfferScan(runtime,'task',{'guided':guide},1,scope='cart:cart')
        note=scan.cart(frame())
        self.assertIn('尚未定位',note)
        self.assertEqual(guide['cart_offer_coverage'],'pending')
        runtime._guide_action.assert_not_called()


class CartOfferAdapterTests(unittest.TestCase):
    setUp=adapter.DeviceAdapterTests.setUp
    tearDown=adapter.DeviceAdapterTests.tearDown

    def test_host_binds_all_coordinates_and_label_to_same_frame(self):
        observation=frame();proposal=viewer.cart_entry(observation,FIXTURE['records'])
        proposal.update(guided=True,platform='TAOBAO_FAMILY')
        with patch('mobile_host._rpc',return_value={'records':FIXTURE['records'],'width':1280,'height':2772}):
            action,args=self.device._guided_tap('task',proposal,observation,None)
            self.assertEqual(action,'tap')
            self.assertEqual(args['target_text'],'查看明细')
            for mutation in ({'x':1050},{'target_text':'领券结算(1)'},{'visual_offer_ref':'old'},{'target_id':'checkout'}):
                with self.assertRaises(adapter.adb.ADBError):
                    self.device._guided_tap('task',{**proposal,**mutation},observation,None)


if __name__=='__main__':unittest.main()
