"""Replayable records of floating comparisons, kept beside the device's data.

    compare-runs/<task>/run.json         admission, stores, latest checkpoint, cart
                                         operations, end state, call index
    compare-runs/<task>/call-NN.json     stage, input sent to the model, instructions,
                                         schema, raw model output, validated result
                                         or the reason it was refused, timings
    compare-runs/<task>/call-NN-K.jpg    the product crops sent with that call

Only what the comparison already sends to the model is kept: product crops and
the structured context, never a full screen. At most KEEP runs are kept per
device; older ones are removed first. Recording is diagnostics and never blocks
or alters a comparison: a failure to write is logged and ignored.
"""
import hashlib
import json
import shutil
import sys
import time
from pathlib import Path

from .compare_lease import write_record

FORMAT = 1
KEEP = 40
FOLDER = 'compare-runs'


def _digest(value):
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _stamp(wall):
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(wall))


def _best_effort(fn):
    def wrapped(self, *args, **kwargs):
        try:
            return fn(self, *args, **kwargs)
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
            print('compare-runs: %s failed: %s' % (fn.__name__, error), file=sys.stderr)
            return None
    return wrapped


class CompareRuns:
    def __init__(self, directory, wall=time.time, keep=KEEP):
        self.root = Path(directory) / FOLDER
        self.wall, self.keep = wall, keep

    def _folder(self, task):
        if not isinstance(task, str) or len(task) != 32 or not all(c in '0123456789abcdef' for c in task):
            raise ValueError('task id')
        return self.root / task

    def _load(self, task):
        return json.loads((self._folder(task) / 'run.json').read_text())

    def _write(self, task, run):
        run['updated_at'] = _stamp(self.wall())
        write_record(self._folder(task) / 'run.json', run)

    @_best_effort
    def start(self, task, *, mode, source, target, add, check, observing, instance):
        folder = self._folder(task)
        folder.mkdir(parents=True, exist_ok=True)
        now = _stamp(self.wall())
        self._write(task, dict(format=FORMAT, task=task, started_at=now, mode=mode, source=source, target=target,
                               add=add, check=check, observing=observing, resumable=bool(instance),
                               checkpoint={}, operations=[], calls=[], ended_at=None, end=None))
        self._prune()

    @_best_effort
    def call(self, task, number, *, stage, mapped, site, request_id, data, instructions, schema, crops,
             response, result, issue, provider_ms):
        """One model call: what was asked, what came back and what the server accepted."""
        folder = self._folder(task)
        if not (folder / 'run.json').exists():
            return
        names = []
        for index, raw in enumerate(crops):
            name = 'call-%02d-%d.jpg' % (number, index)
            (folder / name).write_bytes(raw)
            names.append(name)
        content = response.get('content') if isinstance(response, dict) else None
        record = dict(format=FORMAT, task=task, number=number, stage=stage, mapped=mapped, site=site,
                      request_id=request_id, input=data, instructions=instructions,
                      instructions_sha256=_digest(instructions), schema=schema, schema_sha256=_digest(schema),
                      crops=names, response_ok=bool(isinstance(response, dict) and response.get('ok')),
                      response_error=(response or {}).get('error') if isinstance(response, dict) else 'no response',
                      output=content if isinstance(content, str) else None, result=result, issue=issue,
                      provider_ms=provider_ms, at=_stamp(self.wall()))
        write_record(folder / ('call-%02d.json' % number), record)
        run = self._load(task)
        run['calls'].append(dict(number=number, stage=stage, accepted=result is not None, issue=issue))
        self._write(task, run)

    @_best_effort
    def checkpoint(self, task, data):
        run = self._load(task)
        if run.get('checkpoint') != data:
            run['checkpoint'] = data
            self._write(task, run)

    @_best_effort
    def operation(self, task, record):
        run = self._load(task)
        run['operations'].append(dict(record, at=_stamp(self.wall())))
        self._write(task, run)

    @_best_effort
    def end(self, task, state, calls):
        run = self._load(task)
        if run.get('ended_at'):
            return
        run.update(ended_at=_stamp(self.wall()), end=dict(state=state, calls=calls))
        self._write(task, run)

    def _prune(self):
        runs = sorted((p for p in self.root.iterdir() if (p / 'run.json').is_file()),
                      key=lambda p: (p / 'run.json').stat().st_mtime)
        for old in runs[:max(0, len(runs) - self.keep)]:
            shutil.rmtree(old, ignore_errors=True)
