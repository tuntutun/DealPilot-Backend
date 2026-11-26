"""Real saved JD footer + offline Vision crop OCR; Android replies/clicks are mocked."""
import copy
import hashlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import test_mobile_host as adapter
from mobile_host import AndroidTextReader
from guided_offer_scan import OfferScan
import guided_offer_surface as viewer
import guided_pages as pages

FIXTURE=Path(__file__).parent/'fixtures/cart-offer-entry-070'
DATA=json.loads((FIXTURE/'entry.json').read_text())


def frame():
    # Only the real footer crop is committed. Full-frame OCR geometry is replayed
    # from the actual capture; these tests do not invoke Android screenshot OCR.
    return {'width':DATA['width'],'height':DATA['height'],'package':DATA['package'],
            'observation_id':DATA['source_frame_ref'],'screenshot_path':'saved-original-screen.png',
            'targets':[],'native_state':{'observerEpoch':'fixture','windowId':1,
                'width':DATA['width'],'height':DATA['height'],'packageName':DATA['package'],'screenReady':True}}


def native_result():
    return {'ok':True,'width':DATA['width'],'height':DATA['height'],
            'source_frame_ref':DATA['source_frame_ref'],'records':copy.deepcopy(DATA['refined_records']),
            'footer_ocr':{'used':True,'bounds':DATA['crop_bounds'],'scale':2,'reason':'refined_entry_found'}}


