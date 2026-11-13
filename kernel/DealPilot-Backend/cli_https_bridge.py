"""Per-role, loopback-only HTTP transport to the fixed official Codex HTTPS API.

The native CLI supplies its existing authentication headers. This module never
loads credentials, parses model content, stores payloads, or retries requests.
"""

import copy
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import secrets
import socket
import threading
import time
from urllib.error import HTTPError
from urllib.parse import parse_qsl, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener


_UPSTREAM = "https://chatgpt.com/backend-api/"
_MAX_BODY = 64 * 1024 * 1024
_CHUNK = 65536
_VERSION = re.compile(r"[A-Za-z0-9._+-]{1,100}\Z")
_HOP_HEADERS = {"host", "connection", "content-length", "keep-alive", "proxy-authenticate",
                "proxy-authorization", "te", "trailer", "transfer-encoding", "upgrade", "expect",
                "accept-encoding", "origin", "forwarded"}
_RESPONSE_HEADERS = ("Content-Type", "Content-Encoding", "x-request-id", "Retry-After")


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, newurl):
        return None


def _exception_fields(error):
    cause = getattr(error, "reason", None)
    return {"error_type": type(error).__name__,
            "cause_type": type(cause).__name__ if isinstance(cause, BaseException) else None,
            "error_errno": getattr(cause, "errno", None) if isinstance(cause, BaseException) else getattr(error, "errno", None)}


class _MeasuredHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, *args, record, **kwargs):
        self._record = record
        super().__init__(*args, **kwargs)

    def connect(self):
        started = time.monotonic()
        self._record(phase="connect")
        try:
            return super().connect()
        except Exception as error:
            self._record(error_phase="connect", **_exception_fields(error))
            raise
        finally:
            self._record(connect_ms=round((time.monotonic() - started) * 1000, 3))

    def endheaders(self, message_body=None, *, encode_chunked=False):
        if self.sock is None:
            self.connect()
        started = time.monotonic()
        self._record(phase="upload")
        try:
            return super().endheaders(message_body, encode_chunked=encode_chunked)
        except Exception as error:
            self._record(error_phase="upload", **_exception_fields(error))
            raise
        finally:
            # Socket send time includes request headers/body, not server acknowledgement.
            self._record(upload_ms=round((time.monotonic() - started) * 1000, 3))

    def getresponse(self):
        started = time.monotonic()
        self._record(phase="headers")
        try:
            return super().getresponse()
        except Exception as error:
            self._record(error_phase="headers", **_exception_fields(error))
            raise
        finally:
            self._record(response_headers_ms=round((time.monotonic() - started) * 1000, 3))


class _MeasuredHTTPSHandler(HTTPSHandler):
    def https_open(self, request):
        record = getattr(request, "_bridge_record", lambda **values: None)

        def connection(host, **kwargs):
            return _MeasuredHTTPSConnection(host, record=record, **kwargs)
        return self.do_open(connection, request, context=self._context, check_hostname=self._check_hostname)


class _BridgeServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def handle_error(self, request, client_address):
        # Never send request targets, headers, or model content to stderr.
        pass


def _close_upstream(response):
    if response is None:
        return
    # Interrupt a pending HTTPS read before closing its buffered file. The
    # stdlib response may wrap HTTPResponse once, so follow only known wrappers.
    value = response
    for _ in range(4):
        raw = getattr(value, "raw", None)
        network_socket = getattr(raw, "_sock", None) if raw is not None else None
        if network_socket is not None:
            try:
                network_socket.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            break
        value = getattr(value, "fp", None)
        if value is None:
            break
    try:
        response.close()
    except (OSError, ValueError):
        pass


