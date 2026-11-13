"""Local USB ADB transport. This module never retries a phone input command.

Only DeviceController executes inputs. Observations are native PNG evidence, and
optional UI trees belong to that observation alone. A consumed observation must
be replaced even when ADB times out, because the phone may have received input.
"""

import base64
import copy
import datetime
import hashlib
import os
from pathlib import Path
import re
import shlex
import shutil
import struct
import subprocess
import threading
import time
import urllib.parse
import uuid
import xml.etree.ElementTree as ET


DEFAULT_ADB = shutil.which('adb') or 'adb'
HELPER_IME = "com.dealpilot.lab.ime/.AdbInputMethod"
HELPER_PACKAGE = "com.dealpilot.lab.ime"
HELPER_COMMIT = HELPER_PACKAGE + ".COMMIT"
HELPER_PING = HELPER_PACKAGE + ".PING"
PLATFORM_PACKAGES = {
    "TAOBAO_FAMILY": ("com.taobao.taobao", "com.tmall.wireless"),
    "JD": ("com.jingdong.app.mall",),
}
URL_DOMAINS = {
    "TAOBAO_FAMILY": ("taobao.com", "tmall.com", "tb.cn"),
    "JD": ("jd.com", "3.cn"),
}
ALLOWED_ACTIONS = frozenset(("tap", "swipe", "type_text", "back", "open_app", "open_link", "wait"))
PROMOTION_CLAIM_LABELS = frozenset(('开心收下', '收下', '立即收下', '收下红包', '领取', '立即领取',
    '领取红包', '领红包', '领取优惠券', '领取数码券', '领券', '一键领取', '全部领取', '领取全部', '拆红包'))
_TASK_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
_SERIAL_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
_COMPONENT_RE = re.compile(r"^[A-Za-z0-9_.$]+/[A-Za-z0-9_.$]+$")
_BOUNDS_RE = re.compile(r"^\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]$")
_UNSAFE_LABEL = re.compile(
    r"结算|提交订单|确认订单|立即下单|去下单|立即购买|现在购买|去购买|收银|支付|付款|"
    r"加入购物车|添加到购物车|加购|以旧换新|开通.{0,8}会员|购买.{0,8}会员|"
    r"自动领券|领券|领取优惠券|搭配购|换购|"
    r"checkout|place\s*(?:an?\s*)?order|buy\s*now|pay\s*now|payment|add\s*to\s*cart|subscribe",
    re.IGNORECASE,
)
_PAYMENT_SALES_PROOF = re.compile(r'\d+(?:\.\d+)?\s*[万千亿]?\s*\+?\s*人\s*(?:已)?付款')
_UNSAFE_ROUTE = re.compile(
    r"(?:^|[/#?&=_.-])(?:checkout|check-out|order|orders|cashier|payment|pay|trade|"
    r"confirm|buy|purchase|submit|settlement|subscribe)(?:$|[/#?&=_.-])|"
    r"(?:create|submit|confirm|pay)(?:order|trade)|(?:order|trade)(?:create|confirm|submit|pay)|"
    r"结算|提交订单|确认支付|付款|以旧换新", re.IGNORECASE
)


class ADBError(RuntimeError):
    def __init__(self, code, detail="", uncertain=False, system_accepted=False):
        super().__init__(detail or code)
        self.code = code
        self.detail = detail or code
        self.uncertain = uncertain
        self.system_accepted = system_accepted


def _utc_now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds")


def _short_text(value, limit=300):
    return " ".join(str(value or "").split())[:limit]


def native_search_url(platform, query):
    """Return a verified native search URL, or None when unavailable.

    No route is enabled yet. On the inspected Taobao 10.43.31.801 install,
    s.taobao.com/search resolves to an unexported activity. On JD 15.6.0,
    the exported productList entry acknowledged the intent but did not show
    the query in the captured native UI. Resolution/acceptance alone is not
    evidence that a keyword search works. Do not invent a fallback URI.
    """
    return None


def parse_native_search_url(url):
    """Return {platform, query} only for an enabled, verified search route.

    Search capabilities are currently unavailable; arbitrary native schemes
    and unverified candidate payloads remain outside open_link's allowlist.
    """
    return None


def png_dimensions(data):
    """Validate the PNG envelope without decoding, resizing, or rewriting it."""
    if not isinstance(data, bytes) or len(data) < 57 or data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ADBError("invalid_screenshot", "ADB did not return a native PNG")
    if data[8:16] != b"\x00\x00\x00\rIHDR":
        raise ADBError("invalid_screenshot", "PNG is missing its IHDR header")
    width, height = struct.unpack(">II", data[16:24])
    if not (0 < width <= 20000 and 0 < height <= 20000):
        raise ADBError("invalid_screenshot", "PNG dimensions are outside supported bounds")
    offset, saw_idat, saw_end = 8, False, False
    while offset + 12 <= len(data):
        size = struct.unpack(">I", data[offset:offset + 4])[0]
        kind = data[offset + 4:offset + 8]
        end = offset + size + 12
        if end > len(data):
            raise ADBError("invalid_screenshot", "PNG was truncated")
        saw_idat = saw_idat or kind == b"IDAT"
        if kind == b"IEND":
            saw_end = size == 0 and end == len(data)
            break
        offset = end
    if not saw_idat or not saw_end:
        raise ADBError("invalid_screenshot", "PNG is missing image data or its complete ending")
    return width, height


