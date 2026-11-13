"""Bundle only verified, small PC search-control markers; never full screenshots."""
import base64
import hashlib
import json
from pathlib import Path
import sys


def export(source, destination):
    source = Path(source)
    profiles, images = [], {}
    for key, ids in json.loads((source / 'index.json').read_text()).items():
        _, package, width, height, page_type = key.split('|')
        for profile_id in ([ids] if isinstance(ids, str) else ids):
            profile = json.loads((source / (profile_id + '.json')).read_text())
            if page_type not in {'HOME', 'SEARCH_INPUT'} or len(profile['markers']) < 2:
                continue
            for marker in profile['markers']:
                box = marker['bounds']
                if box[2] - box[0] > 128 or box[3] - box[1] > 128:
                    raise ValueError('Only small verified control markers may be exported')
                data = (source / marker['image']).read_bytes()
                images[marker['image']] = {'sha256': hashlib.sha256(data).hexdigest(),
                    'data': base64.b64encode(data).decode()}
            profiles.append({'source_profile': profile_id, 'package': package, 'width': int(width),
                'height': int(height), 'page_type': page_type, 'platform': profile['platform'],
                'markers': profile['markers'], 'click': profile['click']})
    bundle = {'format': 1, 'source': 'verified-PC-search-controls', 'profiles': profiles, 'images': images}
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(bundle, ensure_ascii=False, sort_keys=True, separators=(',', ':')) + '\n')
    return {'profiles': len(profiles), 'markers': len(images), 'bytes': destination.stat().st_size}


if __name__ == '__main__':
    print(json.dumps(export(sys.argv[1], sys.argv[2])))