class CodexHTTPSBridge:
    """One ephemeral transport per native CLI role call.

    opener is an injectable callable (or OpenerDirector) for local tests. The
    production opener uses the normal verified HTTPS handler and rejects all
    redirects. Upstream and bind address are deliberately not configurable.
    """

    def __init__(self, opener=None, timeout=30):
        self._opener = opener if opener is not None else build_opener(_NoRedirect(), _MeasuredHTTPSHandler())
        self._timeout = float(timeout)
        if not 0 < self._timeout <= 120:
            raise ValueError("Bridge timeout must be between 0 and 120 seconds")
        self._capability = secrets.token_urlsafe(32)
        self._lock = threading.RLock()
        self._stopping = threading.Event()
        self._server = None
        self._thread = None
        self._closed = False
        self._active = {}
        self._metrics = []

    def start(self):
        with self._lock:
            if self._closed:
                raise RuntimeError("A closed bridge cannot be restarted")
            if self._server is not None:
                return self
            server = _BridgeServer(("127.0.0.1", 0), _Handler)
            server.bridge = self
            self._server = server
            self._thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05},
                                            name="codex-https-bridge", daemon=True)
            self._thread.start()
        return self

    @property
    def base_url(self):
        with self._lock:
            if self._server is None or self._closed:
                raise RuntimeError("Start the bridge before requesting its provider URL")
            return "http://127.0.0.1:%d/%s/codex" % (self._server.server_port, self._capability)

    def provider_args(self):
        settings = [
            'model_provider="dealpilot_bridge"',
            'model_providers.dealpilot_bridge.name="OpenAI HTTPS bridge"',
            'model_providers.dealpilot_bridge.wire_api="responses"',
            'model_providers.dealpilot_bridge.requires_openai_auth=true',
            'model_providers.dealpilot_bridge.supports_websockets=false',
            'model_providers.dealpilot_bridge.request_max_retries=0',
            'model_providers.dealpilot_bridge.stream_max_retries=0',
            "model_providers.dealpilot_bridge.base_url=" + json.dumps(self.base_url),
        ]
        return [argument for setting in settings for argument in ("-c", setting)]

    def metrics(self):
        with self._lock:
            return copy.deepcopy(self._metrics)

    def _metric(self, method, route):
        metric = {"method": method, "path": route, "status": None, "upstream_status": None,
                  "request_bytes": None, "request_read_ms": None, "connect_ms": None, "upload_ms": None,
                  "response_headers_ms": None, "header_ms": None, "stream_ms": None, "response_bytes": 0,
                  "phase": "request", "error_phase": None, "error_type": None, "error_code": None, "cause_type": None,
                  "error_errno": None, "elapsed_ms": None}
        with self._lock:
            self._metrics.append(metric)
            del self._metrics[:-128]
        return metric

    def _record(self, metric, **values):
        with self._lock:
            metric.update(values)

    def _register(self, handler):
        with self._lock:
            if self._closed:
                return False
            self._active[handler] = None
            return True

    def _response(self, handler, response):
        with self._lock:
            if self._closed:
                _close_upstream(response)
                return False
            self._active[handler] = response
            return True

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._stopping.set()
            server, thread = self._server, self._thread
            active = list(self._active.items())
        for handler, response in active:
            try:
                handler.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            _close_upstream(response)
        if server is not None:
            server.shutdown()
            server.server_close()
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2)

    def __enter__(self):
        return self.start()

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()