class DeviceController:
    screenshot_timeout = 5.0
    foreground_timeout = 1.2
    tree_timeout = 1.8
    tree_cooldown = 30.0
    input_timeout = 4.0

    def __init__(self, data_dir, adb_path=None):
        self.data_dir = Path(data_dir).expanduser().resolve()
        self.adb_path = str(adb_path or os.environ.get("DEALPILOT_ADB") or os.environ.get("ADB_PATH") or DEFAULT_ADB)
        self.default_serial = os.environ.get("DEALPILOT_SERIAL") or os.environ.get("ANDROID_SERIAL")
        self.unicode_driver = os.environ.get('DEALPILOT_UNICODE_DRIVER')
        self.text_driver_path = Path(os.environ.get('DEALPILOT_TEXT_DRIVER',
                                     str(Path(__file__).resolve().parent / 'phone_helper/build/dealpilot-search-text.jar')))
        try:
            self.max_observation_age_ms = min(120000, max(1000, int(os.environ.get("DEALPILOT_OBSERVATION_MAX_AGE_MS", "60000"))))
        except ValueError:
            self.max_observation_age_ms = 60000
        self._guard = threading.RLock()
        self._locks = {}
        self._owners = {}
        self._latest = {}
        self._tree_circuits = {}
        self._sent_ids = {}
        self._execution = threading.local()

    def _lock(self, serial):
        with self._guard:
            return self._locks.setdefault(serial, threading.RLock())

    def set_owner(self, serial, owner, task_id=None):
        """An immediate manual guard; no ADB call and no wait for an input lock.

        The runtime sets HUMAN before exposing a handoff and AGENT only after
        explicit user continuation. An already sent command cannot be recalled.
        """
        serial = self._serial_value(serial)
        normalized = str(owner or "").upper()
        if normalized not in ("AGENT", "HUMAN", "MANUAL", "PAUSED", "NONE"):
            raise ValueError("owner must be AGENT, HUMAN, MANUAL, PAUSED, or NONE")
        with self._guard:
            self._owners[serial] = (normalized, str(task_id) if task_id else None)
            if normalized != "AGENT":
                self._latest.pop(serial, None)
        return {"serial": serial, "owner": normalized, "task_id": task_id}

    def _owner_check(self, serial, owner, task_id):
        with self._guard:
            actual, owner_task = self._owners.get(serial, ("AGENT", None))
        if str(owner).upper() != "AGENT" or actual != "AGENT":
            raise ADBError("manual_owner", "Phone control belongs to a human or is paused")
        if owner_task and owner_task != str(task_id):
            raise ADBError("owner_task_mismatch", "Phone control belongs to another task")

    def _serial_value(self, serial):
        selected = str(serial or self.default_serial or "")
        if not _SERIAL_RE.fullmatch(selected):
            raise ADBError("invalid_serial", "An explicit valid device serial is required")
        return selected

    def _select_serial(self, serial):
        if serial or self.default_serial:
            return self._serial_value(serial)
        online = [item["serial"] for item in self.devices() if item["state"] == "device"]
        if len(online) != 1:
            raise ADBError("serial_required", "Select exactly one authorized ADB device")
        return online[0]

    def _command(self, serial, args, operation, timings, timeout=4.0, mutating=False):
        command = [self.adb_path]
        if serial:
            command.extend(("-s", serial))
        command.extend(str(arg) for arg in args)
        started = time.monotonic()
        record = {"tool": "adb", "operation": operation, "process_id": None,
                  'started_at': _utc_now(),
                  "timeout_ms": round(timeout * 1000), "mutating": mutating,
                  "started": False, "returncode": None, "status": "error"}
        process = None
        try:
            # Atomically check ownership and start a mutation. set_owner can
            # return immediately after this short spawn section; communication
            # never holds the ownership lock. Cleanup must still restore an IME
            # if a human takes control while a commit is in flight.
            with self._guard:
                preflight = getattr(self._execution, "before_spawn", None)
                if mutating and preflight and operation not in ("restore_input_method", "disable_debug_ime"):
                    preflight()
                process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                           stderr=subprocess.PIPE)
            record.update(process_id=process.pid, started=True)
            try:
                stdout, stderr = process.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                try:
                    process.kill()
                except OSError:
                    pass
                try:
                    process.communicate(timeout=0.5)
                except subprocess.TimeoutExpired:
                    # A daemon child can retain a pipe after the local adb
                    # client dies. Do not turn a bounded tree probe into a hang.
                    if process.stdout:
                        process.stdout.close()
                    if process.stderr:
                        process.stderr.close()
                record["status"] = "timeout"
                raise ADBError("adb_timeout", "ADB %s exceeded its bounded timeout" % operation,
                               uncertain=mutating)
            record["returncode"] = process.returncode
            if process.returncode:
                detail = "ADB %s exited with status %s" % (operation, process.returncode)
                if not mutating and operation != "resolve_native_activity":
                    detail += ": " + (stderr or stdout).decode("utf-8", "replace")[:600]
                raise ADBError("adb_failed", detail, uncertain=mutating)
            record.update(status="ok", stdout_bytes=len(stdout), stderr_bytes=len(stderr))
            return stdout
        except OSError as exc:
            raise ADBError("adb_unavailable", "Configured ADB process failed: %s" % exc,
                           uncertain=mutating and record["started"])
        finally:
            record["adb_ms"] = round((time.monotonic() - started) * 1000, 3)
            record["duration_ms"] = record["adb_ms"]
            record['ended_at'] = _utc_now()
            timings.append(record)

    def _shell(self, serial, words, operation, timings, timeout=4.0, mutating=False):
        # adb shell joins its argv with spaces on the remote shell. Quote there,
        # not just in the local process argv, so text/URLs cannot become code.
        return self._command(serial, ["shell", shlex.join([str(word) for word in words])],
                             operation, timings, timeout, mutating)

    def devices(self):
        raw = self._command(None, ["devices", "-l"], "devices", [], timeout=3.0).decode("utf-8", "replace")
        result = []
        for line in raw.splitlines():
            parts = line.strip().split()
            if len(parts) < 2 or parts[0] == "List" or parts[0].startswith("*"):
                continue
            if not _SERIAL_RE.fullmatch(parts[0]):
                continue
            item = {"serial": parts[0], "state": parts[1], "authorized": parts[1] == "device"}
            for part in parts[2:]:
                if ":" in part:
                    key, value = part.split(":", 1)
                    if key in ("product", "model", "device", "transport_id", "usb"):
                        item[key] = value
            result.append(item)
        return result

    def _foreground(self, serial, timings):
        raw = self._shell(serial, ["dumpsys", "window", "displays"], "foreground", timings,
                          timeout=self.foreground_timeout).decode("utf-8", "replace")
        focus = re.search(r"\bmCurrentFocus\s*[=:]\s*([^\r\n]+)", raw)
        token = re.search(r"\bWindow\{([A-Za-z0-9]+)\b", focus.group(1)) if focus else None
        window_id = token.group(1) if token else None
        for name in ("mCurrentFocus", "mFocusedApp", "topResumedActivity"):
            match = re.search(r"\b" + name + r"\s*[=:]\s*([^\r\n]+)", raw)
            if match:
                component = re.search(r"([A-Za-z][A-Za-z0-9_.$]*/[A-Za-z0-9_.$]+)", match.group(1))
                if component:
                    package, activity = component.group(1).split("/", 1)
                    return {"package": package, "activity": activity, "window": component.group(1), "window_id": window_id}
        return {"package": None, "activity": None, "window": None, "window_id": window_id}

    @staticmethod
    def _unknown_foreground():
        return {"package": None, "activity": None, "window": None, "window_id": None}

    @staticmethod
    def _foreground_identity(foreground):
        identity = tuple(foreground.get(key) for key in ("package", "activity", "window", "window_id"))
        return identity if all(identity) else None

    def _capture_foreground(self, serial, timings, attempt, phase):
        first_timing = len(timings)
        try:
            foreground = self._foreground(serial, timings)
            error = None if self._foreground_identity(foreground) else "foreground_unavailable"
            return foreground, error
        except ADBError as exc:
            return self._unknown_foreground(), exc.code
        finally:
            for record in timings[first_timing:]:
                record.update(capture_attempt=attempt, capture_phase=phase)

    def _task_dir(self, task_id):
        task_id = str(task_id or "")
        if not _TASK_RE.fullmatch(task_id):
            raise ADBError("invalid_task_id", "Task ID is not a safe artifact directory name")
        root = self.data_dir / "tasks"
        target = root / task_id
        try:
            target.resolve().relative_to(self.data_dir)
        except ValueError:
            raise ADBError("unsafe_artifact_path", "Artifact directory escapes the data directory")
        target.mkdir(parents=True, exist_ok=True)
        return target

    def _write_artifact(self, directory, name, content):
        path = directory / name
        temporary = directory / ("." + name + ".part")
        try:
            with temporary.open("xb") as stream:
                stream.write(content)
            os.replace(str(temporary), str(path))
        finally:
            if temporary.exists():
                temporary.unlink()
        return str(path)

    def _parse_tree(self, raw, width, height):
        if len(raw) > 2 * 1024 * 1024:
            raise ADBError("invalid_tree", "UI tree exceeds the bounded size limit")
        start = raw.find(b"<?xml")
        if start < 0:
            start = raw.find(b"<hierarchy")
        end = raw.rfind(b"</hierarchy>")
        if start < 0 or end < start:
            raise ADBError("invalid_tree", "UIAutomator did not return a current hierarchy")
        xml = raw[start:end + len(b"</hierarchy>")]
        try:
            root = ET.fromstring(xml)
        except ET.ParseError as exc:
            raise ADBError("invalid_tree", "Could not parse current UI hierarchy: %s" % exc)
        targets, texts, seen = [], [], set()
        for index, node in enumerate(root.iter("node")):
            if index >= 2000:
                break
            attributes = node.attrib
            label = _short_text(attributes.get("text"))
            description = _short_text(attributes.get("content-desc"))
            for value in (label, description):
                if value and value not in seen and sum(len(t) for t in texts) < 16000:
                    seen.add(value)
                    texts.append(value)
            match = _BOUNDS_RE.fullmatch(attributes.get("bounds", ""))
            if not match or attributes.get("visible-to-user") == "false":
                continue
            left, top, right, bottom = map(int, match.groups())
            left, top = max(0, left), max(0, top)
            right, bottom = min(width, right), min(height, bottom)
            if right <= left or bottom <= top:
                continue
            clickable = attributes.get("clickable") == "true"
            editable = "EditText" in attributes.get("class", "")
            if not (label or description or clickable or editable or attributes.get("scrollable") == "true"):
                continue
            if len(targets) < 200:
                targets.append({"id": "n%d" % index, "text": label, "description": description,
                                "bounds": [left, top, right, bottom],
                                "center": [(left + right) // 2, (top + bottom) // 2],
                                "clickable": clickable, "enabled": attributes.get("enabled") != "false",
                                "editable": editable, "focused": attributes.get("focused") == "true",
                                "scrollable": attributes.get("scrollable") == "true",
                                "resource_id": _short_text(attributes.get("resource-id"), 220)})
        return xml, "\n".join(texts), targets

    def observe(self, task_id, serial, tree=False, surface="unknown"):
        timings, selected = [], None
        started = time.monotonic()
        try:
            selected = self._select_serial(serial)
            with self._lock(selected):
                # A failed fresh capture must never leave an older observation usable.
                with self._guard:
                    self._latest.pop(selected, None)
                directory = self._task_dir(task_id)
                attempts = []
                # A transition can occur while screencap runs. Only associate a
                # PNG with a window observed unchanged on both sides of it.
                # One bounded recapture is read-only; inputs are never retried.
                for attempt in (1, 2):
                    before, before_error = self._capture_foreground(selected, timings, attempt, "before_screenshot")
                    captured_at, captured_at_ms = _utc_now(), int(time.time() * 1000)
                    captured_monotonic = time.monotonic()
                    png = self._command(selected, ["exec-out", "screencap", "-p"], "screenshot", timings,
                                        timeout=self.screenshot_timeout)
                    timings[-1].update(capture_attempt=attempt, capture_phase="screenshot")
                    width, height = png_dimensions(png)
                    after, after_error = self._capture_foreground(selected, timings, attempt, "after_screenshot")
                    if before_error or after_error:
                        capture_status = "unknown"
                        foreground_error = before_error or after_error
                    elif self._foreground_identity(before) != self._foreground_identity(after):
                        capture_status = "unstable"
                        foreground_error = "foreground_changed_during_capture"
                    else:
                        capture_status, foreground_error = "stable", None
                    suffix = "%d-%s" % (captured_at_ms, uuid.uuid4().hex[:12])
                    filename = "screen-%s.png" % suffix
                    path = self._write_artifact(directory, filename, png)
                    screenshot_url = "/artifacts/%s/%s" % (task_id, filename)
                    attempts.append({"attempt": attempt, "status": capture_status,
                                     "captured_at": captured_at, "captured_at_ms": captured_at_ms,
                                     "screenshot_path": path, "screenshot_url": screenshot_url,
                                     "foreground_before": before, "foreground_after": after,
                                     "foreground_before_error": before_error, "foreground_after_error": after_error})
                    if capture_status != "unstable":
                        break
                input_allowed = capture_status == "stable"
                foreground = after if input_allowed else self._unknown_foreground()
                observation = {"ok": True, "task_id": str(task_id), "serial": selected,
                               "observation_id": uuid.uuid4().hex, "captured_at": captured_at,
                               "captured_at_ms": captured_at_ms, "screenshot_path": path,
                               "screenshot_url": screenshot_url,
                               "width": width, "height": height, "foreground": foreground,
                               "package": foreground["package"], "text": "", "targets": [],
                               "input_allowed": input_allowed,
                               "capture_consistency": {"status": capture_status, "attempt_count": len(attempts),
                                                       "recaptured": len(attempts) > 1, "attempts": attempts},
                               "surface": _short_text(surface, 120) or "unknown",
                               "tree": {"requested": bool(tree), "status": "not_requested"}}
                if foreground_error:
                    observation["foreground_error"] = foreground_error
                if tree and not input_allowed:
                    observation["tree"].update(status="skipped_unverified_capture", reason=foreground_error)
                if tree and input_allowed:
                    key = (selected, foreground["package"], observation["surface"])
                    circuit = self._tree_circuits.get(key)
                    if circuit and circuit["until"] > time.monotonic():
                        observation["tree"].update(status="circuit_open", reason=circuit["reason"],
                                                   retry_after_ms=round((circuit["until"] - time.monotonic()) * 1000))
                    else:
                        try:
                            raw = self._command(selected, ["exec-out", "uiautomator", "dump", "--compressed", "/dev/tty"],
                                                "ui_tree", timings, timeout=self.tree_timeout)
                            parse_started = time.monotonic()
                            xml, text, targets = self._parse_tree(raw, width, height)
                            timings.append({"tool": "python", "operation": "parse_tree", "duration_ms": round((time.monotonic() - parse_started) * 1000, 3)})
                            xml_name = "tree-%s.xml" % suffix
                            xml_path = self._write_artifact(directory, xml_name, xml)
                            observation.update(text=text, targets=targets)
                            observation["tree"].update(status="ok", path=xml_path, url="/artifacts/%s/%s" % (task_id, xml_name))
                            self._tree_circuits.pop(key, None)
                        except ADBError as exc:
                            self._tree_circuits[key] = {"until": time.monotonic() + self.tree_cooldown, "reason": exc.code}
                            observation["tree"].update(status="timeout" if exc.code == "adb_timeout" else "failed", reason=exc.code)
                observation.update(timings=timings, adb_ms=round(sum(r.get("adb_ms", 0) for r in timings), 3),
                                   observation_ms=round((time.monotonic() - started) * 1000, 3))
                with self._guard:
                    self._latest[selected] = {"payload": copy.deepcopy(observation), "monotonic": captured_monotonic, "consumed": False}
                return observation
        except (ADBError, OSError) as exc:
            return {"ok": False, "task_id": str(task_id), "serial": selected,
                    "error": getattr(exc, "code", "artifact_error"), "detail": str(exc), "timings": timings,
                    "adb_ms": round(sum(r.get("adb_ms", 0) for r in timings), 3)}

    def _observation_check(self, task_id, serial, observation):
        if not isinstance(observation, dict) or not observation.get("ok", True):
            raise ADBError("observation_required", "A successful fresh observation is required")
        with self._guard:
            record = self._latest.get(serial)
        if not record or observation.get("observation_id") != record["payload"]["observation_id"]:
            raise ADBError("observation_not_current", "Observe this device again before acting")
        if record["payload"]["task_id"] != str(task_id) or record["payload"]["serial"] != serial:
            raise ADBError("observation_mismatch", "Observation belongs to another task or device")
        if record["consumed"]:
            raise ADBError("observation_consumed", "Input may already have been delivered; reobserve without replay")
        self._age_check(record)
        return record

    def _age_check(self, record):
        age = (time.monotonic() - record["monotonic"]) * 1000
        if age > self.max_observation_age_ms:
            raise ADBError("stale_observation", "Observation is older than the configured action limit")
        return round(age, 3)

    def _foreground_check(self, serial, record, action, timings):
        expected = record["payload"]["foreground"]
        actual = self._foreground(serial, timings)
        if not expected.get("package") or not actual.get("package"):
            raise ADBError("foreground_unavailable", "Cannot validate the foreground application")
        if expected.get("window") != actual.get("window") or expected.get("window_id") != actual.get("window_id"):
            if timings:
                timings[-1].update(foreground_expected=copy.deepcopy(expected), foreground_actual=copy.deepcopy(actual))
            raise ADBError("foreground_changed", "The foreground application or activity changed; reobserve")
        return actual

    def _point(self, x, y, width, height):
        if isinstance(x, bool) or isinstance(y, bool) or not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
            raise ADBError("invalid_coordinates", "Coordinates must be finite pixel numbers")
        if not (0 <= x < width and 0 <= y < height):
            raise ADBError("out_of_bounds", "Coordinates are outside the native screenshot")
        return int(x), int(y)

    def _business_check(self, action, args, targets=None):
        if action not in ("tap", "swipe", "open_link", "open_app"):
            return
        # Descriptions can legitimately say "close the payment popup" or
        # "read totals without checkout". Gate the actual control labels, not
        # every occurrence of those words in the expected-effect explanation.
        labels = [args.get(key, "") for key in ("target_text", "target_label", "label")]
        intent = str(args.get("intent") or "").lower().replace("-", "_")
        if intent in ("checkout", "payment", "purchase", "place_order", "pay", "add_to_cart", "claim_coupon", "trade_in", "subscribe"):
            raise ADBError("prohibited_commerce_action", "This commerce intent requires human control")
        for target in targets or []:
            labels.extend((target.get("text", ""), target.get("description", "")))
        claim = (action == 'tap' and args.get('native_intent') == 'CLAIM_PROMOTION'
                 and args.get('verified_promotion_claim') is True
                 and args.get('target_text') in PROMOTION_CLAIM_LABELS)
        # Authorization covers the ordinary claim itself, not a payment or
        # membership control which happens to overlap its old coordinates.
        if claim:
            labels = [text for text in labels if str(text).strip() not in PROMOTION_CLAIM_LABELS]
        # Accessibility may expose the entire product card as one label.
        # "4000+人付款" is sales information, not a payment control. Remove
        # only that numeric phrase; any actual payment label still blocks.
        labels = [_PAYMENT_SALES_PROOF.sub('', str(label)) for label in labels]
        if any(_UNSAFE_LABEL.search(str(label)) for label in labels):
            raise ADBError("prohibited_commerce_action", "Checkout, purchase, payment, cart additions, coupons, memberships and trade-ins require human control")
        if not claim and (args.get('native_intent') == 'CLAIM_PROMOTION' or
                any(str(label).strip() in PROMOTION_CLAIM_LABELS for label in labels)):
            if args.get('verified_free_global_red_packet') is not True:
                raise ADBError('unverified_claim', 'A promotion claim requires current verified control evidence')
        if any(re.search(r"(?:领|领取|claim).*(?:红包|red\s*packet)", str(label), re.I) for label in labels):
            if args.get("verified_free_global_red_packet") is not True:
                raise ADBError("unverified_claim", "A red-packet claim requires explicit verified-free evidence")

    def _validate_action(self, proposal, observation):
        if not isinstance(proposal, dict):
            raise ADBError("invalid_proposal", "Action proposal must be an object")
        action = proposal.get("action", proposal.get("kind", proposal.get("type")))
        if action not in ALLOWED_ACTIONS:
            raise ADBError("action_not_allowed", "Only the seven documented phone actions are allowed")
        args = dict(proposal)
        nested = proposal.get("args", proposal.get("params", {}))
        if not isinstance(nested, dict):
            raise ADBError("invalid_proposal", "Action args must be an object")
        args.update(nested)
        width, height = observation["width"], observation["height"]
        if proposal.get("observation_id") and proposal["observation_id"] != observation["observation_id"]:
            raise ADBError("observation_mismatch", "Proposal refers to a different observation")
        if action == "tap":
            target = None
            if args.get("target_id"):
                target = next((node for node in observation["targets"] if node["id"] == args["target_id"]), None)
                if not target or not target.get("enabled", True):
                    raise ADBError("target_not_found", "Target is absent or disabled in this observation")
            if "x" in args and "y" in args:
                x, y = self._point(args["x"], args["y"], width, height)
            elif target:
                x, y = target["center"]
            else:
                raise ADBError("invalid_coordinates", "A tap needs native pixel coordinates or a current target_id")
            if target:
                l, t, r, b = target["bounds"]
                if not (l <= x < r and t <= y < b):
                    raise ADBError("target_bounds_mismatch", "Tap coordinates do not lie inside their claimed target")
            overlapping = [node for node in observation["targets"]
                           if node["bounds"][0] <= x < node["bounds"][2] and node["bounds"][1] <= y < node["bounds"][3]
                           and (node["bounds"][2] - node["bounds"][0]) * (node["bounds"][3] - node["bounds"][1]) <= width * height * 0.4]
            if not target and not any(args.get(key) for key in ("target_text", "target_label", "label")) and not overlapping:
                raise ADBError("target_label_required", "A visual coordinate tap must include target_text for the business safety gate")
            self._business_check(action, args, overlapping + ([target] if target else []))
            args.update(x=x, y=y)
        elif action == "swipe":
            self._business_check(action, args)
            start = args.get("start", args.get("from"))
            end = args.get("end", args.get("to"))
            if isinstance(start, (list, tuple)) and len(start) == 2:
                args.update(x1=start[0], y1=start[1])
            if isinstance(end, (list, tuple)) and len(end) == 2:
                args.update(x2=end[0], y2=end[1])
            x1, y1 = self._point(args.get("x1"), args.get("y1"), width, height)
            x2, y2 = self._point(args.get("x2"), args.get("y2"), width, height)
            duration = args.get("duration_ms", 350)
            if isinstance(duration, bool) or not isinstance(duration, (int, float)) or not 50 <= duration <= 1500:
                raise ADBError("invalid_duration", "Swipe duration must be between 50 and 1500 milliseconds")
            args.update(x1=x1, y1=y1, x2=x2, y2=y2, duration_ms=int(duration))
        elif action == "type_text":
            if not isinstance(args.get("text"), str) or not 0 < len(args["text"]) <= 4096 or "\x00" in args["text"]:
                raise ADBError("invalid_text", "Input text must contain 1–4096 characters without NUL")
        elif action == "wait":
            duration = args.get("duration_ms", args.get("ms", 400))
            if isinstance(duration, bool) or not isinstance(duration, (int, float)) or not 0 <= duration <= 1500:
                raise ADBError("invalid_duration", "Wait duration must be between 0 and 1500 milliseconds")
            args["duration_ms"] = int(duration)
        elif action == "open_app":
            self._business_check(action, args)
            args["packages"] = self._packages(args)
        elif action == "open_link":
            self._business_check(action, args)
            args.update(self._validate_link(args))
        expected = args.get("expected_package")
        if expected and expected != observation["package"]:
            raise ADBError("foreground_mismatch", "Proposal expects a different foreground package")
        return action, args

    def _packages(self, args, platform=None):
        platform = str(platform or args.get("platform") or "").upper()
        platform = {"TAOBAO": "TAOBAO_FAMILY", "TMALL": "TAOBAO_FAMILY"}.get(platform, platform)
        package = args.get("package")
        all_packages = tuple(package_name for packages in PLATFORM_PACKAGES.values() for package_name in packages)
        if package:
            if package not in all_packages or (platform and package not in PLATFORM_PACKAGES.get(platform, ())):
                raise ADBError("package_not_allowed", "Native app package is outside the comparison platform allowlist")
            return (package,)
        if platform not in PLATFORM_PACKAGES:
            raise ADBError("platform_required", "Choose TAOBAO_FAMILY or JD for native app opening")
        return PLATFORM_PACKAGES[platform]

    def _validate_link(self, args):
        url = args.get("url")
        if not isinstance(url, str) or len(url) > 4096 or any(ord(c) < 32 for c in url):
            raise ADBError("invalid_url", "A bounded HTTP(S) comparison-platform link is required")
        try:
            parsed = urllib.parse.urlsplit(url)
            host, port = (parsed.hostname or "").lower(), parsed.port
        except ValueError:
            raise ADBError("invalid_url", "URL cannot be parsed safely")
        if parsed.scheme.lower() not in ("http", "https") or not host or parsed.username is not None or parsed.password is not None or port not in (None, 80, 443):
            raise ADBError("url_not_allowed", "Only HTTP(S) links without credentials or custom ports are allowed")
        platform = next((name for name, domains in URL_DOMAINS.items()
                         if any(host == domain or host.endswith("." + domain) for domain in domains)), None)
        if not platform:
            raise ADBError("url_not_allowed", "Link host is outside the comparison platform allowlist")
        requested = str(args.get("platform") or platform).upper()
        requested = {"TAOBAO": "TAOBAO_FAMILY", "TMALL": "TAOBAO_FAMILY"}.get(requested, requested)
        if requested != platform:
            raise ADBError("platform_mismatch", "Link and selected platform disagree")
        decoded = urllib.parse.unquote(urllib.parse.unquote(host + "/" + parsed.path + "?" + parsed.query + "#" + parsed.fragment))
        if _UNSAFE_ROUTE.search(decoded):
            raise ADBError("prohibited_commerce_action", "Checkout, order, purchase and payment routes cannot be opened")
        for key, value in urllib.parse.parse_qsl(parsed.query):
            if key.lower() in ("url", "redirect", "redirect_url", "redirecturl", "target", "next", "returnurl") and ("://" in urllib.parse.unquote(value) or value.startswith("//")):
                raise ADBError("nested_redirect_not_allowed", "Nested link redirects require human review")
        return {"url": url, "platform": platform, "packages": self._packages(args, platform)}

    def _resolve_component(self, serial, packages, timings, url=None):
        for package in packages:
            words = ["cmd", "package", "resolve-activity", "--brief"]
            if url:
                words += ["-a", "android.intent.action.VIEW", "-c", "android.intent.category.BROWSABLE", "-d", url, "-p", package]
            else:
                words += ["-a", "android.intent.action.MAIN", "-c", "android.intent.category.LAUNCHER", "-p", package]
            raw = self._shell(serial, words, "resolve_native_activity", timings, timeout=2.0).decode("utf-8", "replace")
            for line in reversed(raw.splitlines()):
                component = line.strip()
                if _COMPONENT_RE.fullmatch(component) and component.split("/", 1)[0] == package:
                    return component
        raise ADBError("native_activity_unavailable", "No allowed native activity resolved from current package metadata; visual/manual navigation is required")

    def _before_send(self, serial, task_id, owner, record):
        self._owner_check(serial, owner, task_id)
        self._age_check(record)

    def _type_via_ui_automation(self, serial, text, timings, before_send, before_text):
        driver = self.text_driver_path
        if not driver.is_file():
            raise ADBError('requires_manual_input', 'Build the local UI Automator text driver before Unicode input')
        package = before_text().get('package')
        if package not in {p for packages in PLATFORM_PACKAGES.values() for p in packages}:
            raise ADBError('foreground_mismatch', 'Text driver only writes to the current shopping platform')
        remote = '/data/local/tmp/dealpilot-text-%s.jar' % hashlib.sha256(driver.read_bytes()).hexdigest()[:16]
        self._command(serial, ['push', str(driver), remote], 'prepare_text_driver', timings, timeout=4)
        words = ['uiautomator', 'runtest', remote, '-s', '-c', 'com.dealpilot.lab.ime.SearchTextTest',
                 '-e', 'expectedPackage', package]
        # The existing driver checks the focused, editable, non-password field
        # in this same invocation before its one write. A separate probe adds
        # a process and can briefly disturb window focus when it disconnects.
        before_text()
        before_send()
        encoded = base64.b64encode(text.encode('utf-8')).decode('ascii')
        reply = self._shell(serial, words + ['-e', 'textBase64', encoded, '-e', 'expiresAt', str(int(time.time() * 1000 + 6000))],
                            'set_search_text', timings, timeout=8, mutating=True).decode('utf-8', 'replace')
        if 'DP_TEXT:ATTEMPT' not in reply and 'DP_TEXT:ACCEPTED' not in reply:
            rejected = ('DP_TEXT:NO_FOCUSED_EDITOR' in reply or 'DP_TEXT:EXPIRED' in reply)
            if rejected:
                timings[-1]['input_attempted'] = False
                code = 'input_method_not_ready' if 'DP_TEXT:NO_FOCUSED_EDITOR' in reply else 'stale_observation'
                raise ADBError(code, 'The text driver rejected input before writing; observe the current search field')
        if 'DP_TEXT:ACCEPTED' not in reply:
            raise ADBError('input_commit_unacknowledged', 'Text action was not acknowledged; reobserve without replay', uncertain=True)
        return {'input_method': 'ui_automation_set_text', 'characters': len(text), 'input_method_restored': True,
                'keyboard_changed': False}

    def _type_text(self, serial, args, timings, before_send, before_text):
        text = args["text"]
        if self.unicode_driver == 'ui_automation':
            return self._type_via_ui_automation(serial, text, timings, before_send, before_text)
        all_imes = self._shell(serial, ["ime", "list", "-a", "-s"], "list_input_methods", timings, timeout=2.0).decode("utf-8", "replace").split()
        if HELPER_IME not in all_imes:
            if any(ord(char) < 32 or ord(char) > 126 for char in text) or "%" in text:
                raise ADBError("requires_manual_input", "Chinese/Unicode input requires the local debug IME helper (phone_helper/build.py), installed and approved on the device; enter this text manually until then")
            before_text()
            before_send()
            self._shell(serial, ["input", "text", text.replace(" ", "%s")], "input_text_ascii", timings,
                        timeout=self.input_timeout, mutating=True)
            return {"input_method": "android_ascii", "characters": len(text)}
        enabled = self._shell(serial, ["ime", "list", "-s"], "enabled_input_methods", timings, timeout=2.0).decode("utf-8", "replace").split()
        original = self._shell(serial, ["settings", "get", "secure", "default_input_method"], "current_input_method", timings, timeout=2.0).decode("utf-8", "replace").strip()
        if not _COMPONENT_RE.fullmatch(original):
            raise ADBError("input_method_unavailable", "Original input method could not be read; refusing an unrestorable switch")
        restore_needed, enabled_here = False, False
        result, primary_error, cleanup_errors = None, None, []
        try:
            if HELPER_IME not in enabled:
                before_send()
                enabled_here = True
                self._shell(serial, ["ime", "enable", HELPER_IME], "enable_debug_ime", timings, mutating=True)
            if original != HELPER_IME:
                before_send()
                restore_needed = True
                self._shell(serial, ["ime", "set", HELPER_IME], "select_debug_ime", timings, mutating=True)
            # PING does not commit text. Bounded readiness probes are safe; COMMIT
            # below is sent exactly once even if its acknowledgement is missing.
            ready = False
            for attempt in range(3):
                before_send()
                ping = self._shell(serial, ["am", "broadcast", "--receiver-foreground", "-a", HELPER_PING,
                                            "-p", HELPER_PACKAGE], "debug_ime_ready", timings, timeout=1.0).decode("utf-8", "replace")
                if re.search(r"\bresult=1\b", ping):
                    ready = True
                    break
                if attempt < 2:
                    time.sleep(0.1)
            if not ready:
                raise ADBError("input_method_not_ready", "Debug IME did not report a focused editable connection; no text was sent")
            before_text()
            before_send()
            encoded = base64.b64encode(text.encode("utf-8")).decode("ascii")
            reply = self._shell(serial, ["am", "broadcast", "--receiver-foreground", "-a", HELPER_COMMIT,
                                         "-p", HELPER_PACKAGE, "--es", "payload", encoded,
                                         "--es", "request_id", uuid.uuid4().hex],
                                "commit_unicode_text", timings, timeout=self.input_timeout, mutating=True).decode("utf-8", "replace")
            if not re.search(r"\bresult=1\b", reply):
                raise ADBError("input_commit_unacknowledged", "Text broadcast has no successful commit acknowledgement; reobserve and never replay automatically", uncertain=True)
            result = {"input_method": "local_debug_ime", "characters": len(text), "input_method_restored": True}
        except ADBError as exc:
            primary_error = exc
        finally:
            # These are cleanup operations, never replays of the text commit.
            if restore_needed:
                try:
                    self._shell(serial, ["ime", "set", original], "restore_input_method", timings, mutating=True)
                    restored = self._shell(serial, ["settings", "get", "secure", "default_input_method"], "verify_restored_input_method", timings, timeout=2.0).decode("utf-8", "replace").strip()
                    if restored != original:
                        cleanup_errors.append("input_method_mismatch")
                except ADBError as exc:
                    cleanup_errors.append(exc.code)
            if enabled_here and not cleanup_errors:
                try:
                    self._shell(serial, ["ime", "disable", HELPER_IME], "disable_debug_ime", timings, mutating=True)
                except ADBError as exc:
                    cleanup_errors.append(exc.code)
        if cleanup_errors:
            raise ADBError("input_method_restore_failed", "Input method cleanup could not be confirmed; manual inspection is required (text must not be replayed)",
                           uncertain=True, system_accepted=bool(result))
        if primary_error:
            raise primary_error
        return result

    def execute(self, task_id, serial, proposal, observation, owner="AGENT"):
        timings, selected, action, record = [], None, None, None
        started = time.monotonic()
        result = {"ok": False, "status": "rejected", "sent": False, "system_accepted": False, "effect_verified": False}
        validation_started = started
        try:
            selected = self._select_serial(serial)
            queued_at = time.monotonic()
            with self._lock(selected):
                validation_started = time.monotonic()
                result["queue_ms"] = round((validation_started - queued_at) * 1000, 3)
                self._owner_check(selected, owner, task_id)
                record = self._observation_check(task_id, selected, observation)
                action, args = self._validate_action(proposal, record["payload"])
                result.update(action=action, serial=selected, observation_id=record["payload"]["observation_id"],
                              observation_age_ms=self._age_check(record))
                request_id = str(proposal.get("request_id") or proposal.get("action_id") or proposal.get("id") or "")[:200]
                replay_key = (str(task_id), selected, request_id) if request_id else None
                if replay_key and replay_key in self._sent_ids:
                    raise ADBError("action_already_sent", "Action ID was already sent; reobserve without replay")
                if action != "wait":
                    if record["payload"].get("input_allowed") is not True:
                        raise ADBError("observation_foreground_unverified", "Screenshot/window association is unknown or unstable; observe again before phone input")
                    self._foreground_check(selected, record, action, timings)
                result["validation_ms"] = round((time.monotonic() - validation_started) * 1000, 3)
                if action == "open_app":
                    args["component"] = self._resolve_component(selected, args["packages"], timings)
                elif action == "open_link":
                    args["component"] = self._resolve_component(selected, args["packages"], timings, args["url"])

                def before_send():
                    self._before_send(selected, task_id, owner, record)
                    record["consumed"] = True
                    if replay_key:
                        self._sent_ids[replay_key] = time.monotonic()
                        if len(self._sent_ids) > 8192:
                            self._sent_ids.pop(next(iter(self._sent_ids)))

                self._execution.before_spawn = before_send
                if action == "wait":
                    time.sleep(args["duration_ms"] / 1000.0)
                    result.update(ok=True, status="accepted", system_accepted=True, effect_verified=True,
                                  actual_effect="local_wait_completed")
                elif action == "type_text":
                    result.update(self._type_text(selected, args, timings, before_send,
                                                  lambda: self._foreground_check(selected, record, action, timings)))
                    result.update(ok=True, status="accepted", system_accepted=True)
                else:
                    before_send()
                    if action == "tap":
                        # On the attached phone a zero-duration `input tap`
                        # reached InputDispatcher but did not activate Taobao
                        # controls. One stationary 120 ms gesture did. Keep it
                        # one input, under the same observation/ownership gate.
                        words = ["input", "touchscreen", "swipe", args["x"], args["y"],
                                 args["x"], args["y"], 120]
                        result["press_duration_ms"] = 120
                    elif action == "swipe":
                        words = ["input", "swipe", args["x1"], args["y1"], args["x2"], args["y2"], args["duration_ms"]]
                    elif action == "back":
                        words = ["input", "keyevent", "4"]
                    elif action == "open_app":
                        words = ["am", "start", "-W", "-n", args["component"], "-a", "android.intent.action.MAIN", "-c", "android.intent.category.LAUNCHER"]
                    else:
                        words = ["am", "start", "-W", "-n", args["component"], "-a", "android.intent.action.VIEW", "-c", "android.intent.category.BROWSABLE", "-d", args["url"]]
                    reply = self._shell(selected, words, "action_" + action, timings, timeout=self.input_timeout,
                                        mutating=True).decode("utf-8", "replace")
                    if action in ("open_app", "open_link") and re.search(r"(?:^|\n)\s*(?:Error:|Exception|SecurityException)", reply):
                        raise ADBError("native_start_failed", "Android did not acknowledge native activity start", uncertain=True)
                    result.update(ok=True, status="accepted", system_accepted=True)
        except ADBError as exc:
            result.update(error=exc.code, detail=exc.detail, system_accepted=exc.system_accepted,
                          status="uncertain" if exc.uncertain else ("requires_manual_input" if exc.code == "requires_manual_input" else "rejected"))
        except (OSError, ValueError, TypeError) as exc:
            result.update(error="transport_error", detail=str(exc), status="uncertain" if record and record["consumed"] else "rejected")
        finally:
            self._execution.before_spawn = None
        result.update(serial=selected, timings=timings,
                      sent=any(t.get("mutating") and t.get("started") and t.get('input_attempted') is not False for t in timings),
                      adb_ms=round(sum(t.get("adb_ms", 0) for t in timings), 3),
                      duration_ms=round((time.monotonic() - started) * 1000, 3))
        if action:
            result["action"] = action
        if action == "type_text":
            result["text_commit_sent"] = any(t.get("operation") in ("input_text_ascii", "commit_unicode_text", "set_search_text") and t.get("started") and t.get('input_attempted') is not False for t in timings)
        if "validation_ms" not in result:
            result["validation_ms"] = round((time.monotonic() - validation_started) * 1000, 3)
        return result
