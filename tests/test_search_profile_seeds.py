import base64
import copy
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
for relative in ('app/src/main/python', 'kernel/DealPilot-Backend', 'kernel/DealPilot-Algorithm'):
    sys.path.insert(0, str(ROOT / relative))

from PIL import Image
from mobile_host import AndroidTextReader, seed_pc_search_profiles
from visual_profiles import VisualProfiles


class SearchProfileSeedTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.profiles = VisualProfiles(self.root)
        self.text = (ROOT / 'app/src/main/assets/pc-search-profiles.json').read_text()
        self.bundle = json.loads(self.text)

    def test_pc_proof_is_rekeyed_but_still_requires_current_markers_and_geometry(self):
        seed_pc_search_profiles(self.profiles, self.text)
        profile = next(p for p in self.bundle['profiles'] if p['package'] == 'com.taobao.taobao' and p['page_type'] == 'HOME')
        picture = Image.new('RGB', (profile['width'], profile['height']), 'white')
        for marker in profile['markers']:
            data = base64.b64decode(self.bundle['images'][marker['image']]['data'])
            with Image.open(io.BytesIO(data)) as control:
                picture.paste(control, marker['bounds'][:2])
        path = self.root / 'current.png'
        picture.save(path)
        obs = {'serial': 'android-local', 'package': profile['package'], 'width': profile['width'],
               'height': profile['height'], 'screenshot_path': str(path), 'input_allowed': True}
        self.assertEqual(self.profiles.recognize(obs)['page_type'], 'HOME')
        self.assertIsNone(self.profiles.recognize({**obs, 'width': 1080}))
        self.assertIsNone(self.profiles.recognize({**obs, 'package': 'com.jingdong.app.mall'}))
        Image.new('RGB', picture.size, 'black').save(path)
        self.assertIsNone(self.profiles.recognize(obs))
        self.assertNotIn('6decae15', (self.profiles.root / 'index.json').read_text())

    def test_corrupt_seed_never_publishes_an_index(self):
        broken = copy.deepcopy(self.bundle)
        first = next(iter(broken['images'].values()))
        first['sha256'] = '0' * 64
        with self.assertRaises(ValueError):
            seed_pc_search_profiles(self.profiles, json.dumps(broken))
        self.assertFalse((self.profiles.root / 'index.json').exists())


class OCRFrameCacheTests(unittest.TestCase):
    def test_identical_pixels_reuse_ocr_but_evidence_stays_attached_to_current_observation(self):
        class Bridge:
            calls = 0
            def request(self, method, payload):
                self.calls += 1
                return json.dumps({'ok': True, 'records': [{'text': '搜索', 'bounds': [1, 1, 4, 4]}]})
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'frame.png'
            Image.new('RGB', (20, 20), 'white').save(path)
            bridge = Bridge()
            reader = AndroidTextReader(bridge)
            a = reader.read({'observation_id': 'old', 'screenshot_path': str(path)})
            b = reader.read({'observation_id': 'current', 'screenshot_path': str(path)})
            self.assertFalse(a['cache_hit'])
            self.assertTrue(b['cache_hit'])
            self.assertEqual(b['observation_id'], 'current')
            self.assertEqual(bridge.calls, 1)
            Image.new('RGB', (20, 20), 'black').save(path)
            reader.read({'observation_id': 'changed', 'screenshot_path': str(path)})
            self.assertEqual(bridge.calls, 2)


if __name__ == '__main__':
    unittest.main()
