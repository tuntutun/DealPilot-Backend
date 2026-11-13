"""PC-owned, cross-task positions verified by small, stable control regions."""
import hashlib
import json
from pathlib import Path
import re
import threading

from PIL import Image, ImageChops, ImageStat

from native_navigation import PLATFORMS


class VisualProfiles:
    def __init__(self, data_dir):
        self.root = Path(data_dir) / 'pc-visual-profiles'
        self.lock = threading.RLock()

    def _index(self):
        try:
            return json.loads((self.root / 'index.json').read_text())
        except (OSError, ValueError):
            return {}

    @staticmethod
    def _key(observation, page_type):
        return '|'.join(str(observation.get(k, '')) for k in ('serial', 'package', 'width', 'height')) + '|' + page_type

    @staticmethod
    def _landmark(page, pattern):
        nodes = [n for n in page.get('landmarks', []) if re.fullmatch(pattern, n.get('label', ''))
                 and type(n.get('x')) is int and type(n.get('y')) is int]
        return nodes[0] if len(nodes) == 1 else None

    def _save(self, observation, page, points, click):
        if not observation.get('serial') or not observation.get('screenshot_path') or any(p is None for p in points):
            return None
        try:
            with Image.open(observation['screenshot_path']) as source:
                source = source.convert('RGB')
                if source.size != (observation['width'], observation['height']):
                    return None
                markers = []
                for point in points:
                    x, y = point['x'], point['y']
                    bounds = [max(0, x - 44), max(0, y - 36), min(source.width, x + 45), min(source.height, y + 37)]
                    crop = source.crop(bounds)
                    if max(ImageStat.Stat(crop).stddev) < 8:
                        return None
                    digest = hashlib.sha256(crop.tobytes()).hexdigest()
                    markers.append({'bounds': bounds, 'image': digest + '.png'})
                    self.root.mkdir(parents=True, exist_ok=True)
                    path = self.root / (digest + '.png')
                    if not path.exists():
                        crop.save(path)
        except (OSError, ValueError, KeyError):
            return None
        profile = {'format': 1, 'key': self._key(observation, page['page_type']),
                   'page_type': page['page_type'], 'platform': page['platform'],
                   'source_observation_id': observation.get('observation_id'),
                   'markers': markers, 'click': click}
        profile_id = hashlib.sha256(json.dumps(profile, sort_keys=True).encode()).hexdigest()
        with self.lock:
            path = self.root / (profile_id + '.json')
            if not path.exists():
                path.write_text(json.dumps(profile, ensure_ascii=False))
            index = self._index()
            previous = index.get(profile['key'], [])
            if isinstance(previous, str):
                previous = [previous]
            index[profile['key']] = ([profile_id] + [p for p in previous if p != profile_id])[:4]
            temporary = self.root / 'index.tmp'
            temporary.write_text(json.dumps(index, ensure_ascii=False))
            temporary.replace(self.root / 'index.json')
        return profile_id

    def learn_search_open(self, action, before, after, before_page, after_page):
        """Call only after fresh evidence verified HOME -> global SEARCH_INPUT."""
        if (action.get('type') != 'tap' or '搜索' not in str(action.get('target_text', ''))
                or before_page.get('page_type') != 'HOME' or after_page.get('page_type') != 'SEARCH_INPUT'
                or before_page.get('search_scope') != 'GLOBAL' or after_page.get('search_scope') != 'GLOBAL'
                or before_page.get('platform') != after_page.get('platform')
                or not before_page.get('page_loaded') or not after_page.get('page_loaded')
                or any(o.get('blocking') for p in (before_page, after_page) for o in p.get('overlays', []))):
            return []
        x, y = action.get('x'), action.get('y')
        if not all(type(n) is int for n in (x, y)) or not 0 <= x < before['width'] or not 0 <= y < before['height']:
            return []
        with self.lock:
            home = self._save(before, before_page,
                [self._landmark(before_page, r'(?:全站|全局)?搜索(?:按钮)?'),
                 self._landmark(before_page, r'购物车(?:入口|导航)?')], {'x': x, 'y': y})
            editor = self._save(after, after_page,
                [self._landmark(after_page, r'(?:全站|全局)?搜索(?:按钮)?'),
                 self._landmark(after_page, r'返回(?:按钮)?')],
                self._landmark(after_page, r'(?:全站|全局)?搜索(?:按钮)?'))
        return [p for p in (home, editor) if p]

    def recognize(self, observation, allow_input=False):
        package = observation.get('package')
        state = observation.get('native_state') or {}
        if (package not in PLATFORMS or observation.get('input_allowed') is not True
                or not observation.get('screenshot_path') or state.get('screenReady') is False
                or state.get('nativeTaskOwnsDevice')):
            return None
        try:
            with self.lock, Image.open(observation['screenshot_path']) as source:
                source = source.convert('RGB')
                if source.size != (observation['width'], observation['height']):
                    return None
                index = self._index()
                candidates = []
                for page_type in (('HOME', 'SEARCH_INPUT') if allow_input else ('HOME',)):
                    profile_ids = index.get(self._key(observation, page_type), [])
                    if isinstance(profile_ids, str):
                        profile_ids = [profile_ids]
                    candidates.extend((page_type, p) for p in profile_ids)
                for page_type, profile_id in candidates:
                    if not profile_id:
                        continue
                    profile = json.loads((self.root / (profile_id + '.json')).read_text())
                    if len(profile['markers']) < 2:
                        continue
                    matched = True
                    for marker in profile['markers']:
                        with Image.open(self.root / marker['image']) as expected:
                            current = source.crop(marker['bounds'])
                            difference = ImageChops.difference(current, expected.convert('RGB'))
                            # Android may redraw the same icon with slight
                            # antialiasing or shade differences between frames.
                            if max(ImageStat.Stat(difference).mean) > 4.0:
                                matched = False
                                break
                    if matched:
                        click = profile['click']
                        return {'page_type': page_type, 'platform': PLATFORMS[package], 'page_loaded': True,
                                'search_scope': 'GLOBAL', 'search_query': None, 'overlays': [],
                                'landmarks': [{'label': '全站搜索框' if page_type == 'HOME' else '搜索按钮',
                                               'x': click['x'], 'y': click['y']}],
                                'evidence_source': 'pc_control_regions', 'profile_id': profile_id,
                                'profile_path': str(self.root / (profile_id + '.json')),
                                'matched_regions': [m['bounds'] for m in profile['markers']]}
        except (OSError, ValueError, KeyError):
            return None
        return None

    def rebind_search_open(self, action, page, fresh):
        """Recheck calibrated controls, excluding rotating placeholder text."""
        if (action.get('type') != 'tap' or action.get('native_intent') != 'OPEN_SEARCH'
                or page.get('page_type') != 'HOME' or page.get('search_scope') != 'GLOBAL'
                or not page.get('profile_id') or any(o.get('blocking') for o in page.get('overlays', []))):
            return None
        current = self.recognize(fresh)
        if (not current or current.get('page_type') != 'HOME'
                or current.get('profile_id') != page['profile_id']):
            return None
        point = current['landmarks'][0]
        if (action.get('x'), action.get('y')) != (point['x'], point['y']):
            return None
        return current
