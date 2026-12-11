"""Public entry point of the DealPilot server (behind nginx, which terminates TLS).

Every request is authenticated with a device token: the app sends it as
`Authorization: Bearer <token>`, and its WebView sends it as the
`dp_mobile_session` cookie (the same cookie the on-phone workbench used).
Each device gets its own worker process (see worker.py), started on demand.

  GET  /healthz
  POST /v1/device/poll    phone long-polls for kernel requests
  POST /v1/device/reply   phone answers one request
  POST /v1/device/call    app -> kernel calls (start, status, control_task, ...)
  *                       the device's workbench, proxied to its worker
"""

import http.client
import http.server
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from .config import Config, append_jsonl

SERVER_DIR = Path(__file__).resolve().parents[1]
HOP_BY_HOP = {'connection', 'keep-alive', 'proxy-authenticate', 'proxy-authorization', 'te', 'trailers',
              'transfer-encoding', 'upgrade', 'host', 'cookie', 'authorization', 'origin', 'content-length',
              'x-forwarded-for', 'x-forwarded-proto', 'x-real-ip'}
API = {'/v1/device/poll': '/poll', '/v1/device/reply': '/reply', '/v1/device/call': '/call'}


class WorkerProcess:
    def __init__(self, name, data_dir, log):
        self.name, self.log = name, log
        env = dict(os.environ, PYTHONPATH=str(SERVER_DIR) + os.pathsep + os.environ.get('PYTHONPATH', ''),
                   PYTHONUNBUFFERED='1')
        self.process = subprocess.Popen(
            [sys.executable, '-m', 'dealpilot_server.worker', '--device', name, '--data', str(data_dir)],
            stdout=subprocess.PIPE, stdin=subprocess.DEVNULL, env=env, cwd=str(SERVER_DIR))
        line = self.process.stdout.readline()
        if not line:
            raise RuntimeError('worker for %s exited during start' % name)
        handshake = json.loads(line)
        self.port, self.secret = handshake['control_port'], handshake['secret']
        # Drain anything the kernel prints so the worker never blocks on a full pipe.
        threading.Thread(target=self._drain, daemon=True).start()
        self.workbench_port, self.session = None, None
        log({'event': 'worker_started', 'device': name, 'pid': self.process.pid})

    def _drain(self):
        for line in self.process.stdout:
            sys.stderr.write('[%s] %s' % (self.name, line.decode('utf-8', 'replace')))

    def alive(self):
        return self.process.poll() is None

    def request(self, method, path, body=None, timeout=60):
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=timeout)
        try:
            connection.request(method, path, body=body, headers={'X-Worker-Secret': self.secret,
                                                                 'Content-Type': 'application/json'})
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    def workbench(self):
        if self.workbench_port is None:
            status, data = self.request('GET', '/health', timeout=5)
            health = json.loads(data)
            if status == 200 and health.get('started'):
                self.workbench_port, self.session = health['workbench_port'], health['session']
        return self.workbench_port, self.session

    def stop(self):
        if self.alive():
            self.process.terminate()


class Gateway:
    def __init__(self, config):
        self.config = config
        self.workers = {}
        self.lock = threading.Lock()
        self.log = lambda record: append_jsonl(config.log_dir / 'gateway.jsonl',
                                               dict(record, ts=time.strftime('%Y-%m-%dT%H:%M:%S%z')))

    def worker(self, device):
        name = device['name']
        with self.lock:
            current = self.workers.get(name)
            if current is not None and current.alive():
                return current
            if current is not None:
                self.log({'event': 'worker_exited', 'device': name, 'code': current.process.returncode})
            data_dir = self.config.data_dir / name / 'mobile-data'
            data_dir.mkdir(parents=True, exist_ok=True)
            self.workers[name] = WorkerProcess(name, data_dir, self.log)
            return self.workers[name]

    def shutdown(self):
        for worker in self.workers.values():
            worker.stop()


def cookie(headers, name):
    for header in headers.get_all('Cookie', []):
        for pair in header.split(';'):
            key, _, value = pair.strip().partition('=')
            if key == name:
                return value
    return ''


