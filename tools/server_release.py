"""Pack the server release for one commit: server/, the Python kernel and its pinned components.

Run after `tools/prepare_dependencies.py` (which puts the locked Algorithm and
Frontend into kernel/). The archive's VERSION file names the commit, and
dealpilot-deploy refuses an archive whose VERSION differs from the commit it was
asked to install.
"""

import argparse
import io
import json
import re
import subprocess
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INCLUDE = ['server', 'app/src/main/python', 'app/src/main/assets/pc-search-profiles.json', 'kernel',
           'repositories.lock.json']


def skip(path):
    return '__pycache__' in path.parts or path.suffix == '.pyc' or path.name == '.DS_Store'


def build(commit, out):
    if not re.fullmatch(r'[0-9a-f]{40}', commit):
        raise SystemExit('commit must be a full 40-character hash')
    head = subprocess.check_output(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], text=True).strip()
    if head != commit:
        raise SystemExit('checked-out commit %s is not %s' % (head, commit))
    dirty = [line[3:] for line in subprocess.check_output(
        ['git', '-C', str(ROOT), 'status', '--porcelain', '--untracked-files=no'], text=True).splitlines()]
    # prepare_dependencies rewrites kernel/manifest.json; its file order follows the
    # filesystem, so only a change in content (not in order) counts.
    if 'kernel/manifest.json' in dirty:
        committed = json.loads(subprocess.check_output(
            ['git', '-C', str(ROOT), 'show', 'HEAD:kernel/manifest.json'], text=True))
        if json.loads((ROOT / 'kernel/manifest.json').read_text()) != committed:
            raise SystemExit('kernel/manifest.json differs from the commit; commit the prepared manifest first')
        dirty.remove('kernel/manifest.json')
    if dirty:
        raise SystemExit('working tree has local changes; release only committed sources: ' + ', '.join(dirty))
    for required in ('kernel/DealPilot-Algorithm/dealpilot_algorithm', 'kernel/DealPilot-Frontend/index.html'):
        if not (ROOT / required).exists():
            raise SystemExit('missing %s; run tools/prepare_dependencies.py first' % required)
    with tarfile.open(out, 'w:gz') as archive:
        data = (commit + '\n').encode()
        info = tarfile.TarInfo('VERSION')
        info.size, info.mode = len(data), 0o644
        archive.addfile(info, io.BytesIO(data))
        for name in INCLUDE:
            source = ROOT / name
            files = [source] if source.is_file() else sorted(p for p in source.rglob('*') if p.is_file())
            for path in files:
                if not skip(path):
                    archive.add(str(path), arcname=str(path.relative_to(ROOT)), recursive=False)
    return out


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--commit', required=True)
    parser.add_argument('--out', required=True)
    args = parser.parse_args()
    print(build(args.commit, args.out))
