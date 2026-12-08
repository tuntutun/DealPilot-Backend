"""A failed viewer close must not add another manual confirmation."""
import unittest
from unittest.mock import patch
import test_guided_shopping as flow


class OfferReturnTests(unittest.TestCase):
    setUp = flow.GuidedFlowTests.setUp
    tearDown = flow.GuidedFlowTests.tearDown
    semantic_reader = flow.GuidedFlowTests.semantic_reader
    task = flow.GuidedFlowTests.task
    confirm_review = flow.GuidedFlowTests.confirm_review
    choose = flow.GuidedFlowTests.choose
    wait = flow.GuidedFlowTests.wait

    def test_manual_cart_continues_and_old_return_invitation_is_migrated(self):
        with patch('guided_shopping.AGENT_ADDS_TO_CART', False):
            self.bridge.routes['panel', 'CLOSE_OFFER_VIEW'] = 'panel'
            self.task('JD', 'https://item.jd.com/123456.html')
            handoff = self.wait('cart_select')
            self.assertEqual([b['id'] for b in handoff['manual_request']['buttons']],
                             ['confirm_cart', 'finish'])
            self.assertNotIn('ADD_SELECTED_SKU', self.bridge.operations)
            self.runtime.control(self.id, {'action': 'pause'})
            saved = self.store.get_task(self.id)
            saved['context']['guided']['step'] = 'detail_return'
            saved['manual_request']['buttons'] = [{'id': 'detail_ready', 'label': '已回到商品，继续选规格'}]
            self.store.update_task(self.id, {'context': saved['context'], 'manual_request': saved['manual_request']})
            self.runtime.control(self.id, {'action': 'resume'})
            restored = self.wait('cart_select')
            self.assertEqual([b['id'] for b in restored['manual_request']['buttons']],
                             ['confirm_cart', 'finish'])
            self.assertEqual(self.bridge.operations.count('OPEN_DISCOUNT_PANEL'), 1)
