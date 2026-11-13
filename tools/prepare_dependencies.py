#!/usr/bin/env python3
"""Materialize exact component Git objects for the Android build."""
import argparse
import base64
import os
import hashlib
import io
import json
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]

def run(*args):
    return subprocess.check_output(args)

def prepare(allow_clone=False):
    lock = json.loads((ROOT / 'repositories.lock.json').read_text())
    git_env = os.environ.copy()
    token = git_env.pop('COMPONENTS_READ_TOKEN', '')
    if token:
        credential = base64.b64encode(('x-access-token:' + token).encode()).decode()
        git_env.update(GIT_CONFIG_COUNT='1', GIT_CONFIG_KEY_0='http.https://github.com/FXiao-rob/.extraheader',
                       GIT_CONFIG_VALUE_0='AUTHORIZATION: basic ' + credential)
    staged = []
    with tempfile.TemporaryDirectory(prefix='dealpilot-components-') as directory:
        temporary = Path(directory)
        for role, item in lock['components'].items():
            revision = item['commit']
            if not re.fullmatch(r'[0-9a-f]{40}', revision):
                raise ValueError('Component must be pinned to a full commit: ' + role)
            repository = ROOT.parent / item['directory']
            if not (repository / '.git').exists():
                if not allow_clone:
                    raise RuntimeError('Missing component checkout: ' + str(repository))
                subprocess.run(['git', 'clone', '--no-checkout', item['repository'], str(repository)], check=True, env=git_env)
            try:
                run('git', '-C', str(repository), 'cat-file', '-e', revision + '^{commit}')
            except subprocess.CalledProcessError:
                if not allow_clone:
                    raise
                subprocess.run(['git', '-C', str(repository), 'fetch', 'origin', revision], check=True, env=git_env)
            stage = temporary / role
            stage.mkdir()
            archive = run('git', '-C', str(repository), 'archive', revision)
            with tarfile.open(fileobj=io.BytesIO(archive)) as bundle:
                for entry in bundle.getmembers():
                    relative = Path(entry.name)
                    if relative.is_absolute() or '..' in relative.parts or entry.issym() or entry.islnk():
                        raise ValueError('Unsafe component archive entry')
                    if entry.isfile():
                        target = stage / relative
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_bytes(bundle.extractfile(entry).read())
            if role == 'frontend':
                staged.extend([(stage, ROOT / 'dependencies/frontend'),
                               (stage / 'web', ROOT / 'kernel/DealPilot-Frontend')])
            elif role == 'algorithm':
                staged.append((stage / 'dealpilot_algorithm', ROOT / 'kernel/DealPilot-Algorithm/dealpilot_algorithm'))
        for source, destination in staged:
            if destination.exists():
                shutil.rmtree(destination)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(source, destination)
    manifest_path = ROOT / 'kernel/manifest.json'
    manifest = json.loads(manifest_path.read_text())
    files = {p: digest for p, digest in manifest['files'].items()
             if p.startswith('DealPilot-Backend/')}
    for p, digest in files.items():
        if hashlib.sha256((ROOT / 'kernel' / p).read_bytes()).hexdigest() != digest:
            raise RuntimeError('Backend source differs from its manifest: ' + p)
    for component in ('DealPilot-Frontend', 'DealPilot-Algorithm'):
        for path in (ROOT / 'kernel' / component).rglob('*'):
            if path.is_file() and '__pycache__' not in path.parts and path.suffix != '.pyc':
                files[str(path.relative_to(ROOT / 'kernel'))] = hashlib.sha256(path.read_bytes()).hexdigest()
    manifest['files'] = files
    manifest['kernel_id'] = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
    manifest['component_commits'] = {role: item['commit'] for role, item in lock['components'].items()}
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n')
    return {'ok': True, 'component_commits': manifest['component_commits'], 'kernel_id': manifest['kernel_id']}

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--clone', action='store_true')
    print(json.dumps(prepare(parser.parse_args().clone), indent=2))
