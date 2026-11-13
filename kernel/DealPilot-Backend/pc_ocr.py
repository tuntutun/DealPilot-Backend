"""Bounded, cached OCR of saved PC screenshots. No device input or cloud API."""
from collections import OrderedDict
import hashlib
import json
import os
from pathlib import Path
import select
import subprocess
import threading
import time


class PCTextReader:
    def __init__(self, executable=None, timeout=2.0):
        self.executable = Path(executable or os.environ.get('DEALPILOT_PC_OCR',
            str(Path(__file__).parent / '.runtime' / 'pc_ocr')))
        self.timeout = timeout
        self._process = None
        self._lock = threading.RLock()
        self._cache = OrderedDict()
        self._disabled = not self.executable.is_file()
        self.binary_sha256 = hashlib.sha256(self.executable.read_bytes()).hexdigest() if not self._disabled else None

    def read(self, observation):
        path = observation.get('screenshot_path')
        if self._disabled or not path:
            return None
        started = time.monotonic()
        try:
            digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()
            key = (observation.get('observation_id'), digest)
            with self._lock:
                if key in self._cache:
                    return {**self._cache[key], 'cache_hit': True,
                            'duration_ms': round((time.monotonic() - started) * 1000, 2)}
                if self._process is None or self._process.poll() is not None:
                    self._process = subprocess.Popen([str(self.executable)], stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
                self._process.stdin.write((json.dumps({'path': str(Path(path).resolve())}) + '\n').encode())
                self._process.stdin.flush()
                deadline, content = time.monotonic() + self.timeout, b''
                while b'\n' not in content:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or not select.select([self._process.stdout], [], [], remaining)[0]:
                        self.close()
                        return None
                    chunk = os.read(self._process.stdout.fileno(), 65536)
                    if not chunk or len(content) > 1024 * 1024:
                        self.close()
                        return None
                    content += chunk
                result = json.loads(content.split(b'\n', 1)[0])
                if (not result.get('ok') or (result.get('width'), result.get('height')) !=
                        (observation.get('width'), observation.get('height'))):
                    return None
                result.update(observation_id=observation.get('observation_id'), image_sha256=digest,
                              engine_version=self.binary_sha256,
                              duration_ms=round((time.monotonic() - started) * 1000, 2), cache_hit=False)
                self._cache[key] = result
                while len(self._cache) > 16:
                    self._cache.popitem(last=False)
                return result
        except (OSError, ValueError, BrokenPipeError):
            self.close()
            return None

    def close(self):
        with self._lock:
            process, self._process = self._process, None
            if process:
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=2)
                process.stdin.close()
                process.stdout.close()