def make_handler(gateway):
    config = gateway.config

    class Handler(http.server.BaseHTTPRequestHandler):
        server_version = 'dealpilot-server'
        sys_version = ''

        def log_message(self, *args):
            pass

        def send_json(self, status, payload):
            data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(data)

        def body(self):
            length = int(self.headers.get('Content-Length') or 0)
            if length > config.setting('max_body_bytes'):
                raise ValueError('body too large')
            return self.rfile.read(length) if length else b''

        def device(self, workbench):
            header = self.headers.get('Authorization', '')
            token = header[7:].strip() if header.startswith('Bearer ') else ''
            if workbench and not token:
                token = cookie(self.headers, 'dp_mobile_session')
            return config.device(token)

        def handle_any(self):
            path = self.path.split('?', 1)[0]
            if path == '/healthz':
                return self.send_json(200, {'ok': True, 'ark_key_loaded': bool(config.ark_key())})
            api = API.get(path)
            device = self.device(workbench=api is None)
            if device is None:
                self.body()
                return self.send_json(401, {'error': 'device_unauthorized', 'message': '设备 token 无效或已停用'})
            try:
                worker = gateway.worker(device)
            except Exception as error:
                return self.send_json(503, {'error': 'worker_unavailable', 'message': str(error)[:200]})
            if api is not None:
                if self.command != 'POST':
                    return self.send_json(405, {'error': 'method_not_allowed'})
                body = self.body()
                try:
                    status, data = worker.request('POST', api, body, timeout=180)
                except OSError as error:
                    return self.send_json(502, {'error': 'worker_unreachable', 'message': type(error).__name__})
                self.send_response(status)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.send_header('Content-Length', str(len(data)))
                self.send_header('Cache-Control', 'no-store')
                self.end_headers()
                self.wfile.write(data)
                if api == '/call':
                    try:
                        fn = json.loads(body or b'{}').get('fn')
                    except ValueError:
                        fn = None
                    if fn not in ('status',):
                        gateway.log({'event': 'call', 'device': device['name'], 'fn': fn, 'status': status})
                return
            self.proxy_workbench(worker)

        def proxy_workbench(self, worker):
            port, session = worker.workbench()
            if port is None:
                self.body()
                return self.send_json(503, {'error': 'workbench_not_ready', 'message': '购物助手尚未在服务端启动，请回到 App 重试'})
            origin = self.headers.get('Origin')
            local = 'http://127.0.0.1:%d' % port
            if origin is not None and origin != config.setting('public_origin'):
                self.body()
                return self.send_json(403, {'error': 'untrusted_origin'})
            headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP_BY_HOP}
            headers.update({'Host': '127.0.0.1:%d' % port, 'Cookie': 'dp_mobile_session=' + session})
            if origin is not None:
                headers['Origin'] = local
            body = self.body()
            if body or self.command in ('POST', 'PUT', 'PATCH'):
                headers['Content-Length'] = str(len(body))
            connection = http.client.HTTPConnection('127.0.0.1', port, timeout=3600)
            try:
                connection.request(self.command, self.path, body=body or None, headers=headers)
                response = connection.getresponse()
                self.send_response(response.status, response.reason)
                length = response.getheader('Content-Length')
                for key, value in response.getheaders():
                    if key.lower() not in HOP_BY_HOP or key.lower() == 'content-length':
                        self.send_header(key, value)
                self.end_headers()
                if length is not None:
                    remaining = int(length)
                    while remaining > 0:
                        chunk = response.read(min(65536, remaining))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        remaining -= len(chunk)
                else:
                    # Streams (the workbench's server-sent events) end when either side closes.
                    while True:
                        chunk = response.read1(65536)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                connection.close()

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = handle_any

    return Handler


def main():
    config = Config.load()
    gateway = Gateway(config)
    host, port = config.setting('listen').rsplit(':', 1)
    server = http.server.ThreadingHTTPServer((host, int(port)), make_handler(gateway))
    server.daemon_threads = True
    try:
        server.serve_forever()
    finally:
        gateway.shutdown()


if __name__ == '__main__':
    main()
