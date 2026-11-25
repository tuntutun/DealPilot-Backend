import sys, unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app/src/main/python'))
from guided_selected_cart import can_continue, removed_own_overlay

class SelectedTransitionsTest(unittest.TestCase):
    def test_only_sent_observed_navigation_can_continue(self):
        for status in ['reserved','uncertain','not_sent']:
            self.assertFalse(can_continue({'dispatch':status,'operation':'entry'},'add'))
        self.assertTrue(can_continue({'dispatch':'sent','operation':'entry'},'add'))
        self.assertFalse(can_continue({'dispatch':'sent','operation':'add'},'entry'))
        self.assertFalse(can_continue({'dispatch':'sent','operation':'entry'},'entry'))
        self.assertFalse(can_continue({'dispatch':'sent','operation':'confirm'},'entry'))
        self.assertFalse(can_continue({'dispatch':'sent','operation':'confirm'},'add'))

    def test_overlay_retry_requires_positive_own_removed_window_identity(self):
        receipt={'sent':False,'error':'capture_window_obscured','detail':{'window':246,
            'progressOverlay':{'removedWindowId':249,'attached':False,'suppressed':True},
            'windows':[{'id':246,'layer':0,'type':1},{'id':249,'layer':3,'type':4}]}}
        self.assertTrue(removed_own_overlay(receipt))
        receipt['detail']['progressOverlay']['removedWindowId']=250
        self.assertFalse(removed_own_overlay(receipt))
        receipt['detail']['progressOverlay']['removedWindowId']=249
        receipt['sent']=True
        self.assertFalse(removed_own_overlay(receipt))
