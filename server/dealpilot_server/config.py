"""Server configuration, read from DEALPILOT_CONFIG_DIR (default /etc/dealpilot).

  server.json   settings (model, public origin, data and log directories, limits)
  ark.key       the Ark API key, one line, readable by root and the service group
  devices.json  device tokens, stored as sha256 only (see serverctl)

Files are re-read when they change, so serverctl edits apply without a restart.
"""

import hashlib
import json
import os
import threading
from pathlib import Path

DEFAULTS = {
    'model': 'doubao-seed-2-1-lite-260915',
    'ark_base': 'https://ark.cn-beijing.volces.com/api/v3',
    'public_origin': 'https://115.190.223.196:8443',
    'data_dir': '/var/lib/dealpilot/devices',
    'log_dir': '/var/log/dealpilot',
    'listen': '127.0.0.1:8790',
    'max_body_bytes': 64 * 1024 * 1024,
}

_log_lock = threading.Lock()


def append_jsonl(path, record):
    line = json.dumps(record, ensure_ascii=False, separators=(',', ':')) + '\n'
    with _log_lock:
        try:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            with open(path, 'a', encoding='utf-8') as f:
                f.write(line)
        except OSError:
            pass


class Watched:
    def __init__(self, path, parse, default):
        self.path, self.parse, self.default = Path(path), parse, default
        self.stamp, self.value, self.lock = None, default, threading.Lock()

    def get(self):
        try:
            st = os.stat(self.path)
        except FileNotFoundError:
            return self.default
        stamp = (st.st_mtime_ns, st.st_size, st.st_ino)
        with self.lock:
            if stamp != self.stamp:
                self.value = self.parse(self.path.read_text(encoding='utf-8'))
                self.stamp = stamp
            return self.value


def _devices(text):
    devices = json.loads(text).get('devices', {})
    return {entry['sha256']: dict(entry, name=name) for name, entry in devices.items()}


class Config:
    def __init__(self, directory):
        self.directory = Path(directory)
        self._settings = Watched(self.directory / 'server.json', lambda t: dict(DEFAULTS, **json.loads(t)), dict(DEFAULTS))
        self._key = Watched(self.directory / 'ark.key', lambda t: t.strip() or None, None)
        self._devices = Watched(self.directory / 'devices.json', _devices, {})

    @classmethod
    def load(cls):
        return cls(os.environ.get('DEALPILOT_CONFIG_DIR', '/etc/dealpilot'))

    def setting(self, name):
        return self._settings.get()[name]

    def ark_key(self):
        return self._key.get()

    @property
    def model(self):
        return self.setting('model')

    @property
    def ark_base(self):
        return os.environ.get('ARK_BASE') or self.setting('ark_base')

    @property
    def log_dir(self):
        return Path(self.setting('log_dir'))

    @property
    def data_dir(self):
        return Path(self.setting('data_dir'))

    def device(self, token):
        """The enabled device for this token, or None."""
        if not token:
            return None
        entry = self._devices.get().get(hashlib.sha256(token.encode()).hexdigest())
        if entry is None or not entry.get('enabled', True):
            return None
        return entry
