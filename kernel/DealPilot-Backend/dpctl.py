#!/usr/bin/env python3
"""Remote workbench client. No phone tools or model credentials on this client."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request, urlopen

TERMINAL = {'COMPLETED', 'CANCELLED', 'ERROR'}


class Client:
    def __init__(self, base_url='http://127.0.0.1:8765'):
        url = urlsplit(base_url)
        if url.scheme != 'http' or url.hostname not in {'127.0.0.1', 'localhost', '::1'} or url.path not in {'', '/'} or url.query or url.fragment or url.username or url.password:
            raise ValueError('Use a loopback URL over an authenticated SSH tunnel')
        self.base_url = base_url.rstrip('/')

    def request(self, path, body=None):
        data = None if body is None else json.dumps(body, ensure_ascii=False).encode()
        request = Request(self.base_url + path, data=data,
            headers={'Content-Type': 'application/json'} if data is not None else {})
        try:
            with urlopen(request, timeout=60) as response:
                return json.load(response)
        except HTTPError as error:
            raise RuntimeError('HTTP %s: %s' % (error.code, error.read().decode('utf-8', 'replace'))) from error

    def watch(self, task_id, after=0):
        path = '/api/stream?' + urlencode({'task_id': task_id, 'after': after})
        # Server closes each SSE connection after 45 s. Resume from the last
        # delivered event, and never resubmit the task on a stream failure.
        while True:
            path = '/api/stream?' + urlencode({'task_id': task_id, 'after': after})
            try:
                with urlopen(self.base_url + path, timeout=60) as stream:
                    for raw in stream:
                        line = raw.decode('utf-8').strip()
                        if line.startswith('data: '):
                            for event in json.loads(line[6:])['events']:
                                after = max(after, event['id'])
                                print(json.dumps(event, ensure_ascii=False), flush=True)
            except (URLError, OSError) as error:
                print('Stream disconnected; reconnecting after event %s: %s' % (after, error), file=sys.stderr)
                time.sleep(1)
                continue
            task = self.request('/api/tasks/' + identifier(task_id))
            if task['status'] in TERMINAL:
                # Drain events posted at the end of the last SSE connection.
                for event in self.request('/api/tasks/%s/events?after=%d' % (identifier(task_id), after)):
                    print(json.dumps(event, ensure_ascii=False), flush=True)
                return


def identifier(value):
    return quote(value, safe='')


def output(value):
    print(json.dumps(value, ensure_ascii=False, indent=2))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base-url', default='http://127.0.0.1:8765')
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('status')
    commands.add_parser('telemetry')
    commands.add_parser('deployment')
    commands.add_parser('list')
    replay = commands.add_parser('replay')
    replay.add_argument('task_id')
    replay.add_argument('request_id')
    run = commands.add_parser('run')
    run.add_argument('--text', default='')
    run.add_argument('--url', default='')
    run.add_argument('--platform', choices=['AUTO', 'JD', 'TAOBAO_FAMILY'], default='AUTO')
    run.add_argument('--quantity', type=int, default=1)
    run.add_argument('--requirements', default='')
    batch = commands.add_parser('batch', help='Queue JSON case inputs; human steps still require explicit handoff')
    batch.add_argument('cases', type=Path)
    for name in ['show', 'watch', 'report', 'export']:
        command = commands.add_parser(name)
        command.add_argument('task_id')
        if name == 'watch':
            command.add_argument('--after', type=int, default=0)
        if name == 'export':
            command.add_argument('--out', type=Path, required=True)
    control = commands.add_parser('control')
    control.add_argument('task_id')
    control.add_argument('action', choices=['pause', 'resume', 'cancel', 'choose', 'continue'])
    control.add_argument('--candidate-id')
    control.add_argument('--note', default='')
    compare = commands.add_parser('compare', help='Compare measured runs, without inventing a success grade')
    compare.add_argument('task_ids', nargs='+')
    tunnel = commands.add_parser('tunnel')
    tunnel.add_argument('destination', help='SSH account@host, or a host alias configured in ~/.ssh/config')
    tunnel.add_argument('--port', type=int, default=8765)
    args = parser.parse_args(argv)
    try:
        if args.command == 'tunnel':
            if args.destination.startswith('-') or not 1 <= args.port <= 65535:
                raise ValueError('Invalid SSH destination or port')
            return subprocess.call(['ssh', '-N', '-T', '-o', 'ExitOnForwardFailure=yes',
                '-o', 'ServerAliveInterval=30', '-L', '%d:127.0.0.1:%d' % (args.port, args.port), args.destination])
        client = Client(args.base_url)
        if args.command == 'status':
            output(client.request('/api/status'))
        elif args.command in {'telemetry', 'deployment'}:
            output(client.request('/api/' + args.command))
        elif args.command == 'replay':
            output(client.request('/api/replays', {'task_id': args.task_id, 'request_id': args.request_id}))
        elif args.command == 'list':
            output(client.request('/api/tasks'))
        elif args.command == 'run':
            output(client.request('/api/tasks', {'text': args.text, 'url': args.url,
                'source_platform': args.platform, 'quantity': args.quantity, 'requirements': args.requirements}))
        elif args.command == 'batch':
            cases = json.loads(args.cases.read_text())
            if not isinstance(cases, list) or not cases or not all(isinstance(case, dict) for case in cases):
                raise ValueError('Cases must be a nonempty JSON array of task input objects')
            # Emit each receipt immediately; a later failure must not hide already-created tasks.
            for index, case in enumerate(cases):
                output({'case_index': index, 'task': client.request('/api/tasks', case)})
        elif args.command == 'watch':
            client.watch(args.task_id, args.after)
        elif args.command == 'control':
            payload = {'action': args.action, 'note': args.note}
            if args.candidate_id:
                payload['candidate_id'] = args.candidate_id
            output(client.request('/api/tasks/' + identifier(args.task_id) + '/control', payload))
        elif args.command == 'compare':
            output([client.request('/api/tasks/' + identifier(task_id) + '/report') for task_id in args.task_ids])
        else:
            suffix = {'show': '', 'report': '/report', 'export': '/export'}[args.command]
            result = client.request('/api/tasks/' + identifier(args.task_id) + suffix)
            if args.command == 'export':
                if result['task'].get('experiment'):
                    result['experiment_snapshot'] = client.request('/artifacts/' + identifier(args.task_id) + '/experiment.json')
                args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2))
                output({'saved': str(args.out.resolve()), 'run_id': args.task_id})
            else:
                output(result)
        return 0
    except KeyboardInterrupt:
        return 130
    except (ValueError, RuntimeError, URLError, OSError) as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
