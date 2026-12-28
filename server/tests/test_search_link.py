"""DP_SEARCH_LINK switches cross-store searches between a results link and the home search box."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'server'), str(ROOT / 'kernel/DealPilot-Algorithm')]
from dealpilot_server.floating_compare import CompareSession  # noqa: E402


class SearchLinkSwitchTest(unittest.TestCase):
    def admit(self):
        session = CompareSession(Mock(), Path(tempfile.mkdtemp()), lambda: 0, lambda: 0)
        token = dict(protocol=2, task='a'*32, instance='1'*32, revision=0)
        return session.call('start_compare', dict(token, source='tb', target='jd', mode='cartReplay', installed=True,
                                                  enabled=True, add='near', check=True, pickerReadBudget=4,
                                                  cartFlow=1, panelScan=1))

    def test_admission_offers_the_link_and_the_switch_withdraws_it(self):
        reply = self.admit()
        self.assertTrue(reply['ok'])
        self.assertEqual(1, reply['searchLink'])
        with patch.dict(os.environ, {'DP_SEARCH_LINK': '0'}):
            self.assertNotIn('searchLink', self.admit())


if __name__ == '__main__':
    unittest.main()
