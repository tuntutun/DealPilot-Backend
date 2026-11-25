"""Cart, detail and offer-drawer reads answer from the screenshot in one strict call."""
import unittest

from PIL import Image
import test_mobile_host as fixture
import guided_pages as pages
from mobile_host import DIRECT_IMAGE_READS


class DirectImageReadTests(unittest.TestCase):
    setUp = fixture.ModelAdapterTests.setUp
    tearDown = fixture.ModelAdapterTests.tearDown

    def screen(self):
        path = self.store.data_dir / 'tasks' / self.task['id'] / 'screen.png'
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new('RGB', (108, 234), 'white').save(path)
        return str(path)

    def read(self, subtask, guided=True):
        if guided:
            self.store.update_task(self.task['id'], {'context': {'guided': {'step': 'detail', 'platform': 'TAOBAO_FAMILY'}}})
        # An unusable answer each time: the request shape is what is under test,
        # including the repair attempts that follow a rejected answer.
        self.responses = [{}, {}, {}]
        with self.assertRaises(RuntimeError):
            self.engine.call('page_info', self.task['id'], {
                'subtask': subtask, 'platform': 'TAOBAO_FAMILY', 'input_refs': ['frame'],
                'product': {'title': '小米18 Pro'}}, images=[self.screen()])
        return self.requests

    def test_page_reads_are_one_strict_call_with_the_image_including_repairs(self):
        for subtask in sorted(s for _, s in DIRECT_IMAGE_READS):
            with self.subTest(subtask=subtask):
                self.requests.clear()
                sent = self.read(subtask)
                self.assertTrue(sent)
                for payload in sent:
                    self.assertEqual(payload['response_mode'], 'structure')
                    self.assertTrue(payload['direct_image_result'])
                    self.assertEqual(len(payload['images']), 1)
                    self.assertNotIn('collection_checklist', payload['input'])
                    self.assertNotIn('collected_observation', payload['input'])
                    self.assertEqual(payload['input']['runtime_contract']['phase'], 'structure_result')

    def test_click_locating_and_unguided_reads_still_collect_first(self):
        sent = self.read('LOCATE_SELECTED_ADD_ACTION')
        self.assertEqual(sent[0]['response_mode'], 'collect')
        self.assertNotIn('direct_image_result', sent[0])
        self.assertEqual(sent[1]['images'], [])
        self.requests.clear()
        self.store.update_task(self.task['id'], {'context': {}})
        sent = self.read('CART_FACTS', guided=False)
        self.assertEqual(sent[0]['response_mode'], 'collect')
        self.assertNotIn('direct_image_result', sent[0])

    def test_shop_badge_before_a_title_does_not_change_the_product(self):
        title = '小米18Pro手机新品徕卡双两亿超清影像小米官方旗舰店'
        for seen in ('天猫 ' + title, '天猫' + title, '京东自营 ' + title):
            self.assertTrue(pages.matches_title(title, seen), seen)
        self.assertFalse(pages.matches_title(title, '天猫 华为Mate80 Pro手机'))


if __name__ == '__main__':
    unittest.main()
