#!/usr/bin/env python3
"""Verify every bundled PC source byte and, when available, its Git object."""
import hashlib
import json
from pathlib import Path
import subprocess


def verify(root, check_git=False):
    root = Path(root)
    manifest = json.loads((root / 'kernel/manifest.json').read_text())
    files = manifest['files']
    assert hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest() == manifest['kernel_id']
    for relative, expected in files.items():
        data = (root / 'kernel' / relative).read_bytes()
        assert hashlib.sha256(data).hexdigest() == expected, relative
        if check_git:
            repository, path = relative.split('/', 1)
            original = subprocess.check_output(['git', '-C', str(root.parent / repository),
                                               'show', manifest['commits'][repository] + ':' + path])
            assert data == original, relative
    return {'ok': True, 'files': len(files), 'kernel_id': manifest['kernel_id'], 'commits': manifest['commits']}


if __name__ == '__main__':
    import sys
    print(json.dumps(verify(Path(__file__).resolve().parents[1], '--git' in sys.argv), ensure_ascii=False, indent=2))