class _Rejected(Exception):
    def __init__(self, status, code):
        self.status, self.code = status, code


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "CodexHTTPSBridge"
    sys_version = ""

    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def log_message(self, *args):
        pass

    def _error(self, status, code):
        body = json.dumps({"error": code}, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.close_connection = True
        if self.command != "HEAD":
            self.wfile.write(body)

    def _route(self):
        bridge = self.server.bridge
        expected_host = "127.0.0.1:%d" % self.server.server_port
        if self.client_address[0] != "127.0.0.1" or self.headers.get_all("Host", []) != [expected_host]:
            raise _Rejected(403, "untrusted_host")
        origins = self.headers.get_all("Origin", [])
        if len(origins) > 1 or (origins and origins != ["http://" + expected_host]):
            raise _Rejected(403, "untrusted_origin")
        if self.headers.get("Sec-Fetch-Site") == "cross-site":
            raise _Rejected(403, "untrusted_origin")
        parsed = urlsplit(self.path)
        if parsed.scheme or parsed.netloc or parsed.fragment:
            raise _Rejected(400, "invalid_request_target")
        prefix = "/" + bridge._capability
        if parsed.path not in {prefix + "/codex/models", prefix + "/codex/responses"}:
            raise _Rejected(404, "route_not_allowed")
        route = parsed.path[len(prefix):]
        if route == "/codex/models":
            if self.command != "GET":
                raise _Rejected(405, "method_not_allowed")
            try:
                query = parse_qsl(parsed.query, keep_blank_values=True, strict_parsing=True, max_num_fields=2)
            except ValueError:
                raise _Rejected(400, "invalid_model_query")
            if len(query) != 1 or query[0][0] != "client_version" or not _VERSION.fullmatch(query[0][1]):
                raise _Rejected(400, "client_version_required")
            target = _UPSTREAM + "codex/models?" + urlencode(query)
        else:
            if self.command != "POST":
                raise _Rejected(405, "method_not_allowed")
            if parsed.query:
                raise _Rejected(400, "response_query_not_allowed")
            target = _UPSTREAM + "codex/responses"
        return route, target

    def _body(self, metric=None):
        if self.headers.get("Transfer-Encoding"):
            raise _Rejected(400, "chunked_request_not_supported")
        lengths = self.headers.get_all("Content-Length", [])
        if not lengths and self.command == "GET":
            return None
        if len(lengths) != 1 or not re.fullmatch(r"[0-9]+", lengths[0]):
            raise _Rejected(411, "content_length_required")
        length = int(lengths[0])
        if length > _MAX_BODY:
            raise _Rejected(413, "request_too_large")
        if self.command == "GET" and length:
            raise _Rejected(400, "get_body_not_allowed")
        chunks = []
        remaining = length
        if metric is not None:
            self.server.bridge._record(metric, request_bytes=0)
        while remaining:
            chunk = self.rfile.read(min(_CHUNK, remaining))
            if not chunk:
                raise _Rejected(400, "truncated_request_body")
            chunks.append(chunk)
            remaining -= len(chunk)
            if metric is not None:
                self.server.bridge._record(metric, request_bytes=length - remaining)
        return b"".join(chunks) if self.command == "POST" else None

    def _headers(self):
        blocked = set(_HOP_HEADERS)
        for connection_value in self.headers.get_all("Connection", []):
            blocked.update(part.strip().lower() for part in connection_value.split(","))
        headers = {key: value for key, value in self.headers.items()
                   if key.lower() not in blocked and not key.lower().startswith(("x-forwarded-", "proxy-", "sec-fetch-"))}
        headers["Accept-Encoding"] = "identity"
        headers["Connection"] = "close"
        return headers

    def _handle(self):
        bridge = self.server.bridge
        started = time.monotonic()
        metric = None
        response = None
        headers_sent = False
        stream_started = None
        if not bridge._register(self):
            self.close_connection = True
            return
        try:
            route, target = self._route()
            metric = bridge._metric(self.command, route)
            request_started = time.monotonic()
            try:
                body = self._body(metric)
            finally:
                bridge._record(metric, request_read_ms=round((time.monotonic() - request_started) * 1000, 3))
            bridge._record(metric, request_bytes=len(body or b""))
            request = Request(target, data=body, headers=self._headers(), method=self.command)
            request._bridge_record = lambda **values: bridge._record(metric, **values)
            bridge._record(metric, phase="upstream_request")
            upstream_started = time.monotonic()
            opener = bridge._opener.open if hasattr(bridge._opener, "open") else bridge._opener
            for attempt in range(2):
                try:
                    response = opener(request, timeout=bridge._timeout)
                    break
                except HTTPError as error:
                    response = error
                    break
                except Exception as error:
                    # The measured HTTPS handler marks connect before TLS and
                    # upload before sending HTTP bytes. Only the former can be
                    # retried here without replaying a submitted model request.
                    facts = _exception_fields(error)
                    transient_type = facts.get('cause_type') or facts.get('error_type')
                    safe_connect_failure = (transient_type in {'SSLEOFError', 'ConnectionResetError',
                                            'ConnectionAbortedError', 'TimeoutError', 'timeout', 'RemoteDisconnected'}
                                            and metric.get('phase') == 'connect'
                                            and metric.get('upload_ms') is None
                                            and metric.get('upstream_status') is None)
                    if attempt or not safe_connect_failure or bridge._stopping.is_set():
                        raise
                    bridge._record(metric, connect_retries=1,
                                   connect_retry_error=facts)
                    if bridge._stopping.wait(0.2):
                        raise
            if not bridge._response(self, response):
                return
            status = getattr(response, "status", None) or response.getcode()
            bridge._record(metric, upstream_status=status, header_ms=round((time.monotonic() - upstream_started) * 1000, 3))
            if 300 <= status <= 399:
                # Close rejected upstream responses before acknowledging failure
                # to the local client; cleanup must not race the next request.
                response.close()
                raise _Rejected(502, "upstream_redirect_rejected")
            bridge._record(metric, status=status, phase="stream")
            self.send_response(status)
            for key in _RESPONSE_HEADERS:
                value = response.headers.get(key)
                if value is not None:
                    self.send_header(key, value)
            self.send_header("Connection", "close")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            headers_sent = True
            self.close_connection = True
            reader = getattr(response, "read1", None) or response.read
            stream_started = time.monotonic()
            response_bytes = 0
            while not bridge._stopping.is_set():
                chunk = reader(_CHUNK)
                if not chunk:
                    break
                self.wfile.write(chunk)
                self.wfile.flush()
                response_bytes += len(chunk)
                bridge._record(metric, response_bytes=response_bytes)
            bridge._record(metric, phase="closed" if bridge._stopping.is_set() else "done")
        except _Rejected as error:
            if metric is None:
                metric = bridge._metric(self.command, "[rejected]")
            bridge._record(metric, status=error.status, error_phase=metric.get("phase", "request"),
                           error_type="BridgeRejected", error_code=error.code)
            if not headers_sent and not bridge._stopping.is_set():
                self._error(error.status, error.code)
        except Exception as error:
            if metric is None:
                metric = bridge._metric(self.command, "[rejected]")
            with bridge._lock:
                error_phase = metric.get("error_phase") or ("stream" if headers_sent else metric.get("phase", "request"))
            bridge._record(metric, error_phase=error_phase, **_exception_fields(error))
            if not headers_sent:
                bridge._record(metric, status=502)
                if not bridge._stopping.is_set():
                    try:
                        self._error(502, "upstream_transport_error")
                    except (OSError, ValueError):
                        pass
            self.close_connection = True
        finally:
            _close_upstream(response)
            with bridge._lock:
                bridge._active.pop(self, None)
            if metric is not None:
                if stream_started is not None:
                    bridge._record(metric, stream_ms=round((time.monotonic() - stream_started) * 1000, 3))
                bridge._record(metric, elapsed_ms=round((time.monotonic() - started) * 1000, 3))

    do_GET = _handle
    do_POST = _handle
    do_HEAD = _handle
    do_OPTIONS = _handle
    do_PUT = _handle
    do_PATCH = _handle
    do_DELETE = _handle
