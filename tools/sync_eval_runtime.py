#!/usr/bin/env python3
"""Keep the evaluation platform's DP code identical to the code the app runs.

eval-platform/ is released on its own, without the app tree, so it carries copies:

  full_runtime/  the guided reading and cart modules, the kernel helpers they import,
                 and the whole locked Algorithm package
  dp_runtime/    the offer interpretation step, with two mechanical adaptations

Every copy is derived from the current sources by a fixed rule: byte copy, one
extracted top-level function with a fixed header, named definitions extracted
from a module, or literal import rewrites. Nothing here is edited by hand.

  python3 tools/sync_eval_runtime.py            # check; exit 1 and list drift
  python3 tools/sync_eval_runtime.py --write    # regenerate copies and SOURCE.json

Run tools/prepare_dependencies.py first: the Algorithm files come from
kernel/DealPilot-Algorithm, materialized at the commit in repositories.lock.json.
"""
import argparse
import ast
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
EVAL = ROOT / 'eval-platform'
FULL = EVAL / 'full_runtime'
DP = EVAL / 'dp_runtime'
ALGORITHM = ROOT / 'kernel' / 'DealPilot-Algorithm'
PACKAGE = 'dealpilot_algorithm'

# full_runtime files built from one function of a larger module.
FUNCTION_HEADERS = {
    'offer_summary.py': 'import guided_pages as pages\nfrom guided_offer_recovery import pending_source_text\n\n',
}
# dp_runtime is a package: absolute imports of sibling app modules become relative.
DP_SOURCES = {
    'output.py': ('app/src/main/python/offer_interpretation.py', 'rewrite', [
        ('from offer_rule_retrieval import retrieve', 'from .rules import retrieve'),
        ('from agents import EngineError, validate_shape', 'from .shape import EngineError, validate_shape'),
    ]),
    'rules.py': ('app/src/main/python/offer_rule_retrieval.py', 'copy', None),
    # EngineError and validate_shape without the AgentEngine runtime.
    'shape.py': ('kernel/DealPilot-Backend/agents.py', 'definitions', ['EngineError', 'validate_shape']),
}
DP_EXTRA = {'__init__.py', 'SOURCE.json'}


class SyncError(RuntimeError):
    pass


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read(path):
    try:
        return path.read_bytes()
    except FileNotFoundError:
        raise SyncError('missing source: ' + str(path.relative_to(ROOT))) from None


def top_level(source, names, path):
    text = source.decode('utf-8')
    found = {node.name: ast.get_source_segment(text, node) for node in ast.parse(text).body
             if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in names}
    missing = [name for name in names if name not in found]
    if missing:
        raise SyncError('%s no longer defines %s' % (path, ', '.join(missing)))
    return '\n\n'.join(found[name] for name in names) + '\n'


def rewrite(source, replacements, path):
    text = source.decode('utf-8')
    for old, new in replacements:
        if old not in text:
            raise SyncError('%s no longer contains %r; update DP_SOURCES' % (path, old))
        text = text.replace(old, new)
    return text.encode('utf-8')


def algorithm_commit():
    lock = json.loads((ROOT / 'repositories.lock.json').read_text())['components']['algorithm']['commit']
    manifest = json.loads((ROOT / 'kernel' / 'manifest.json').read_text())
    materialized = (manifest.get('component_commits') or {}).get('algorithm')
    if not (ALGORITHM / PACKAGE).is_dir() or materialized != lock:
        raise SyncError('kernel/DealPilot-Algorithm is not materialized at the locked commit; '
                        'run python3 tools/prepare_dependencies.py first')
    return lock


def full_runtime():
    """Return {name: (bytes, source entry)} in SOURCE.json order, new Algorithm files last."""
    current = json.loads((FULL / 'SOURCE.json').read_text())
    built = {}
    for name, info in current['files'].items():
        source = info['source']
        if source.startswith(PACKAGE + '/'):
            continue  # the package is copied whole below
        if ':' in source:
            path, function = source.split(':', 1)
            if name not in FUNCTION_HEADERS:
                raise SyncError('no header recorded for extracted file ' + name)
            body = top_level(read(ROOT / path), [function], path)
            data = (FUNCTION_HEADERS[name] + body).encode('utf-8')
            built[name] = (data, {'source': source, 'adaptation': info.get('adaptation',
                                                                           'extract unchanged function with required imports')})
        else:
            built[name] = (read(ROOT / source), {'source': source})
    order = [n for n in current['files'] if n.startswith(PACKAGE + '/')]
    package = ALGORITHM / PACKAGE
    files = sorted(str(p.relative_to(ALGORITHM)) for p in package.rglob('*')
                   if p.is_file() and '__pycache__' not in p.parts and p.suffix != '.pyc')
    for relative in [n for n in order if n in files] + [n for n in files if n not in order]:
        built[relative] = (read(ALGORITHM / relative), {'source': relative})
    return built


