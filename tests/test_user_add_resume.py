"""Manual cart ownership must survive pause/resume and old handoff restoration."""
import copy
import unittest
from unittest.mock import patch

import test_guided_shopping as flow


class UserAddResumeTests(unittest.TestCase):
    def setUp(self):
        self.mode=patch('guided_shopping.AGENT_ADDS_TO_CART',False)
        self.mode.start()
        self.addCleanup(self.mode.stop)
        self.flow=flow.GuidedFlowTests('runTest')
        self.flow.setUp()
        self.addCleanup(self.flow.tearDown)
        self.flow.task('JD','https://item.jd.com/123456.html')
        self.waiting=self.flow.wait('cart_select')

    def test_current_manual_cart_invitation_survives_pause_without_agent_add(self):
        fixture=self.flow
        fixture.runtime.control(fixture.id,{'action':'pause'})
        fixture.runtime.control(fixture.id,{'action':'resume'})
        restored=fixture.wait('cart_select')
        self.assertEqual([b['id'] for b in restored['manual_request']['buttons']],['open_cart','confirm_cart','finish'])
        self.assertEqual(restored['context']['guided']['cart_selection_owner'],'user')
        self.assertNotIn('ADD_SELECTED_SKU',fixture.bridge.operations)

    def test_old_manual_add_invitation_is_not_upgraded_to_agent_add(self):
        fixture=self.flow
        fixture.runtime.control(fixture.id,{'action':'pause'})
        task=fixture.store.get_task(fixture.id)
        context=copy.deepcopy(task['context']);context['guided']['step']='add'
        manual={**self.waiting['manual_request'],'buttons':[
            {'id':'open_cart','label':'我已加购，去购物车核价'},{'id':'finish','label':'保留已有结果'}]}
        fixture.store.update_task(fixture.id,{'context':context,'manual_request':manual})
        fixture.runtime.control(fixture.id,{'action':'resume'})
        restored=fixture.wait('add')
        self.assertEqual([b['id'] for b in restored['manual_request']['buttons']],['open_cart','finish'])
        self.assertNotIn('selected_add_handoff',restored['context']['guided'])
        self.assertNotIn('ADD_SELECTED_SKU',fixture.bridge.operations)

    def test_lost_manual_add_invitation_restores_only_user_cart_confirmation(self):
        fixture=self.flow
        fixture.runtime.control(fixture.id,{'action':'pause'})
        task=fixture.store.get_task(fixture.id)
        context=copy.deepcopy(task['context']);context['guided']['step']='add'
        fixture.store.update_task(fixture.id,{'context':context,'manual_request':None})
        fixture.runtime.control(fixture.id,{'action':'resume'})
        restored=fixture.wait('cart_select')
        self.assertEqual([b['id'] for b in restored['manual_request']['buttons']],['open_cart','confirm_cart','finish'])
        self.assertEqual(restored['context']['guided']['cart_selection_owner'],'user')
        self.assertNotIn('selected_add_handoff',restored['context']['guided'])
        self.assertNotIn('ADD_SELECTED_SKU',fixture.bridge.operations)


if __name__=='__main__':unittest.main()