class CartOfferCropTests(unittest.TestCase):
    def test_real_full_image_failure_and_independent_crop_evidence_stay_distinct(self):
        before=copy.deepcopy(DATA)
        self.assertEqual(DATA['crop_engine'],'macOS Vision')
        self.assertTrue(any(r['text']=='C全选' for r in DATA['original_records']))
        self.assertTrue(any(r['text']=='查看明组>' for r in DATA['original_records']))
        self.assertIsNone(viewer.cart_entry(frame(),DATA['original_records']))
        self.assertIsNone(pages.cart_photo_kind(frame(),DATA['original_records']))
        self.assertTrue(any(r['text']=='全选' for r in DATA['crop_records']))
        self.assertTrue(any(r['text']=='查看明细^' for r in DATA['crop_records']))
        self.assertEqual(viewer.cart_entry(frame(),DATA['refined_records']),DATA['expected_action'])
        self.assertEqual(pages.cart_photo_kind(frame(),DATA['refined_records']),'cart_screenshot')
        amount=next(r for r in DATA['original_records'] if r['text']=='22999.00')
        checkout=next(r for r in DATA['original_records'] if r['text']=='去结算(1)')
        self.assertIn(amount,DATA['refined_records'])
        self.assertIn(checkout,DATA['refined_records'])
        self.assertNotIn('¥22999.00',[r['text'] for r in DATA['refined_records']])
        self.assertEqual(hashlib.sha256((FIXTURE/'footer.png').read_bytes()).hexdigest(),DATA['crop_sha256'])
        self.assertEqual(DATA,before)

    def test_refinement_still_requires_exact_labels_unique_controls_and_original_anchors(self):
        for mutation in ('bad_selection','bad_details','missing_amount','duplicate_amount','missing_checkout',
                         'duplicate_details','checkout_overlap','protected','different_package'):
            rows=copy.deepcopy(DATA['refined_records']);current=frame()
            selection=next(r for r in rows if r['text']=='全选')
            details=next(r for r in rows if r['text']=='查看明细^')
            amount=next(r for r in rows if r['text']=='22999.00')
            checkout=next(r for r in rows if r['text']=='去结算(1)')
            if mutation=='bad_selection':selection['text']='C全选'
            elif mutation=='bad_details':details['text']='查看明组>'
            elif mutation=='missing_amount':rows.remove(amount)
            elif mutation=='duplicate_amount':rows.append(copy.deepcopy(amount))
            elif mutation=='missing_checkout':rows.remove(checkout)
            elif mutation=='duplicate_details':rows.append(copy.deepcopy(details))
            elif mutation=='checkout_overlap':details['bounds']=[950,2492,1100,2528]
            elif mutation=='protected':rows.append({'text':'确认订单','bounds':[10,400,300,450]})
            else:current['package']='com.taobao.taobao'
            self.assertIsNone(viewer.cart_entry(current,rows),mutation)

    def test_cart_scan_uses_saved_current_image_recovery_without_changing_quote(self):
        current=frame();runtime=Mock();runtime._frame_words.return_value=copy.deepcopy(DATA['original_records'])
        runtime.text_reader.read_cart_offer.return_value=native_result()
        runtime._guide_action.return_value=False  # Simulated failure; not a real click.
        facts={'basket_total_minor':2299900,'selected_count':1,'quote_scope':'user_selected_cart'}
        guide={'cart':copy.deepcopy(facts)}
        scan=OfferScan(runtime,'task',{'guided':guide},1,scope='cart:'+current['observation_id'])
        scan.cart(current,current)
        runtime.text_reader.read_cart_offer.assert_called_once_with(current)
        action=runtime._guide_action.call_args.args[4]
        self.assertEqual(action,DATA['expected_action'])
        self.assertEqual(guide['cart'],facts)
        self.assertEqual(guide['cart_offer_coverage'],'partial')
        self.assertNotIn('offer_evidence',guide)
        event=next(c.kwargs['data'] for c in runtime.store.event.call_args_list
                   if c.args[1]=='GUIDED_CART_OFFER_ENTRY_DIAGNOSTIC')
        self.assertTrue(event['located'])
        self.assertEqual(event['entry_bounds'],[738,2492,874,2528])
        runtime._guide_read.assert_not_called()

    def test_stale_or_failed_crop_read_never_dispatches(self):
        for failure in ('old_frame','old_result','still_wrong','unavailable'):
            current=frame();saved=copy.deepcopy(current);runtime=Mock()
            runtime._frame_words.return_value=copy.deepcopy(DATA['original_records'])
            refined=native_result()
            if failure=='old_frame':saved['observation_id']='old'
            elif failure=='old_result':refined['source_frame_ref']='old'
            elif failure=='still_wrong':refined['records']=copy.deepcopy(DATA['original_records'])
            else:refined=None
            runtime.text_reader.read_cart_offer.return_value=refined
            guide={};scan=OfferScan(runtime,'task',{'guided':guide},1,scope='cart:test')
            scan.cart(current,saved)
            runtime._guide_action.assert_not_called()
            self.assertEqual(guide['cart_offer_coverage'],'pending',failure)

    def test_reader_keeps_navigation_ocr_separate_and_invalidates_cache_on_changed_image(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'screen.png';shutil.copy(FIXTURE/'footer.png',path)
            view={**frame(),'width':940,'height':252,'screenshot_path':str(path)}
            bridge=Mock();reply={'ok':True,'width':940,'height':252,
                'records':[{'text':'查看明细^','bounds':[738,136,909,172]}],
                'footer_ocr':{'used':False,'reason':'test_saved_crop'}}
            bridge.request.return_value=json.dumps(reply)
            reader=AndroidTextReader(bridge)
            before=path.read_bytes();first=reader.read_cart_offer(view)
            self.assertEqual(first['source_frame_ref'],view['observation_id'])
            self.assertEqual(first['purpose'],'cart_offer_navigation_only')
            self.assertEqual(reader.cache,{})
            self.assertFalse((Path(folder)/('ocr-'+view['observation_id']+'.json')).exists())
            saved=Path(folder)/('ocr-cart-offer-'+view['observation_id']+'.json')
            self.assertEqual(json.loads(saved.read_text())['image_sha256'],hashlib.sha256(before).hexdigest())
            first['records'].clear()
            self.assertTrue(reader.read_cart_offer(view)['records'])
            self.assertEqual(bridge.request.call_count,1)
            # Different saved pixels with the same ref must never hit an old OCR cache.
            shutil.copy(FIXTURE/'footer-2x.png',path)
            reply.update(width=1880,height=504);bridge.request.return_value=json.dumps(reply)
            self.assertIsNone(reader.read_cart_offer(view))
            self.assertEqual(bridge.request.call_count,2)
            reader.close();self.assertFalse(reader.cart_offer_cache)


class CartOffer070AdapterTests(unittest.TestCase):
    setUp=adapter.DeviceAdapterTests.setUp
    tearDown=adapter.DeviceAdapterTests.tearDown

    def test_proposal_and_host_precheck_use_the_same_native_ocr_contract(self):
        current=frame();proposal={**DATA['expected_action'],'guided':True,'platform':'JD'}
        with patch('mobile_host._rpc',return_value=native_result()) as rpc:
            kind,args=self.device._guided_tap('task',proposal,current,None)
            self.assertEqual(kind,'tap')
            self.assertEqual(args['visual_cart_offer_entry'],[738,2492,874,2528])
            rpc.assert_called_once_with(self.bridge,'cart_offer_ocr',
                {'path':current['screenshot_path'],'package':'com.jingdong.app.mall'})
            for mutation in ({'x':1100},{'target_text':'去结算(1)'},{'visual_offer_ref':'old'},
                             {'target_id':'checkout'},{'cart_checkout_bounds':[990,2451,1180,2497]}):
                with self.assertRaises(adapter.adb.ADBError):
                    self.device._guided_tap('task',{**proposal,**mutation},current,None)
        for changed in ({'records':DATA['original_records']},{'width':1279}):
            with patch('mobile_host._rpc',return_value={**native_result(),**changed}):
                with self.assertRaises(adapter.adb.ADBError):
                    self.device._guided_tap('task',proposal,current,None)


if __name__=='__main__':unittest.main()
