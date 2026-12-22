"""The evaluation platform must replay the same DP code that the app runs."""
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


if __name__ == '__main__':
    unittest.main()
