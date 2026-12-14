"""One phone's kernel, in its own process.

The kernel (`mobile_host` and everything it loads) keeps module-level state and
expects to own a single phone, exactly as it did inside the APK. The gateway
therefore starts one worker process per device. The worker:

* runs `mobile_host.start(...)` with a RemoteBridge instead of the Kotlin bridge,
* serves the kernel's workbench on a loopback port (the gateway proxies it),
* serves a small loopback control API for the gateway:
    POST /poll   phone long-polls for kernel requests
    POST /reply  phone answers one request
    POST /call   the calls Kotlin used to make into mobile_host (status, control_task, ...)
    GET  /health

It prints one JSON line with its control port and secret, then serves forever.
"""

import argparse
import datetime
import hmac
import http.server
import json
import os
import secrets
import sys
import threading
import time
from pathlib import Path

from .ark import ArkClient
from .config import Config, append_jsonl
from .remote_bridge import PhoneChannel, RemoteBridge

REPO = Path(__file__).resolve().parents[2]
PYTHON_SRC = REPO / 'app/src/main/python'
KERNEL = REPO / 'kernel'
PROFILES = REPO / 'app/src/main/assets/pc-search-profiles.json'

# Calls the app used to make with Chaquopy's callAttr. Arguments are passed through.
CALLS = {'status', 'workbench_entered', 'control_active', 'control_task', 'retry_current_step',
         'message_task', 'control_guided', 'self_check'}


def now():
    return datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).isoformat(timespec='milliseconds')


def server_commit():
    value = os.environ.get('DEALPILOT_SERVER_COMMIT', '')
    if not value:
        version = REPO / 'VERSION'
        value = version.read_text().strip() if version.is_file() else ''
    return value or 'unknown'


class Worker:
    def __init__(self, device, data_dir, config):
        self.device, self.config = device, config
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.channel = PhoneChannel()
        log_path = config.log_dir / 'model.jsonl'
        self.ark = ArkClient(config.ark_key, config.model, config.ark_base, allowed_image_root=self.data_dir,
                             logger=lambda record: append_jsonl(log_path, dict(record, device=device, ts=now())))
        phone_log = config.log_dir / 'bridge.jsonl'
        self.bridge = RemoteBridge(self.channel, self.ark, self.data_dir,
                                   logger=lambda record: append_jsonl(phone_log, dict(record, device=device, ts=now())))
        self.session = secrets.token_hex(32)
        self.secret = secrets.token_hex(32)
        self.host = None
        self.info = None
        self._start_lock = threading.Lock()

    def start_kernel(self, build_info):
        with self._start_lock:
            if self.info is not None:
                return self.info
            if str(PYTHON_SRC) not in sys.path:
                sys.path.insert(0, str(PYTHON_SRC))
            import mobile_host
            self.host = mobile_host
            build = {'backend_commit': server_commit(), 'version_name': (build_info or {}).get('version_name'),
                     'app_backend_commit': (build_info or {}).get('backend_commit'), 'device': self.device}
            profiles = PROFILES.read_text(encoding='utf-8') if PROFILES.is_file() else None
            raw = mobile_host.start(str(KERNEL), str(self.data_dir), self.bridge, self.session, profiles,
                                    json.dumps(build))
            info = json.loads(raw)
            info['workbench_port'] = int(info['url'].rsplit(':', 1)[1])
            self.info = info
            return info

    def call(self, fn, args):
        if fn == 'start':
            info = self.start_kernel(args[0] if args else {})
            return json.dumps({'ok': True, 'deployment': info['deployment']}, ensure_ascii=False)
        if fn == 'check_model':
            from .checks import check_model
            return json.dumps(check_model(self.ark, self.data_dir), ensure_ascii=False)
        if fn == 'check_search':
            from .checks import check_search
            return json.dumps(check_search(self.ark), ensure_ascii=False)
        if fn == 'quick_catalog':
            if self.host is None:
                return json.dumps({'ok': False})
            from quick_shopping import catalog
            try:
                state = json.loads(self.host.status())
                if state.get('active_task_id') or state.get('queued_task_ids'):
                    return json.dumps({'ok': False})
                return json.dumps({'ok': True, 'routes': catalog()}, ensure_ascii=False)
            except (OSError, TypeError, ValueError):
                return json.dumps({'ok': False})
        if fn == 'quick_vision':
            from .quick_vision import read_frame
            if self.host is None or len(args) != 1 or not isinstance(args[0], dict):
                return json.dumps({'ok': False})
            try:
                return json.dumps(read_frame(self.ark, self.data_dir, args[0]), ensure_ascii=False)
            except (OSError, ValueError, KeyError, TypeError):
                return json.dumps({'ok': False})
        if fn not in CALLS:
            raise ValueError('unknown call')
        if self.host is None:
            if fn == 'status':
                return json.dumps({'ready': False})
            raise RuntimeError('kernel not started')
        return str(getattr(self.host, fn)(*args))

    def health(self):
        return {'ok': True, 'device': self.device, 'started': self.info is not None,
                'workbench_port': (self.info or {}).get('workbench_port'), 'session': self.session,
                'phone_connected': self.channel.connected(), 'polls': self.channel.polls}


def handler(worker):
    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_message(self, *args):
            pass

        def send(self, status, payload):
            data = payload.encode('utf-8') if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def authorized(self):
            return hmac.compare_digest(self.headers.get('X-Worker-Secret', ''), worker.secret)

        def do_GET(self):
            if not self.authorized():
                return self.send(403, {'error': 'forbidden'})
            if self.path == '/health':
                return self.send(200, worker.health())
            self.send(404, {'error': 'not_found'})

        def do_POST(self):
            if not self.authorized():
                return self.send(403, {'error': 'forbidden'})
            length = int(self.headers.get('Content-Length') or 0)
            try:
                data = json.loads(self.rfile.read(length) or b'{}')
                if self.path == '/poll':
                    wait = min(max(float(data.get('wait', 20)), 0.0), 25.0)
                    return self.send(200, {'requests': worker.channel.poll(wait)})
                if self.path == '/reply':
                    ok = worker.channel.reply(str(data['id']), {'result': data['result'], 'png_b64': data.get('png_b64')})
                    return self.send(200, {'ok': ok})
                if self.path == '/call':
                    return self.send(200, worker.call(str(data['fn']), list(data.get('args') or [])))
                self.send(404, {'error': 'not_found'})
            except Exception as error:
                self.send(500, {'error': type(error).__name__, 'message': str(error)[:400]})

    return Handler


def serve(device, data_dir, config):
    worker = Worker(device, data_dir, config)
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler(worker))
    server.daemon_threads = True
    sys.stdout.write(json.dumps({'control_port': server.server_port, 'secret': worker.secret}) + '\n')
    sys.stdout.flush()
    server.serve_forever()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--device', required=True)
    parser.add_argument('--data', required=True)
    args = parser.parse_args()
    serve(args.device, args.data, Config.load())


if __name__ == '__main__':
    main()