def dp_runtime():
    built = {}
    for name, (path, kind, argument) in DP_SOURCES.items():
        source = read(ROOT / path)
        if kind == 'copy':
            data = source
        elif kind == 'rewrite':
            data = rewrite(source, argument, path)
        else:
            data = top_level(source, argument, path).encode('utf-8')
        built[name] = (data, {'source': path, 'source_sha256': sha(source)})
    return built


def compare(directory, built, allowed_extra):
    """List every difference between the generated copies and the committed ones."""
    problems = []
    recorded = json.loads((directory / 'SOURCE.json').read_text())['files']
    label = directory.name + '/'
    for name, (data, entry) in built.items():
        path = directory / name
        if not path.is_file():
            problems.append(label + name + ': missing copy')
        elif path.read_bytes() != data:
            problems.append(label + name + ': differs from ' + entry['source'])
        info = recorded.get(name)
        if not info or info.get('sha256') != sha(data) or any(info.get(k) != v for k, v in entry.items()):
            problems.append(label + name + ': SOURCE.json entry is stale')
    for name in recorded:
        if name not in built:
            problems.append(label + name + ': listed in SOURCE.json but no longer has a source')
    for path in directory.rglob('*'):
        name = str(path.relative_to(directory))
        if path.is_file() and '__pycache__' not in path.parts and path.suffix != '.pyc' \
                and name not in built and name not in allowed_extra:
            problems.append(label + name + ': file without a source')
    return problems


def check():
    algorithm_commit()
    return compare(FULL, full_runtime(), {'SOURCE.json'}) + compare(DP, dp_runtime(), DP_EXTRA)


def app_version():
    match = re.search(r'versionName = "([^"]+)"', (ROOT / 'app' / 'build.gradle.kts').read_text())
    return match.group(1) if match else None


def head_commit():
    try:
        return subprocess.check_output(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], text=True,
                                       stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def write(directory, built, metadata):
    source_path = directory / 'SOURCE.json'
    current = json.loads(source_path.read_text())
    for name, (data, _) in built.items():
        path = directory / name
        if not path.is_file() or path.read_bytes() != data:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
    removed = []
    for name in list(current['files']):
        if name not in built and (directory / name).is_file():
            (directory / name).unlink()
            removed.append(name)
    # backend_commit names the commit the copies were taken from; the copies are
    # unchanged by the commit that records them.
    updated = {k: v for k, v in current.items() if k != 'files'}
    updated.update({k: v for k, v in metadata.items() if k in current or k == 'algorithm_commit' and directory == FULL})
    updated['files'] = {name: {**entry, 'sha256': sha(data)} for name, (data, entry) in built.items()}
    source_path.write_text(json.dumps(updated, indent=2, ensure_ascii=False) + '\n')
    return removed


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--write', action='store_true', help='regenerate the copies and SOURCE.json')
    args = parser.parse_args()
    try:
        commit = algorithm_commit()
        if args.write:
            metadata = {'backend_commit': head_commit(), 'app_version': app_version(), 'algorithm_commit': commit}
            metadata = {k: v for k, v in metadata.items() if v}
            removed = write(FULL, full_runtime(), metadata) + write(DP, dp_runtime(), metadata)
            for name in removed:
                print('removed ' + name)
        problems = check()
    except SyncError as error:
        print('error: ' + str(error), file=sys.stderr)
        return 2
    if problems:
        print('eval-platform runtime differs from the app sources '
              '(run python3 tools/sync_eval_runtime.py --write):')
        print('\n'.join('  ' + p for p in problems))
        return 1
    print('eval-platform runtime matches the app sources')
    return 0


if __name__ == '__main__':
    sys.exit(main())
