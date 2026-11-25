"""Small redacted reproductions of native cart chrome and opaque SKU evidence."""
import copy
import unittest

import test_mobile_host as adapter_tests
import guided_pages as pages

adb = adapter_tests.adb


class NativeCartNavigationTests(unittest.TestCase):
    setUp = adapter_tests.DeviceAdapterTests.setUp
    tearDown = adapter_tests.DeviceAdapterTests.tearDown

    def cart(self, background):
        observation = copy.deepcopy(self.observation)
        observation.update(guided_platform='TAOBAO_FAMILY', width=1280, height=2772, targets=[
            {'id': 'cart', 'text': '购物车，按钮', 'bounds': [1040,176,1134,270],
             'center': [1087,223], 'clickable': True},
            {'id': 'behind', 'text': background, 'bounds': [1014,213,1225,295],
             'center': [1119,254], 'clickable': True}])
        proposal = {**pages.cart_action(observation), 'guided': True, 'platform': 'TAOBAO_FAMILY'}
        return observation, proposal

    def test_fixed_cart_icon_can_ignore_only_standalone_background_popularity(self):
        for background in ['超600人加购', '已有1.2万人加购', '4,000+人已加购 >']:
            observation, proposal = self.cart(background)
            action, args = self.device._guided_tap('task', proposal, observation, None)
            self.assertEqual(action, 'tap')
            self.assertTrue(args['bound_cart_only'])
            self.assertEqual(args['target_id'], 'cart')
        for background in ['加入购物车', '超600人加购 立即购买', '超600人加购 支付', '超600人加购 领券']:
            observation, proposal = self.cart(background)
            with self.assertRaisesRegex(adb.ADBError, 'commerce control|禁止自动领取'):
                self.device._guided_tap('task', proposal, observation, None)

    def test_cart_popularity_exemption_cannot_authorize_an_unbound_tap(self):
        observation, proposal = self.cart('超600人加购')
        proposal['native_intent'] = 'OPEN_SEARCH'
        with self.assertRaisesRegex(adb.ADBError, 'commerce control'):
            self.device._guided_tap('task', proposal, observation, None)

    def test_opaque_native_sku_proof_does_not_require_parsed_size_or_quantity(self):
        observation = {'width':1280, 'height':2772, 'targets':[], 'native_state':{
            'selectedSkuAdd': {'targetRef':'visual:selected-add', 'visual':True,
                'text':'加入购物车', 'operation':'add', 'bounds':[505,2574,773,2625]}}}
        node, spec, quantity = pages.selected_sku(observation)
        self.assertEqual(node['center'], [639,2599])
        self.assertIsNone(spec)
        self.assertIsNone(quantity)
        self.assertEqual(pages.selected_operation(observation), 'add')

    def test_receipt_checkout_wording_is_not_blindly_whitelisted(self):
        self.assertFalse(pages.is_cart_button({'text':'去购物车结算'}))
        self.assertFalse(pages.is_cart_button({'text':'去购物车提交订单'}))

    def test_receipt_close_uses_only_saved_success_frame_and_unique_upper_close(self):
        from guided_selected_action import receipt_close
        frame={'package':'com.jingdong.app.mall','screenshot_path':'saved.png','observation_id':'ref',
            'width':1280,'height':2772,'native_state':{'selectionImageText':[
                {'text':'加入购物车成功','bounds':[491,832,868,883]},
                {'text':'X','bounds':[1175,585,1216,626]},
                {'text':'去购物车结算','bounds':[784,2502,1108,2553]}]}}
        action=receipt_close(frame)
        self.assertEqual((action['x'],action['y']),(1195,605))
        self.assertEqual(action['native_intent'],'CLOSE_CART_RECEIPT')
        self.assertEqual(action['visual_receipt_ref'],'ref')
        frame['native_state']['selectionImageText'][0]['text']='等待确认订单'
        self.assertIsNone(receipt_close(frame))


if __name__ == '__main__':
    unittest.main()
