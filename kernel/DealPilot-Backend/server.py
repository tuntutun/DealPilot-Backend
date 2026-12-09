"""Loopback-only HTTP API for the USB ADB DealPilot workbench."""

import argparse
import base64
import binascii
from contextlib import nullcontext
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import hashlib
import json
import mimetypes
import os
from pathlib import Path
import re
import socket
import stat
import struct
import threading
import time
from urllib.parse import parse_qs, unquote, urlsplit
import uuid
import zlib
from timing import span


VERSION = "0.2.0"
MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_TOTAL_IMAGE_BYTES = 16 * 1024 * 1024
MAX_BODY_BYTES = 24 * 1024 * 1024
MAX_IMAGES = 8
MAX_IMAGE_PIXELS = 40000000
MAX_IMAGE_DIMENSION = 16384
_SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z")
_IMAGE_TYPES = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}


class RequestError(Exception):
    def __init__(self, status, error, detail=None):
        super().__init__(detail or error)
        self.status, self.error, self.detail = status, error, detail


def _loopback(host):
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _image_info(data):
    """Read supported raster headers without importing third-party decoders."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        position, dimensions, saw_data, saw_end = 8, None, False, False
        while position + 12 <= len(data):
            size = struct.unpack(">I", data[position:position + 4])[0]
            tag = data[position + 4:position + 8]
            end = position + 12 + size
            if end > len(data):
                raise ValueError("Truncated PNG chunk")
            payload = data[position + 8:position + 8 + size]
            crc = struct.unpack(">I", data[position + 8 + size:end])[0]
            if zlib.crc32(tag + payload) & 0xffffffff != crc:
                raise ValueError("Invalid PNG checksum")
            if dimensions is None:
                if tag != b"IHDR" or size != 13:
                    raise ValueError("PNG must begin with IHDR")
                width, height, depth, colour, compression, filtering, interlace = struct.unpack(">IIBBBBB", payload)
                allowed_depths = {0: {1, 2, 4, 8, 16}, 2: {8, 16}, 3: {1, 2, 4, 8},
                                  4: {8, 16}, 6: {8, 16}}
                if depth not in allowed_depths.get(colour, set()) or compression or filtering or interlace not in (0, 1):
                    raise ValueError("Invalid PNG image header")
                dimensions = (width, height)
            elif tag == b"IHDR":
                raise ValueError("Duplicate PNG image header")
            if tag == b"IDAT" and size:
                saw_data = True
            if tag == b"IEND":
                if size or end != len(data):
                    raise ValueError("Invalid PNG end marker")
                saw_end = True
                break
            position = end
        if not dimensions or not saw_data or not saw_end:
            raise ValueError("Incomplete PNG image")
        return "image/png", dimensions[0], dimensions[1]

    if data.startswith(b"\xff\xd8"):
        if not data.endswith(b"\xff\xd9"):
            raise ValueError("Incomplete JPEG image")
        position, dimensions, saw_scan = 2, None, False
        frame_markers = {0xc0, 0xc1, 0xc2, 0xc3, 0xc5, 0xc6, 0xc7, 0xc9, 0xca, 0xcb, 0xcd, 0xce, 0xcf}
        while position < len(data) - 2:
            if data[position] != 0xff:
                raise ValueError("Invalid JPEG marker")
            while position < len(data) and data[position] == 0xff:
                position += 1
            if position >= len(data):
                break
            marker = data[position]
            position += 1
            if marker in {0x01, 0xd8} or 0xd0 <= marker <= 0xd7:
                continue
            if marker == 0xd9 or position + 2 > len(data):
                break
            length = int.from_bytes(data[position:position + 2], "big")
            if length < 2 or position + length > len(data):
                raise ValueError("Truncated JPEG segment")
            payload = data[position + 2:position + length]
            if marker in frame_markers:
                if len(payload) < 6:
                    raise ValueError("Invalid JPEG dimensions")
                dimensions = (int.from_bytes(payload[3:5], "big"), int.from_bytes(payload[1:3], "big"))
            if marker == 0xda:
                saw_scan = True
                break
            position += length
        if not dimensions or not saw_scan:
            raise ValueError("JPEG image lacks dimensions or scan")
        return "image/jpeg", dimensions[0], dimensions[1]

    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        if len(data) < 20 or int.from_bytes(data[4:8], "little") + 8 != len(data):
            raise ValueError("Invalid WebP container size")
        position, dimensions, saw_frame = 12, None, False
        while position + 8 <= len(data):
            tag = data[position:position + 4]
            size = int.from_bytes(data[position + 4:position + 8], "little")
            end = position + 8 + size
            if end > len(data):
                raise ValueError("Truncated WebP chunk")
            payload = data[position + 8:end]
            if tag == b"VP8X":
                if size != 10:
                    raise ValueError("Invalid extended WebP header")
                dimensions = (int.from_bytes(payload[4:7], "little") + 1,
                              int.from_bytes(payload[7:10], "little") + 1)
            elif tag == b"VP8 ":
                if size < 10 or payload[3:6] != b"\x9d\x01\x2a":
                    raise ValueError("Invalid WebP frame")
                dimensions = dimensions or (int.from_bytes(payload[6:8], "little") & 0x3fff,
                                            int.from_bytes(payload[8:10], "little") & 0x3fff)
                saw_frame = True
            elif tag == b"VP8L":
                if size < 5 or payload[0] != 0x2f:
                    raise ValueError("Invalid lossless WebP frame")
                bits = int.from_bytes(payload[1:5], "little")
                dimensions = dimensions or ((bits & 0x3fff) + 1, ((bits >> 14) & 0x3fff) + 1)
                saw_frame = True
            elif tag == b"ANMF":
                saw_frame = size >= 16
            position = end + (size & 1)
        if position != len(data) or not dimensions or not saw_frame:
            raise ValueError("Incomplete WebP image")
        return "image/webp", dimensions[0], dimensions[1]
    raise ValueError("Only PNG, JPEG, and WebP raster images are supported")


def _task_input(body):
    result = {}
    for field, maximum in (("text", 20000), ("url", 4096), ("requirements", 20000)):
        value = body.get(field, "")
        if not isinstance(value, str) or len(value) > maximum:
            raise RequestError(400, "invalid_input", "%s must be a string of at most %d characters" % (field, maximum))
        result[field] = value.strip()
    if result["url"]:
        parsed = urlsplit(result["url"])
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
            raise RequestError(400, "invalid_url", "Product URLs must use http or https and contain no credentials")
    platform = body.get("source_platform", "AUTO")
    if not isinstance(platform, str) or platform not in {"AUTO", "TAOBAO_FAMILY", "JD"}:
        raise RequestError(400, "invalid_platform", "source_platform must be AUTO, TAOBAO_FAMILY, or JD")
    quantity = body.get("quantity", 1)
    if isinstance(quantity, bool) or not isinstance(quantity, int) or not 1 <= quantity <= 9999:
        raise RequestError(400, "invalid_quantity", "quantity must be an integer between 1 and 9999")
    result.update(source_platform=platform, quantity=quantity)
    if 'conversation_mode' in body:
        if not isinstance(body['conversation_mode'], bool):
            raise RequestError(400, 'invalid_input', 'conversation_mode must be boolean')
        result['conversation_mode'] = body['conversation_mode']
    images = body.get("images", [])
    if not isinstance(images, list) or len(images) > MAX_IMAGES:
        raise RequestError(400, "invalid_images", "images must be a list of at most %d images" % MAX_IMAGES)
    uploads, total = [], 0
    for image in images:
        if not isinstance(image, dict) or not isinstance(image.get("data"), str):
            raise RequestError(400, "invalid_image", "Each image needs base64 data")
        name, declared, encoded = image.get("name", "image"), image.get("type", ""), image["data"]
        if not isinstance(name, str) or len(name) > 255 or not isinstance(declared, str):
            raise RequestError(400, "invalid_image", "Invalid image name or MIME type")
        if encoded.startswith("data:"):
            header, separator, encoded = encoded.partition(",")
            if not separator or not header.endswith(";base64"):
                raise RequestError(400, "invalid_image", "Image data URLs must use base64")
            inferred = header[5:-7]
            if declared and declared != inferred:
                raise RequestError(400, "image_type_mismatch", "Image MIME type disagrees with its data URL")
            declared = declared or inferred
        if declared and declared not in _IMAGE_TYPES:
            raise RequestError(415, "unsupported_image", "Only PNG, JPEG, and WebP images are accepted")
        if len(encoded) > ((MAX_IMAGE_BYTES + 2) // 3) * 4:
            raise RequestError(413, "image_too_large", "Each image must be at most 8 MiB")
        try:
            data = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error):
            raise RequestError(400, "invalid_image", "Image data is not valid base64")
        total += len(data)
        if len(data) > MAX_IMAGE_BYTES or total > MAX_TOTAL_IMAGE_BYTES:
            raise RequestError(413, "images_too_large", "Images exceed the 8 MiB per-file or 16 MiB total limit")
        try:
            actual, width, height = _image_info(data)
        except ValueError as error:
            raise RequestError(400, "invalid_image", str(error))
        if declared and declared != actual:
            raise RequestError(400, "image_type_mismatch", "Image bytes do not match the declared MIME type")
        if not 0 < width <= MAX_IMAGE_DIMENSION or not 0 < height <= MAX_IMAGE_DIMENSION or width * height > MAX_IMAGE_PIXELS:
            raise RequestError(413, "image_dimensions_too_large", "Image dimensions exceed the allowed raster size")
        uploads.append({"name": name.replace("\\", "/").rsplit("/", 1)[-1] or "image",
                        "type": actual, "width": width, "height": height, "size": len(data), "data": data})
    if not result["text"] and not result["url"] and not uploads:
        raise RequestError(400, "empty_task", "Provide text, a product URL, or at least one image")
    result["images"] = []
    return result, uploads


class _LocalHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, *args, **kwargs):
        self.stopping = threading.Event()
        super().__init__(*args, **kwargs)

    def shutdown(self):
        self.stopping.set()
        super().shutdown()

    def server_close(self):
        self.stopping.set()
        super().server_close()


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "DealPilot-Lab/" + VERSION
    sys_version = ""

    def setup(self):
        super().setup()
        self.connection.settimeout(20)

    def log_message(self, format, *args):
        # Runtime events are the audit trail; never log submitted bodies/URLs.
        pass

    def _send(self, status, body=b"", content_type="application/json; charset=utf-8", headers=None):
        self._http_status = status
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status, body):
        encoded = json.dumps(body, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
        self._send(status, encoded)

    def _guard(self):
        host_values = self.headers.get_all("Host", [])
        if len(host_values) != 1:
            raise RequestError(403, "untrusted_host", "A loopback Host header is required")
        host = host_values[0]
        try:
            address = urlsplit("//" + host)
            trusted_host = (not address.username and not address.password and not address.path
                            and address.hostname and _loopback(address.hostname)
                            and (address.port or 80) == self.server.server_port)
        except ValueError:
            trusted_host = False
        if not trusted_host or not _loopback(self.client_address[0]):
            raise RequestError(403, "untrusted_host", "Only this local loopback server is accessible")
        if self.command in {"POST", "PATCH", "PUT", "DELETE", "OPTIONS"}:
            origins = self.headers.get_all("Origin", [])
            if len(origins) > 1 or (origins and origins[0] not in self.server.allowed_origins):
                raise RequestError(403, "untrusted_origin", "Cross-origin writes are not allowed")
            if self.headers.get("Sec-Fetch-Site", "") == "cross-site":
                raise RequestError(403, "untrusted_origin", "Cross-site writes are not allowed")

    def _body(self, optional=False):
        if self.headers.get("Transfer-Encoding"):
            raise RequestError(400, "unsupported_transfer_encoding", "Send a JSON body with Content-Length")
        lengths = self.headers.get_all("Content-Length", [])
        if not lengths and optional:
            return {}
        try:
            length = int(lengths[0]) if len(lengths) == 1 else -1
        except ValueError:
            length = -1
        if length < 0:
            raise RequestError(411, "content_length_required", "A valid Content-Length is required")
        if length > MAX_BODY_BYTES:
            self.close_connection = True
            raise RequestError(413, "body_too_large", "Request body exceeds 24 MiB")
        if length == 0 and optional:
            return {}
        if self.headers.get_content_type() != "application/json":
            raise RequestError(415, "json_required", "Use Content-Type: application/json")
        raw = self.rfile.read(length)
        if len(raw) != length:
            raise RequestError(400, "truncated_body", "Request body is incomplete")
        try:
            body = json.loads(raw.decode("utf-8"), parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
        except (ValueError, UnicodeDecodeError):
            raise RequestError(400, "invalid_json", "Request body must be valid UTF-8 JSON")
        if not isinstance(body, dict):
            raise RequestError(400, "object_required", "The JSON body must be an object")
        return body

    @staticmethod
    def _id(value):
        if not _SAFE_ID.fullmatch(value):
            raise RequestError(400, "invalid_identifier", "Invalid task, experience, or version identifier")
        return value

    def _task(self, task_id):
        task = self.server.store.get_task(self._id(task_id))
        if task is None:
            raise RequestError(404, "task_not_found", "No task has this identifier")
        return task

    def _experience(self, entry_id):
        entry = self.server.store.get_experience(self._id(entry_id))
        if entry is None:
            raise RequestError(404, "experience_not_found", "No experience has this identifier")
        return entry

    def _event_query(self, query):
        raw_after = query.get("after", [self.headers.get("Last-Event-ID", "0")])[0]
        try:
            after = int(raw_after)
        except (ValueError, TypeError):
            raise RequestError(400, "invalid_cursor", "after must be a non-negative event identifier")
        if not 0 <= after <= 9223372036854775807:
            raise RequestError(400, "invalid_cursor", "after must be a non-negative event identifier")
        task_id = query.get("task_id", [None])[0] or None
        if task_id is not None:
            self._id(task_id)
        return after, task_id

    def _stream(self, after, task_id):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.close_connection = True
        if self.command == "HEAD":
            return
        started = heartbeat = time.monotonic()
        try:
            self.wfile.write(b": connected\n\n")
            self.wfile.flush()
            while not self.server.stopping.is_set() and time.monotonic() - started < 45:
                events = self.server.store.events(task_id, after)
                if events:
                    after = events[-1]["id"]
                    payload = json.dumps({"events": events}, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
                    self.wfile.write(("id: %d\nevent: update\ndata: %s\n\n" % (after, payload)).encode("utf-8"))
                    self.wfile.flush()
                    heartbeat = time.monotonic()
                    if len(events) == 1000:
                        continue
                elif time.monotonic() - heartbeat >= 10:
                    self.wfile.write(b": heartbeat\n\n")
                    self.wfile.flush()
                    heartbeat = time.monotonic()
                self.server.stopping.wait(0.25)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass

    def _serve_file(self, base, relative, artifact=False):
        if not relative or any(part in {"", ".", ".."} or part.startswith(".") for part in relative.split("/")):
            raise RequestError(403, "unsafe_path", "Invalid file path")
        base = Path(base).resolve()
        candidate = base
        for part in relative.split("/"):
            candidate = candidate / part
            if candidate.is_symlink():
                raise RequestError(403, "unsafe_path", "Symbolic links are not served")
        try:
            path = candidate.resolve(strict=True)
            path.relative_to(base)
        except (ValueError, RuntimeError):
            raise RequestError(403, "unsafe_path", "The file is outside its allowed directory")
        except FileNotFoundError:
            raise RequestError(404, "file_not_found", "The requested evidence or asset does not exist")
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        try:
            descriptor = os.open(str(path), flags)
        except OSError:
            raise RequestError(404, "file_not_found", "The requested evidence or asset is unavailable")
        with os.fdopen(descriptor, "rb") as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise RequestError(403, "unsafe_path", "Only regular files are served")
            image_mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
            content_type = image_mime.get(path.suffix.lower(), "application/octet-stream") if artifact else (
                mimetypes.guess_type(str(path))[0] or "application/octet-stream")
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(info.st_size))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            if artifact and content_type == "application/octet-stream":
                self.send_header("Content-Disposition", "attachment")
            if not artifact:
                self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
            self.end_headers()
            if self.command != "HEAD":
                while True:
                    chunk = source.read(65536)
                    if not chunk:
                        break
                    self.wfile.write(chunk)

    def _create_task(self):
        task_input, uploads = _task_input(self._body())
        store, runtime = self.server.store, self.server.runtime
        runtime_lock = getattr(runtime, '_condition', None)
        with (runtime_lock if hasattr(runtime_lock, '__enter__') else store._lock):
            task = store.create_task(task_input)
            task_id = task["id"]
            try:
                if uploads:
                    task_dir = store.data_dir / "tasks" / task_id
                    task_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
                    images = []
                    for image in uploads:
                        filename = "input-%s%s" % (uuid.uuid4().hex, _IMAGE_TYPES[image["type"]])
                        path = task_dir / filename
                        with path.open("xb") as output:
                            output.write(image["data"])
                        metadata = {key: value for key, value in image.items() if key != "data"}
                        metadata.update(path=str(path), url="/artifacts/%s/%s" % (task_id, filename))
                        images.append(metadata)
                    task_input["images"] = images
                    task = store.update_task(task_id, {"input": task_input})
                runtime.submit(task_id)
            except Exception as error:
                store.update_task(task_id, {"status": "ERROR", "error": str(error)})
                store.event(task_id, "ERROR", message="Task could not be submitted", data={"detail": str(error)})
                raise RequestError(503, "task_submit_failed", "Task %s: %s" % (task_id, error))
        self._json(201, self.server.store.get_task(task_id))

    def _dispatch(self):
        self._guard()
        parsed = urlsplit(self.path)
        try:
            path = unquote(parsed.path, errors="strict")
            query = parse_qs(parsed.query, keep_blank_values=True, max_num_fields=32)
        except (ValueError, UnicodeDecodeError):
            raise RequestError(400, "invalid_path", "Invalid URL encoding or query")
        if "\x00" in path or "\\" in path or not path.startswith("/"):
            raise RequestError(400, "invalid_path", "Invalid URL path")
        method = self.command
        segments = path.strip("/").split("/")
        if method == "OPTIONS":
            self._send(204, b"", headers={"Allow": "GET, HEAD, POST, PATCH, DELETE, OPTIONS"})
            return
        if method in {"GET", "HEAD"}:
            self._get(path, segments, query)
        elif method == "POST":
            self._post(path, segments)
        elif method == "PATCH":
            self._patch(path, segments)
        elif method == "DELETE":
            self._delete(path, segments)
        else:
            raise RequestError(405, "method_not_allowed")

    def _get(self, path, segments, query):
        store, runtime = self.server.store, self.server.runtime
        if path == "/api/health":
            self._json(200, {"ok": True, "version": VERSION, "runtime": runtime.status()})
        elif path == "/api/status":
            self._json(200, runtime.status())
        elif path == '/api/telemetry':
            exporter = getattr(self.server, 'telemetry', None)
            self._json(200, exporter.status() if exporter else {'state': 'NOT_CONFIGURED'})
        elif path == '/api/deployment':
            self._json(200, getattr(self.server, 'deployment', {}))
        elif path == "/api/roles":
            task_id = query.get('task_id', [None])[0]
            if task_id:
                self._task(task_id)
            self._json(200, runtime.role_specs(task_id))
        elif path == "/api/tasks":
            selection = query.get("archived", ["false"])[0]
            if selection not in {"false", "true", "all"}:
                raise RequestError(400, "invalid_archive_filter")
            self._json(200, store.list_tasks(archived=None if selection == "all" else selection == "true"))
        elif path == "/api/events":
            after, task_id = self._event_query(query)
            self._json(200, store.events(task_id, after))
        elif path == "/api/stream":
            self._stream(*self._event_query(query))
        elif path == "/api/device":
            self._json(200, runtime.status().get("device"))
        elif len(segments) in {3, 4} and segments[:2] == ["api", "tasks"]:
            self._get_task_resource(segments, query)
        elif path == "/api/experiences":
            self._json(200, store.list_experiences())
        elif len(segments) in {3, 4} and segments[:2] == ["api", "experiences"]:
            entry = self._experience(segments[2])
            if len(segments) == 3:
                self._json(200, entry)
            elif segments[3] == "versions":
                self._json(200, store.experience_versions(entry["id"]))
            else:
                raise RequestError(404, "not_found")
        elif path == "/api/exports/experiences":
            self._send(200, store.experience_export(), "application/zip",
                       {"Content-Disposition": 'attachment; filename="dealpilot-experiences-%s.zip"' % datetime.now().strftime("%Y%m%d")})
        elif len(segments) >= 3 and segments[0] == "artifacts":
            task_id = self._id(segments[1])
            self._task(task_id)
            task_root = store.data_dir / "tasks" / task_id
            if task_root.is_symlink():
                raise RequestError(403, "unsafe_path", "Symbolic links are not served")
            self._serve_file(task_root, "/".join(segments[2:]), artifact=True)
        elif path == "/api" or path.startswith("/api/"):
            raise RequestError(404, "not_found")
        else:
            self._serve_file(self.server.frontend_dir, "index.html" if path == "/" else path[1:])

    def _get_task_resource(self, segments, query):
        store, runtime = self.server.store, self.server.runtime
        task = self._task(segments[2])
        if len(segments) == 3:
            self._json(200, task)
        elif segments[3] == "events":
            after, _ = self._event_query(query)
            self._json(200, store.events(task["id"], after))
        elif segments[3] == "screenshots":
            self._json(200, store.screenshots(task['id']))
        elif segments[3] == "report":
            from experiments import report
            self._json(200, report(task, self._all_task_events(task["id"])))
        elif segments[3] == "role-metrics":
            from role_metrics import summarize
            specs = runtime.role_specs(task['id'])
            self._json(200, summarize(self._all_task_events(task['id']), specs))
        elif len(segments) == 4 and segments[3] == "trace":
            from trace_bundle import export_trace
            try:
                body = export_trace(store, task['id'], runtime, getattr(self.server, 'deployment', None))
            except (ValueError, OSError) as error:
                raise RequestError(409, 'trace_unavailable', str(error))
            self._send(200, body, "application/zip", {
                "Content-Disposition": 'attachment; filename="trace-%s.zip"' % task['id'],
                "Cache-Control": "no-store"})
        elif segments[3] == "export":
            body = json.dumps({"task": task, "events": self._all_task_events(task["id"])},
                              ensure_ascii=False, allow_nan=False, indent=2).encode("utf-8")
            self._send(200, body, headers={"Content-Disposition": 'attachment; filename="task-%s.json"' % task["id"]})
        else:
            raise RequestError(404, "not_found")

    def _delete(self, path, segments):
        if len(segments) not in {3, 4} or segments[:2] != ['api', 'tasks']:
            raise RequestError(404, 'not_found')
        screenshots = len(segments) == 4 and segments[3] == 'screenshots'
        if len(segments) == 4 and not screenshots:
            raise RequestError(404, 'not_found')
        task = self._task(segments[2])
        body = self._body(optional=True)
        names, all_images = body.get('names'), body.get('all', False)
        if screenshots and (not isinstance(all_images, bool) or all_images and names is not None
                            or not all_images and not names or set(body) - {'all', 'names'}):
            raise RequestError(400, 'invalid_screenshot_selection', '请选择截图，或明确删除全部截图')
        if not screenshots and body:
            raise RequestError(400, 'invalid_delete_request')
        try:
            result = self.server.runtime.delete_task_data(task['id'], screenshots=screenshots,
                                                         names=names, all_images=all_images)
        except RuntimeError as error:
            raise RequestError(409, 'deletion_conflict', str(error))
        except OSError:
            raise RequestError(409, 'deletion_incomplete', '部分文件未能删除，记录仍保留，请重试')
        self._json(200, result)

    def _post(self, path, segments):
        store, runtime = self.server.store, self.server.runtime
        if path == "/api/tasks":
            self._create_task()
        elif path == '/api/replays':
            body = self._body()
            task_id, request_id = body.get('task_id'), body.get('request_id')
            self._task(self._id(task_id))
            if not isinstance(request_id, str) or not re.fullmatch(r'[a-f0-9]{32}', request_id):
                raise RequestError(400, 'invalid_request_id')
            self._json(202, runtime.replay(task_id, request_id))
        elif len(segments) == 4 and segments[:2] == ["api", "tasks"] and segments[3] == "evidence-retention":
            from trace_bundle import set_retained
            task = self._task(segments[2])
            body = self._body()
            if set(body) != {'retained'} or type(body['retained']) is not bool:
                raise RequestError(400, 'invalid_evidence_retention')
            self._json(200, set_retained(store, task['id'], body['retained']))
        elif path == "/api/tasks/archive-ended":
            self._body(optional=True)
            self._json(200, runtime.archive_ended())
        elif len(segments) == 4 and segments[:2] == ["api", "tasks"] and segments[3] in {"archive", "restore"}:
            task = self._task(segments[2])
            self._body(optional=True)
            try:
                result = runtime.archive(task["id"]) if segments[3] == "archive" else runtime.restore(task["id"])
            except RuntimeError as error:
                raise RequestError(409, "archive_conflict", str(error))
            self._json(200, result)
        elif len(segments) == 4 and segments[:2] == ["api", "tasks"] and segments[3] == "control":
            self._post_control(segments[2])
        elif len(segments) == 4 and segments[:2] == ["api", "tasks"] and segments[3] == "messages":
            self._post_message(segments[2])
        elif path == "/api/device/observe":
            body = self._body(optional=True)
            task_id = body.get("task_id")
            if task_id is not None:
                if not isinstance(task_id, str):
                    raise RequestError(400, "invalid_identifier", "task_id must be a string")
                self._task(task_id)
            try:
                observation = runtime.observe(task_id)
            except RuntimeError as error:
                raise RequestError(503, "observation_unavailable", str(error))
            self._json(200, observation)
        elif path == "/api/experiences":
            self._json(201, store.save_experience(self._body()))
        elif len(segments) == 4 and segments[:2] == ["api", "experiences"] and segments[3] == "restore":
            entry = self._experience(segments[2])
            version_id = self._body().get("version_id")
            if not isinstance(version_id, str):
                raise RequestError(400, "version_required", "version_id is required")
            self._json(200, store.restore_experience(entry["id"], self._id(version_id)))
        else:
            raise RequestError(404, "not_found")

    def _post_message(self, task_id):
        task = self._task(task_id)
        body = self._body()
        if not hasattr(self.server.runtime, 'conversation_message'):
            raise RequestError(409,'conversation_unavailable','当前运行环境不支持对话续接')
        request_id = body.get('request_id')
        if not isinstance(request_id,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',request_id):
            raise RequestError(400,'invalid_request_id','请为消息提供唯一 request_id')
        data, uploads = _task_input({'text':body.get('text',''),'images':body.get('images',[])})
        saved=[]
        try:
            with self.server.runtime._condition:
                # Idempotency is checked before persisting another copy of an upload.
                current=self._task(task_id)
                duplicate=next((t for t in (current.get('conversation') or {}).get('turns',[])
                                if t.get('request_id')==request_id),None)
                if duplicate:
                    data['images']=[{k:v for k,v in image.items() if k!='data'} for image in uploads]
                else:
                    directory=self.server.store.data_dir/'tasks'/task_id
                    directory.mkdir(parents=True,exist_ok=True)
                    for image in uploads:
                        name='message-'+uuid.uuid4().hex+_IMAGE_TYPES[image['type']]
                        path=directory/name
                        path.write_bytes(image['data'])
                        saved.append(path)
                        data['images'].append({**{k:v for k,v in image.items() if k!='data'},
                            'sha256':hashlib.sha256(image['data']).hexdigest(),
                            'path':str(path),'url':'/artifacts/%s/%s'%(task_id,name)})
                if duplicate:
                    for metadata,image in zip(data['images'],uploads):
                        metadata['sha256']=hashlib.sha256(image['data']).hexdigest()
                try:
                    response=self.server.runtime.conversation_message(task_id,{**data,'request_id':request_id})
                except RuntimeError as error:
                    raise RequestError(409,'conversation_conflict',str(error)) from error
            self._json(202,response)
        except Exception:
            accepted=self.server.store.get_task(task_id) or {}
            if not any(t.get('request_id')==request_id for t in (accepted.get('conversation') or {}).get('turns',[])):
                for path in saved: path.unlink(missing_ok=True)
            raise

    def _post_control(self, task_id):
        store, runtime = self.server.store, self.server.runtime
        task = self._task(task_id)
        evidence_deletion = task.get('evidence_deleted')
        body = self._body()
        if not isinstance(body.get("action"), str) or body["action"] not in {"pause", "resume", "cancel", "choose", "continue", "reselect", "direct_search", 'finish_platform', 'compare_next', 'guided_step'}:
            raise RequestError(400, "invalid_action", "Unknown task action")
        if body["action"] == "guided_step":
            allowed = ("finish", "compare")
            if (task.get("manual_request") or {}).get("type") == "guided_demand":
                allowed += ("confirm_search", "confirm_link", "revise_demand")
            if body.get("choice") not in allowed:
                raise RequestError(409, "on_device_handoff", "请使用本次交接对应的按钮")
        for field, limit in (("candidate_id", 256), ("product_option_id", 256), ("research_id", 256), ('quote_id', 256), ('handoff_id',64), ('choice',32), ("search_query", 512), ("note", 10000)):
            if field in body and (not isinstance(body[field], str) or len(body[field]) > limit):
                raise RequestError(400, "invalid_control", "%s must be a string of at most %d characters" % (field, limit))
        if body['action'] == 'choose':
            if (task.get('manual_request') or {}).get('type') == 'choose_product_goal':
                if not body.get('product_option_id') or not body.get('research_id'):
                    raise RequestError(400, 'goal_required', '请选择当前显示的购买目标')
            elif not body.get('candidate_id'):
                raise RequestError(400, 'candidate_required', '请选择站内候选商品')
        uploads = []
        if body.get('images'):
            if body['action'] != 'continue' or task.get('status') != 'HUMAN_WAIT' or not task.get('manual_request'):
                raise RequestError(409, 'supplement_not_waiting', '请在任务等待你处理时提交补充图片')
            _, uploads = _task_input({'text': body.get('note') or '补充图片', 'images': body['images']})
            if len(uploads) > 7:
                raise RequestError(400, 'too_many_supplement_images', '最多补充 7 张图片，另保留 1 张当前手机截图')
        # Match Runtime's condition -> store lock order. A delayed supplement
        # must recheck the task before creating files after cancellation/deletion.
        runtime_lock = getattr(runtime, '_condition', None)
        write_lock = runtime_lock if hasattr(runtime_lock, '__enter__') else store._lock
        with (write_lock if uploads else nullcontext()):
            task = self._task(task_id)
            created = []
            try:
                if uploads:
                    if task.get('evidence_deleted') != evidence_deletion:
                        raise RequestError(409, 'supplement_expired', '截图已清理，请重新提交补充图片')
                    if task.get('status') != 'HUMAN_WAIT' or not task.get('manual_request') or task.get('archived_at'):
                        raise RequestError(409, 'supplement_not_waiting', '任务状态已变化，未保存补充图片')
                    from task_cleanup import task_directory
                    directory = task_directory(store, task['id'])
                    directory.mkdir(parents=True, exist_ok=True)
                    body['images'] = []
                    for upload in uploads:
                        name = 'supplement-' + uuid.uuid4().hex + _IMAGE_TYPES[upload['type']]
                        path = directory / name
                        with path.open('xb') as output:
                            created.append(path)
                            output.write(upload['data'])
                        body['images'].append({**{k: v for k, v in upload.items() if k != 'data'},
                                               'path': str(path), 'url': '/artifacts/%s/%s' % (task['id'], name)})
                runtime.control(task["id"], {key: body[key] for key in ("action", "candidate_id", "product_option_id", "research_id", "search_query", "note", 'quote_id', 'images','handoff_id','choice') if key in body})
            except Exception as error:
                persisted = json.dumps(store.get_task(task_id) or {}, ensure_ascii=False)
                for path in created:
                    # Control can save the supplement and then fail restoring
                    # the shopping app. Keep images already accepted by the task.
                    if str(path) not in persisted:
                        path.unlink(missing_ok=True)
                if isinstance(error, (RuntimeError, ValueError)):
                    raise RequestError(409, "control_conflict", str(error))
                raise
        self._json(200, store.get_task(task["id"]))

    def _patch(self, path, segments):
        store = self.server.store
        if len(segments) == 3 and segments[:2] == ["api", "experiences"]:
            entry = self._experience(segments[2])
            self._json(200, store.save_experience(self._body(), entry["id"]))
        else:
            raise RequestError(404, "not_found")

    def _all_task_events(self, task_id):
        events, after = [], 0
        while True:
            batch = self.server.store.events(task_id, after)
            events.extend(batch)
            if len(batch) < 1000:
                return events
            after = batch[-1]["id"]

    def _handle(self):
        self._http_status = 200
        path = urlsplit(self.path).path
        segments = path.strip('/').split('/')
        task_id = segments[2] if len(segments) >= 3 and segments[:2] == ['api', 'tasks'] and re.fullmatch(r'[A-Za-z0-9_-]{1,128}', segments[2]) else None
        if len(segments) >= 3 and segments[:2] in (['api', 'tasks'], ['api', 'experiences']):
            segments[2] = ':id'
        route = '/'.join(segments[:4]) if path.startswith('/api/') else 'static'
        stage = 'sse_connection' if path == '/api/stream' else self.command + ' ' + route
        with span(self.server.store, task_id, 'http', stage,
                  status_getter=lambda: 'FAILED' if self._http_status >= 500 else 'REJECTED' if self._http_status >= 400 else 'OK'):
            return self._handle_request()

    def _handle_request(self):
        try:
            self._dispatch()
        except RequestError as error:
            self.close_connection = True
            body = {"error": error.error}
            if error.detail:
                body["detail"] = error.detail
            self._json(error.status, body)
        except KeyError:
            self.close_connection = True
            self._json(404, {"error": "not_found", "detail": "The requested record or version does not exist"})
        except ValueError as error:
            self.close_connection = True
            self._json(400, {"error": "invalid_request", "detail": str(error)})
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except Exception as error:
            self.close_connection = True
            self._json(500, {"error": "internal_error", "detail": str(error)})

    do_GET = _handle
    do_HEAD = _handle
    do_POST = _handle
    do_PATCH = _handle
    do_PUT = _handle
    do_DELETE = _handle
    do_OPTIONS = _handle


def make_server(store, runtime, host="127.0.0.1", port=8765, frontend_dir=None):
    """Construct, but do not start, a loopback-only HTTP server."""
    if not isinstance(host, str) or not _loopback(host):
        raise ValueError("DealPilot Lab must bind a loopback address (127.0.0.1, localhost, or ::1)")
    server_class = _LocalHTTPServer
    if ":" in host:
        class IPv6LocalServer(_LocalHTTPServer):
            address_family = socket.AF_INET6
        server_class = IPv6LocalServer
    server = server_class((host, port), _Handler)
    server.store, server.runtime = store, runtime
    server.data_dir = store.data_dir
    server.frontend_dir = Path(frontend_dir or Path(__file__).resolve().parent.parent / 'DealPilot-Frontend').resolve()
    server.allowed_origins = {"http://127.0.0.1:%d" % server.server_port,
                              "http://localhost:%d" % server.server_port,
                              "http://[::1]:%d" % server.server_port}
    display_host = "[%s]" % host if ":" in host else host
    server.allowed_origins.add("http://%s:%d" % (display_host, server.server_port))
    if server.server_port == 80:
        server.allowed_origins.update(origin[:-3] for origin in tuple(server.allowed_origins))
    return server


def main(argv=None):
    parser = argparse.ArgumentParser(description="Local USB ADB comparison workbench")
    project_dir = Path(__file__).resolve().parent
    parser.add_argument("--algorithm-dir", default=None, help="Independent algorithm checkout; restart to switch")
    parser.add_argument('--frontend-dir', type=Path, default=project_dir.parent / 'DealPilot-Frontend')
    parser.add_argument('--telemetry-config', type=Path, default=project_dir / '.secrets' / 'telemetry.json')
    parser.add_argument("--model", required=True, help="Fixed Codex model for all runs in this deployment")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", default=8765, type=int)
    parser.add_argument("--data-dir", default=str(project_dir.parent / 'DealPilot-Data'))
    parser.add_argument("--library-dir", default=str(project_dir.parent / "DealPilot-Experience-Library"))
    args = parser.parse_args(argv)
    if not _loopback(args.host):
        parser.error("--host must be a loopback address")
    if not (args.frontend_dir / 'index.html').is_file():
        parser.error('Frontend checkout missing: use --frontend-dir')
    if args.algorithm_dir:
        os.environ["DEALPILOT_ALGORITHM_DIR"] = str(Path(args.algorithm_dir).expanduser().resolve())
    os.environ["DEALPILOT_MODEL"] = args.model
    from store import Store
    from runtime import Runtime
    from dealpilot_algorithm.contracts import validate_host
    validate_host(Runtime)
    from telemetry import CloudExporter
    import fcntl
    import signal
    data_path = Path(args.data_dir).expanduser().resolve()
    data_path.mkdir(parents=True, exist_ok=True)
    host_lock = (data_path / '.host.lock').open('a')
    try:
        fcntl.flock(host_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        parser.error('Another backend owns this data directory; stop it before deploying')
    store = Store(args.data_dir, args.library_dir)
    exporter = CloudExporter.from_file(store, args.telemetry_config)
    runtime = None
    server = None
    try:
        runtime = Runtime(store, store.data_dir, store.library_dir)
        server = make_server(store, runtime, args.host, args.port, args.frontend_dir)
        server.telemetry = exporter
        from experiments import git_revision
        from algorithm_loader import ALGORITHM_ROOT
        server.deployment = {'backend_commit': git_revision(project_dir),
                             'frontend_commit': git_revision(args.frontend_dir),
                             'algorithm_commit': git_revision(ALGORITHM_ROOT),
                             'algorithm_dir': str(ALGORITHM_ROOT), 'frontend_dir': str(args.frontend_dir.resolve()),
                             'model': args.model, 'api_version': 1}
        exporter.start()
        def stop_service(signum, frame):
            threading.Thread(target=server.shutdown, daemon=True).start()
        signal.signal(signal.SIGTERM, stop_service)
        display_host = "[%s]" % args.host if ":" in args.host else args.host
        print("DealPilot Lab: http://%s:%d" % (display_host, server.server_port), flush=True)
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        if server is not None:
            server.server_close()
        if runtime is not None:
            runtime.close()
        exporter.close()
        store.close()
        host_lock.close()


if __name__ == "__main__":
    main()
