import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_floating_compare as base  # noqa: E402  (a module, so its tests are not collected twice)
from dealpilot_server.compare_runs import CompareRuns  # noqa: E402


class CompareRunsTest(unittest.TestCase):
    """Every floating comparison leaves a replayable record of its model calls."""

    setUp = base.CompareTest.setUp
    begin = base.CompareTest.begin
    vision = base.CompareTest.vision
    control = base.CompareTest.control

    def runs(self):
        return self.session.runs.root

    def flow(self):
        self.begin(source='jd', target='tm')
        self.vision('selection', {'qty': 2}, self.product)
        self.control('target', 1)
        cards = [dict(id=i, shop='店' + str(i)) for i in range(1, 9)]
        self.vision('rank', dict(cards=cards), {'items': [dict(self.pick, id=i) for i in range(1, 9)]}, 5)
        return self.runs() / self.tag['task']

    def test_calls_inputs_outputs_and_crops_are_kept(self):
        folder = self.flow()
        self.control('stop', 2)
        run = json.loads((folder / 'run.json').read_text())
        self.assertEqual((run['mode'], run['source'], run['target']), ('detail', 'jd', 'tm'))
        self.assertEqual([(c['number'], c['stage'], c['accepted']) for c in run['calls']],
                         [(1, 'selection', True), (2, 'rank', True)])
        self.assertEqual(run['end'], {'state': 'stopped', 'calls': 2})
        rank = json.loads((folder / 'call-02.json').read_text())
        sent = self.ark.answer.call_args[0][0]
        self.assertEqual(rank['input'], sent['input'])
        self.assertEqual(rank['instructions'], sent['instructions'])
        self.assertEqual(rank['schema'], sent['schema'])
        self.assertEqual(rank['request_id'], sent['request_id'])
        self.assertEqual(json.loads(rank['output']), {'items': [dict(self.pick, id=i) for i in range(1, 9)]})
        self.assertEqual(len(rank['crops']), 5)
        self.assertTrue(all((folder / name).read_bytes()[:2] == b'\xff\xd8' for name in rank['crops']))
        self.assertEqual(sorted(p.name for p in folder.iterdir() if p.suffix == '.jpg'),
                         sorted(['call-01-0.jpg'] + ['call-02-%d.jpg' % i for i in range(5)]))

    def test_refused_and_failed_outputs_keep_the_reason(self):
        self.begin()
        self.ark.answer.return_value = dict(ok=True, content='not json')
        self.session.call('compare_vision', dict(self.tag, stage='selection', context={'qty': 2}, crops=[self.encoded]))
        self.ark.answer.return_value = dict(ok=False, error='timeout')
        self.session.call('compare_vision', dict(self.tag, stage='selection', context={'qty': 2}, crops=[self.encoded]))
        folder = self.runs() / self.tag['task']
        first, second = (json.loads((folder / name).read_text()) for name in ('call-01.json', 'call-02.json'))
        self.assertEqual((first['result'], first['issue'], first['output']), (None, 'invalid_json', 'not json'))
        self.assertEqual((second['response_ok'], second['response_error'], second['issue']), (False, 'timeout', 'provider'))

    def test_checkpoint_and_expiry_are_recorded(self):
        # Checkpoints belong to resumable (instance) comparisons.
        self.tag['instance'] = 'b' * 32
        self.begin(instance='b' * 32)
        self.session.call('compare_control', dict(self.tag, revision=0, action='heartbeat',
                                                  checkpoint=dict(seq=1, firstCents=12900, qty=2)))
        self.now = 1000
        self.session.call('compare_status', dict(self.tag))
        run = json.loads((self.runs() / self.tag['task'] / 'run.json').read_text())
        self.assertEqual(run['checkpoint']['firstCents'], 12900)
        self.assertEqual(run['end']['state'], 'expired')

    def test_old_runs_are_removed_first(self):
        recorder = CompareRuns(self.session.directory, keep=2)
        for n in range(3):
            recorder.start('%032x' % n, mode='detail', source='jd', target='tb', add='off', check=False,
                           observing=False, instance='')
        self.assertEqual(sorted(p.name for p in recorder.root.iterdir()), ['%032x' % 1, '%032x' % 2])

    def test_a_recording_failure_never_breaks_the_comparison(self):
        self.session.runs.root.parent.mkdir(parents=True, exist_ok=True)
        self.session.runs.root.write_text('not a folder')
        self.assertTrue(self.begin()['ok'])
        self.assertTrue(self.vision('selection', {'qty': 2}, self.product)['ok'])


if __name__ == '__main__':
    unittest.main()
