"""The evaluation platform must replay the same DP code that the app runs."""
import ast
import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('sync_eval_runtime', ROOT / 'tools' / 'sync_eval_runtime.py')
sync = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(sync)


class EvalRuntimeSyncTest(unittest.TestCase):
    def test_eval_platform_copies_match_the_app_sources(self):
        problems = sync.check()
        self.assertEqual(problems, [], 'eval-platform runtime drifted from the app; run '
                         'python3 tools/sync_eval_runtime.py --write and commit the result:\n' + '\n'.join(problems))

    def test_rewrite_refuses_a_missing_import(self):
        with self.assertRaises(sync.SyncError):
            sync.rewrite(b'import os\n', [('from agents import X', 'from .shape import X')], 'x.py')

    def test_extracts_only_named_top_level_definitions(self):
        source = b'import os\n\nclass A(Exception):\n    pass\n\ndef b():\n    return 1\n\ndef c():\n    return 2\n'
        self.assertEqual(sync.top_level(source, ['A', 'b'], 'x.py'),
                         'class A(Exception):\n    pass\n\ndef b():\n    return 1\n')
        with self.assertRaises(sync.SyncError):
            sync.top_level(source, ['missing'], 'x.py')

    def test_offer_reader_replay_uses_the_server_role_suffix(self):
        # eval-platform cannot import the server; its offer_reader messages repeat
        # the suffix that server/dealpilot_server/ark.py adds to structured calls.
        tree = ast.parse((ROOT / 'eval-platform' / 'full_pipeline.py').read_text(encoding='utf-8'))
        suffix = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                      and any(getattr(target, 'id', None) == 'ROLE_SUFFIX' for target in node.targets))
        ark = ast.parse((ROOT / 'server' / 'dealpilot_server' / 'ark.py').read_text(encoding='utf-8'))
        constants = {node.value for node in ast.walk(ark) if isinstance(node, ast.Constant) and isinstance(node.value, str)}
        self.assertIn(suffix, constants)


if __name__ == '__main__':
    unittest.main()
