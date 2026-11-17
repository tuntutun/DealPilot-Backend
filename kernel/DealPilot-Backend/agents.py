"""Five PC execution roles, with legacy replay contracts. Workers have no phone access."""
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import shutil
import signal
import subprocess
import threading
import time
import uuid
from urllib.parse import urlsplit

from cli_https_bridge import CodexHTTPSBridge
from experiments import ExperimentPins

try:
    import jsonschema
except ImportError:
    jsonschema = None

ROOT = Path(__file__).resolve().parent
from algorithm_loader import ALGORITHM_ROOT
from dealpilot_algorithm.roles import ROLE_SPECS, SCHEMAS, DATA_SCHEMAS, COMMON, ROLE_GUIDANCE
from dealpilot_algorithm import roles as role_contracts


class EngineError(RuntimeError):
    pass


class ModelOutputError(EngineError):
    error_kind = 'output_contract'


def safe_text(text):
    text = re.sub(r"(?i)(bearer\s+)[^\s\"']+", r"\1[REDACTED]", text)
    return re.sub(r"\bsk-[A-Za-z0-9_-]+", "[REDACTED]", text)


def _cli_error_summary(value):
    """Keep transport/configuration facts, never arbitrary stdout/stderr text."""
    text = str(value or "")
    patterns = (
        ("stream disconnected before completion", r"stream disconnected before completion"),
        ("error sending request", r"error sending request"),
        ("request timed out", r"timed? out|timeout"),
        ("connection refused", r"connection refused"),
        ("connection reset", r"connection reset"),
        ("TLS/certificate error", r"certificate|tls|ssl"),
        ("model catalog refresh failed", r"(?:fail|error).{0,30}refresh|refresh.{0,30}(?:fail|error)"),
        ("configuration error", r"config\.toml|invalid configuration|reserved built-in provider"),
        ("upstream transport error", r"upstream_transport_error"),
        ("rate limit", r"rate.?limit"),
        ("authentication rejected", r"unauthorized|authentication failed|invalid.api.key|forbidden"),
    )
    facts = [label for label, pattern in patterns if re.search(pattern, text, re.I)]
    statuses = sorted(set(re.findall(r"\b(?:400|401|403|407|408|413|429|500|502|503|504)\b", text)))
    if statuses:
        facts.append("HTTP " + ",".join(statuses))
    return "; ".join(facts) or "CLI reported an error; unclassified message details omitted"


def _safe_cli_error(event):
    error = event.get("error") or {}
    message = error.get("message") if isinstance(error, dict) else error
    message = message or event.get("message") or ""
    code = error.get("code") if isinstance(error, dict) else None
    code = code if isinstance(code, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", code) and not code.startswith("sk-") else None
    return {"event_type": event.get("type"), "error_type": "CLITurnFailed" if event.get("type") == "turn.failed" else "CLIErrorEvent",
            "code": code, "message": _cli_error_summary(message)}


def _exception_summary(error):
    if isinstance(error, EngineError):
        return safe_text(str(error))[:1800]
    if jsonschema and isinstance(error, jsonschema.ValidationError):
        return "SchemaValidationError: 角色输出不符合契约"
    if isinstance(error, json.JSONDecodeError):
        return "JSONDecodeError: line %d column %d" % (error.lineno, error.colno)
    return type(error).__name__ + ": exception details omitted"


def validate_shape(value, schema, path="result"):
    """Strict fallback for the limited, closed schemas used by these roles."""
    if 'anyOf' in schema:
        for branch in schema['anyOf']:
            try:
                validate_shape(value, branch, path)
                break
            except EngineError:
                pass
        else:
            raise EngineError(path + ' 不符合任何允许的结构')
    kinds = schema.get("type", [])
    kinds = [kinds] if isinstance(kinds, str) else kinds
    checks = {"null": value is None, "string": isinstance(value, str), "boolean": type(value) is bool,
              "integer": type(value) is int, "number": type(value) in (int, float),
              "object": isinstance(value, dict), "array": isinstance(value, list)}
    if kinds and not any(checks.get(kind, False) for kind in kinds):
        raise EngineError(path + " 字段类型不符合契约，要求 " + '/'.join(kinds))
    if "enum" in schema and value not in schema["enum"]:
        raise EngineError(path + " 枚举值不符合契约")
    if isinstance(value, str):
        if len(value) < schema.get('minLength', 0) or len(value) > schema.get('maxLength', float('inf')):
            raise EngineError(path + ' 文本长度不符合契约')
    if type(value) in (int, float):
        if value < schema.get('minimum', float('-inf')) or value > schema.get('maximum', float('inf')):
            raise EngineError(path + ' 数值范围不符合契约')
    if isinstance(value, list):
        if len(value) < schema.get('minItems', 0) or len(value) > schema.get('maxItems', float('inf')):
            raise EngineError(path + ' 数组长度不符合契约')
    if isinstance(value, dict):
        properties = schema.get("properties", {})
        missing = [key for key in schema.get("required", []) if key not in value]
        if missing:
            raise EngineError(path + " 缺少必要字段：" + ', '.join(missing))
        extra = set(value) - set(properties)
        if schema.get("additionalProperties") is False and extra:
            raise EngineError(path + " 含未定义字段：" + ', '.join(sorted(extra)))
        for key, item in value.items():
            if key in properties:
                validate_shape(item, properties[key], path + "." + key)
    if isinstance(value, list) and "items" in schema:
        for index, item in enumerate(value):
            validate_shape(item, schema["items"], path + "[" + str(index) + "]")


class AgentEngine:
    supports_goal_options = True
    execution_profile = 'pc_fused_v1'
    def __init__(self, store, data_dir, library_dir=None, executable=None, timeout=60, max_parallel=3, use_https_bridge=None, model=None):
        self.store = store
        self.data_dir = Path(data_dir).resolve()
        self.library_dir = Path(library_dir).resolve() if library_dir else None
        self.executable = executable or os.environ.get("DEALPILOT_CODEX") or os.environ.get("CODEX_APP_RUNTIME_CLI_PATH") or shutil.which("codex")
        self.use_https_bridge = (executable is None and os.environ.get("DEALPILOT_CLI_HTTPS_BRIDGE", "1") != "0") if use_https_bridge is None else use_https_bridge
        self.worker_model = model or os.environ.get("DEALPILOT_MODEL")
        if not self.worker_model:
            config_home = Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex")))
            try:
                for line in (config_home / "config.toml").read_text().splitlines():
                    if line.lstrip().startswith("["):
                        break
                    match = re.fullmatch(r'\s*model\s*=\s*"([A-Za-z0-9._:/+-]+)"\s*(?:#.*)?', line)
                    if match:
                        self.worker_model = match.group(1)
                        break
            except OSError:
                pass
        self.timeout = timeout
        self._semaphore = threading.Semaphore(max_parallel)
        self._lock = threading.RLock()
        self._active = {}
        self._last_error = None
        self._auth = None
        self._auth_checked = 0
        self._last_success = None
        self._catalog_lock = threading.Lock()
        self._catalog_path = None
        self._pins = ExperimentPins(store, ALGORITHM_ROOT, self.worker_model)
        self.execution_profile = self._pins.config.get('execution_profile', 'pc_fused_v1')
        self._health_path = self.data_dir / "engine-health.json"
        if self._health_path.is_file():
            try:
                health = json.loads(self._health_path.read_text())
                self._last_error = health.get("last_error")
                self._last_success = health.get("last_success")
            except (OSError, ValueError):
                pass

    def _save_health(self):
        with self._lock:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            temporary = self._health_path.with_suffix(".tmp")
            temporary.write_text(json.dumps({"last_error": self._last_error, "last_success": self._last_success,
                "tested_at": dt.datetime.now(dt.timezone.utc).isoformat()}, ensure_ascii=False))
            temporary.replace(self._health_path)

    def status(self):
        if self.executable and (not self._auth_checked or time.monotonic() - self._auth_checked > 60):
            try:
                result = subprocess.run([self.executable, "login", "status"], capture_output=True, text=True, timeout=4)
                self._auth = result.returncode == 0 and "logged in" in (result.stdout + result.stderr).lower()
            except (OSError, subprocess.TimeoutExpired):
                self._auth = False
            self._auth_checked = time.monotonic()
        with self._lock:
            return {"name": "Codex 独立角色进程", "available": bool(self.executable), "authenticated": self._auth,
                    "ready": bool(self._last_success and not self._last_error),
                    "status": "MODEL_UNREACHABLE" if self._last_error else ("READY" if self._last_success else "NOT_TESTED"),
                    "last_error": self._last_error, "last_success": self._last_success,
                    "active_roles": [{k: v[k] for k in ("role", "task_id", "request_id")} for v in self._active.values()], "max_parallel": 3,
                    "transport": "codex exec --json --output-schema" + (" via local HTTPS bridge" if self.use_https_bridge else ""), "mock": False, "model": self.worker_model, "algorithm_sha256": self._pins.algorithm_hash}

    def cancel(self, task_id):
        with self._lock:
            processes = [v["process"] for v in self._active.values() if v["task_id"] == task_id]
        for proc in processes:
            self._terminate(proc)

    @staticmethod
    def _terminate(proc):
        if proc.poll() is not None:
            return
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        except PermissionError:
            # Some managed hosts permit signalling the owned child but not a
            # process group. Never target a PID other than this Popen child.
            try:
                proc.terminate()
            except ProcessLookupError:
                return
        try:
            proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except PermissionError:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass

    def pin(self, task_id):
        with self._lock:
            return self._pins.pin(task_id)

    def continue_demand_handoff(self, task_id):
        """Resume a pre-search handoff after a compatible host-only fix.

        The existing immutable experiment is preserved by continue_segment.
        Model/algorithm changes and later shopping stages still require their
        original deployment or a separate run.
        """
        with self._lock:
            task = self.store.get_task(task_id) or {}
            saved = self._pins.load(task_id)
            state = (task.get('context') or {}).get('runtime') or {}
            if (not saved or task.get('status') != 'HUMAN_WAIT' or state.get('stage') != 'demand'
                    or (task.get('manual_request') or {}).get('type') not in {'choose_product_goal', 'clarify'}
                    or saved['algorithm']['sha256'] != self._pins.algorithm_hash
                    or saved['model'] != self.worker_model or saved['host_sha256'] == self._pins.host_hash):
                raise RuntimeError('This task belongs to another deployment/model; create a separate run')
            return self._pins.continue_segment(task_id, '用户恢复初始需求交接，接续兼容的接口修复；保留原实验快照和需求结果')

    def _instructions(self, role, task_id, input_data):
        snapshot = self._pins.load(task_id)
        sources = snapshot['algorithm_sources'] if snapshot else self._pins.algorithm
        default = role_contracts.guidance_for(role, input_data.get('subtask'), input_data.get('_parallel_section'))
        base = sources.get('prompts/' + role + '.txt', default)
        library = snapshot['experiences'] if snapshot else self.store.list_experiences()
        entries = []
        for entry in library:
            applicable = entry.get("status") == "active" or (entry.get("status") == "session_verified" and entry.get("provenance", {}).get("task_id") == task_id)
            if applicable and entry.get("role") in (role, "ANY", "all", "") and entry.get("platform", "ANY") in ("ANY", input_data.get("platform")):
                entries.append({k: entry.get(k) for k in ("id", "type", "title", "revision", "content")})
        prompts = [entry for entry in entries if entry.get("type") == "prompt"]
        rules = [entry for entry in entries if entry.get("type") != "prompt"][:3]
        # Experiences may refine business decisions, never replace the owned
        # role scope or reintroduce a second output contract in a message.
        clean = role_contracts.business_guidance
        text = default
        if (role, input_data.get('subtask')) in {
                ('page_info', 'CART_FACTS'), ('product_extractor', 'CART'),
                ('evidence_reviewer', 'verify_cart_quote'), ('demand', 'interpret_supplement')}:
            # A generic on-disk prompt (or learned replacement) predates the
            # listing/SKU authority split. The cart subtask owns its scope.
            text = default
            prompts = []
        extras = []
        if base != default and not input_data.get('subtask') and clean(base):
            extras.append(clean(base))
        selected = []
        for entry in prompts[:1] + rules:
            content = clean(entry.get('content'))
            if content:
                extras.append(content)
                selected.append({**entry, 'content': content})
        return (COMMON + "\n本次独立角色：" + role + "\n" + text
                + ("\n可参考的业务经验：\n" + '\n'.join(extras) if extras else '')), selected

    def _model_catalog(self):
        started = time.monotonic()
        with self._catalog_lock:
            cached = self._catalog_path is not None
            if self._catalog_path is None:
                executable = Path(self.executable).resolve()
                stat = executable.stat()
                identity = "%s:%s:%s" % (executable, stat.st_mtime_ns, stat.st_size)
                fingerprint = hashlib.sha256(identity.encode()).hexdigest()[:16]
                path = self.data_dir / ("codex-bundled-models-%s.json" % fingerprint)
                if path.is_file():
                    catalog = json.loads(path.read_text())
                else:
                    result = subprocess.run([str(executable), "debug", "models", "--bundled"],
                                            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=5)
                    if result.returncode:
                        raise EngineError("本机 CLI bundled 模型目录导出失败；未改用其他模型")
                    catalog = json.loads(result.stdout)
                models = catalog.get("models") if isinstance(catalog, dict) else None
                if not isinstance(models, list) or not models or not all(isinstance(item, dict) and item.get("slug") for item in models):
                    raise EngineError("本机 bundled 模型目录结构无效")
                if self.worker_model and self.worker_model not in {item["slug"] for item in models}:
                    raise EngineError("所选模型不在本机 bundled 目录中；未替换模型")
                if not path.exists():
                    self.data_dir.mkdir(parents=True, exist_ok=True)
                    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
                    try:
                        temporary.write_text(json.dumps(catalog, ensure_ascii=False))
                        temporary.chmod(0o600)
                        temporary.replace(path)
                    finally:
                        if temporary.exists():
                            temporary.unlink()
                self._catalog_path = path
            return {"path": str(self._catalog_path), "source": "bundled", "cache_hit": cached,
                    "load_ms": round((time.monotonic() - started) * 1000, 3)}

    @staticmethod
    def _transport_images(role, images, directory, request_id, subtask=None):
        originals = [str(Path(path).resolve()) for path in images or []]
        for path in originals:
            if not Path(path).is_file():
                raise EngineError("输入图像文件不存在")
        candidate_visual = ((role == 'product_extractor' and subtask == 'CANDIDATES')
                            or (role == 'evidence_reviewer' and subtask == 'verify_candidate_facts'))
        if (role not in {"planner", "page_recognizer", "page_operator", "navigator", "page_info"} and not candidate_visual) or not any(Path(path).suffix.lower() == ".png" for path in originals):
            return originals, []
        try:
            from PIL import Image
        except ImportError as error:
            raise EngineError("导航传输图需要 Pillow；请使用含 Pillow 的 Python 解释器，禁止静默替换编码参数") from error
        transport, transforms = [], []
        for index, original in enumerate(originals):
            if Path(original).suffix.lower() != ".png":
                transport.append(original)
                continue
            started = time.monotonic()
            suffix = '.webp' if candidate_visual and role == 'product_extractor' else '.jpg'
            destination = directory / ("transport-%s-%d%s" % (request_id, index, suffix))
            with Image.open(original) as image:
                if image.format != "PNG":
                    raise EngineError("PNG 输入内容与文件类型不符")
                image.load()
                width, height = image.size
                if candidate_visual:
                    # Keep extraction lossless. Candidate-only review uses a
                    # high-quality transport copy at the same native geometry;
                    # original evidence and money-audit images stay untouched.
                    if role == 'evidence_reviewer':
                        # The native CLI can expand WebP during request
                        # normalization. JPEG was measured on the actual wire.
                        image.convert('RGB').save(str(destination), 'JPEG', quality=85,
                                                  subsampling=0, optimize=True, progressive=False)
                    else:
                        image.convert('RGB').save(str(destination), 'WEBP', lossless=True,
                                                  quality=100, method=4, exact=True)
                else:
                    image.convert("RGB").save(str(destination), "JPEG", quality=92, subsampling=0,
                                              optimize=False, progressive=False)
            encoding = ({'format': 'WEBP', 'lossless': True, 'quality': 100}
                        if candidate_visual and role == 'product_extractor' else {
                        'format': 'JPEG', 'quality': 85 if candidate_visual else 92,
                        'lossless': False, 'subsampling': 0})
            transforms.append({"source_path": original, "derived_path": str(destination), **encoding,
                               "width": width, "height": height,
                               "source_bytes": Path(original).stat().st_size, "transport_bytes": destination.stat().st_size,
                               "encoding_ms": round((time.monotonic() - started) * 1000, 3)})
            transport.append(str(destination))
        return transport, transforms

    def call(self, role, task_id, input_data, images=None, cancelled=None):
        if role not in SCHEMAS:
            raise ValueError("unknown role: " + role)
        if not self.executable:
            raise EngineError("未找到 Codex CLI，真实角色引擎不可用")
        cancelled = cancelled or (lambda: False)
        snapshot = self.pin(task_id)
        schema = getattr(role_contracts, 'schema_for', lambda role, subtask: SCHEMAS[role])(role, input_data.get('subtask'))
        request_id = uuid.uuid4().hex
        started = time.monotonic()
        self.store.event(task_id, "ROLE_QUEUED", role=role, step_id=request_id, message="独立角色等待执行槽位", data={"request_id": request_id})
        while not self._semaphore.acquire(timeout=0.2):
            if cancelled():
                raise EngineError("任务批次已失效，取消排队角色")
        process = None
        bridge = None
        cli_errors = []
        stderr_summaries = []
        image_transforms = []
        catalog = None
        status = "FAILED"
        metrics = {"queue_ms": round((time.monotonic() - started) * 1000, 2), "first_event_ms": None,
                   "first_content_ms": None, "model_ms": None, "parse_ms": None, "validation_ms": None,
                   "prepare_ms": None, "process_ms": None, "turn_completed_ms": None,
                   "cleanup_ms": None, "cleanup_terminated": False, "process_exit_code": None}
        process_started = None
        run_start = time.monotonic()
        try:
            if cancelled():
                raise EngineError("任务批次已失效")
            directory = self.data_dir / "tasks" / task_id
            directory.mkdir(parents=True, exist_ok=True)
            worker = directory / ("worker-" + request_id)
            worker.mkdir()
            schema_path = directory / ("schema-" + request_id + ".json")
            answer_path = directory / ("answer-" + request_id + ".json")
            prompt_path = directory / ("input-" + request_id + ".json")
            schema_path.write_text(json.dumps(schema, ensure_ascii=False))
            if len(images or []) > 8:
                raise EngineError("单次角色输入最多8张图；拒绝静默丢弃证据")
            transport_images, image_transforms = self._transport_images(role, images, directory, request_id,
                                                                        input_data.get('subtask'))
            if self.use_https_bridge:
                catalog = self._model_catalog()
            instructions, experiences = self._instructions(role, task_id, input_data)
            payload = {"request_id": request_id, "role": role, "task_id": task_id, "input": input_data}
            if image_transforms:
                payload["image_transforms"] = image_transforms
            prompt_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2))
            prompt = instructions + "\n\n本次任务数据：\n" + json.dumps(payload, ensure_ascii=False)
            (directory / ("prompt-" + request_id + ".txt")).write_text(prompt)
            effort = snapshot["config"]["role_effort"].get(role, snapshot["config"]["default_effort"])
            effort = snapshot['config'].get('subtask_effort', {}).get(
                role + '.' + str(input_data.get('subtask') or ''), effort)
            command = self._command(effort, worker, schema_path, answer_path, catalog, transport_images)
            if self.use_https_bridge:
                bridge = CodexHTTPSBridge()
                bridge.start()
                command.extend(bridge.provider_args())
            command.append("-")
            stderr_path = directory / ("stderr-" + request_id + ".txt")
            stderr_file = stderr_path.open("w")
            stderr_thread = None
            try:
                environment = self._worker_environment()
                metrics['prepare_ms'] = round((time.monotonic() - run_start) * 1000, 2)
                process_started = time.monotonic()
                process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, text=True, bufsize=1, start_new_session=True, env=environment)
                def read_stderr():
                    for line in process.stderr:
                        if not re.search(r"error|fail|timed? out|timeout|disconnect|reconnect|refused", line, re.I):
                            continue
                        summary = _cli_error_summary(line)
                        if len(stderr_summaries) < 32:
                            stderr_summaries.append(summary)
                            try:
                                stderr_file.write(summary + "\n")
                                stderr_file.flush()
                            except (OSError, ValueError):
                                pass
                stderr_thread = threading.Thread(target=read_stderr, name="codex-safe-stderr", daemon=True)
                stderr_thread.start()
                with self._lock:
                    self._active[request_id] = {"role": role, "task_id": task_id, "request_id": request_id, "process": process}
                self.store.event(task_id, "ROLE_START", role=role, step_id=request_id, message="真实独立 Codex 角色已启动",
                    data={"request_id": request_id, "process_id": process.pid, "tool": "codex.exec", "mcp": [],
                          "skill": [v["id"] for v in experiences if v.get("type") == "skill"],
                          "experience_versions": [{"id": v["id"], "revision": v["revision"]} for v in experiences],
                          "original_images": [str(Path(path).resolve()) for path in images or []],
                          "input_refs": list(dict.fromkeys([str(prompt_path)] + [str(Path(path).resolve()) for path in images or []] + transport_images)),
                          "image_transforms": image_transforms, "model_catalog": catalog, "queue_ms": metrics["queue_ms"],
                          "reasoning_effort": effort, "model_selection": "experiment_pinned", "experiment_sha256": snapshot["snapshot_sha256"],
                          "model": self.worker_model, "isolated_worker_config": bool(self.worker_model),
                          "transport": "local_https_bridge" if bridge else "native_https"})
                lines = queue.Queue()
                def read_lines():
                    for line in process.stdout:
                        lines.put(line)
                    lines.put(None)
                threading.Thread(target=read_lines, daemon=True).start()
                process.stdin.write(prompt)
                process.stdin.close()
                content, turn_completed = self._read_turn(process, lines, bridge, cancelled, run_start, metrics,
                                                          cli_errors, task_id, role, request_id)
                cleanup_started = time.monotonic()
                try:
                    process.wait(timeout=0.25 if turn_completed else 1)
                except subprocess.TimeoutExpired:
                    if not turn_completed:
                        raise
                    metrics['cleanup_terminated'] = True
                    self._terminate(process)
                metrics['cleanup_ms'] = round((time.monotonic() - cleanup_started) * 1000, 2)
            finally:
                try:
                    if process is not None and process.poll() is None:
                        self._terminate(process)
                finally:
                    if stderr_thread is not None:
                        stderr_thread.join(timeout=1)
                    stderr_file.close()
                    if process_started is not None:
                        metrics['process_ms'] = round((time.monotonic() - process_started) * 1000, 2)
                    if process is not None:
                        metrics['process_exit_code'] = process.poll()
            if process.returncode and not turn_completed:
                details = cli_errors[-1]["message"] if cli_errors else "; ".join(stderr_summaries[-3:])
                details = details or "CLI exited with status %s" % process.returncode
                raise EngineError("独立角色进程失败：" + details)
            if not turn_completed:
                raise EngineError("角色进程退出但未报告完成事件；已保留任务进度")
            answer = self._parse_answer(content, answer_path, schema, metrics)
            if cancelled():
                raise EngineError("旧任务批次结果已丢弃")
            temporary = answer_path.with_suffix('.tmp')
            temporary.write_text(json.dumps(answer, ensure_ascii=False))
            temporary.replace(answer_path)
            status = answer["status"]
            self._last_success = dt.datetime.now(dt.timezone.utc).isoformat()
            self._last_error = None
            self._save_health()
            self.store.event(task_id, "ROLE_END", role=role, step_id=request_id, message=answer["summary"],
                status=status, duration_ms=round((time.monotonic() - run_start) * 1000, 2),
                data={"request_id": request_id, "process_id": process.pid, "output": answer,
                      "output_ref": str(answer_path),
                      "transport_requests": bridge.metrics() if bridge else [], "cli_errors": cli_errors,
                      "image_transforms": image_transforms, "model_catalog": catalog, **metrics})
            return answer
        except Exception as exc:
            self._last_error = _exception_summary(exc)
            self._save_health()
            self.store.event(task_id, "ROLE_END", role=role, step_id=request_id, message=self._last_error,
                status="FAILED", duration_ms=round((time.monotonic() - run_start) * 1000, 2),
                data={**metrics, "exception_type": type(exc).__name__, "cli_errors": cli_errors,
                      "stderr_summaries": list(stderr_summaries), "image_transforms": image_transforms,
                      "model_catalog": catalog, "transport_requests": bridge.metrics() if bridge else []})
            if isinstance(exc, EngineError):
                raise
            raise EngineError(self._last_error) from exc
        finally:
            if process is not None and process.poll() is None:
                self._terminate(process)
            if process is not None:
                for stream in (process.stdout, process.stdin, process.stderr):
                    if stream is not None and not stream.closed:
                        try:
                            stream.close()
                        except (OSError, ValueError):
                            pass
            if bridge is not None:
                bridge.close()
            with self._lock:
                self._active.pop(request_id, None)
            self._semaphore.release()

    def _command(self, effort, worker, schema_path, answer_path, catalog, transport_images):
        """Codex CLI argv for one sandboxed, tool-less, schema-bound role turn."""
        command = [self.executable, "exec", "--ephemeral", "--skip-git-repo-check",
                   "--enable", "skip_host_skill_discovery", "--disable", "shell_tool", "--disable", "multi_agent",
                   "--config", 'model_reasoning_effort="' + effort + '"',
                   "--sandbox", "read-only", "--json", "--cd", str(worker),
                   "--output-schema", str(schema_path), "--output-last-message", str(answer_path)]
        if self.worker_model:
            command.extend(["--ignore-user-config", "--model", self.worker_model])
        if catalog:
            command.extend(["--config", "model_catalog_json=" + json.dumps(catalog["path"])])
        for path in transport_images:
            command.extend(["--image", str(Path(path).resolve())])
        return command

    @staticmethod
    def _worker_environment():
        """Parent environment minus host Codex session variables, plus the optional proxy."""
        environment = os.environ.copy()
        for name in ("CODEX_APP_TOOLS_PIPE_PATH", "CODEX_INTERNAL_ORIGINATOR_OVERRIDE", "CODEX_SESSION_ID", "CODEX_THREAD_ID", "CODEX_TOOL_CALL_ID"):
            environment.pop(name, None)
        proxy = environment.get("DEALPILOT_PROXY")
        if proxy:
            parsed_proxy = urlsplit(proxy)
            if parsed_proxy.scheme not in ("http", "https") or not parsed_proxy.hostname:
                raise EngineError("DEALPILOT_PROXY 必须是有效 HTTP/HTTPS 代理地址")
            environment.update(HTTP_PROXY=proxy, HTTPS_PROXY=proxy)
        return environment

    def _read_turn(self, process, lines, bridge, cancelled, run_start, metrics, cli_errors, task_id, role, request_id):
        """Consume CLI JSON events until turn.completed. Returns ``(content, turn_completed)``."""
        content = None
        eof = False
        turn_completed = False
        response_bytes, last_progress, grace_logged = 0, None, False
        while not eof or process.poll() is None:
            if cancelled():
                raise EngineError("任务已暂停或终止，丢弃旧角色结果")
            now = time.monotonic()
            transport = bridge.metrics()[-1:] if bridge else []
            metric = transport[0] if transport else {}
            received = metric.get('response_bytes') or 0
            if received > response_bytes:
                response_bytes, last_progress = received, now
            if now - run_start > self.timeout:
                # Do not kill a healthy answer that is still arriving,
                # then pay for a complete retry. Silent/stalled calls
                # retain the original deadline; total time is bounded.
                progressing = (metric.get('phase') == 'stream' and not metric.get('error_phase')
                               and metric.get('upstream_status') == 200 and last_progress is not None
                               and now - last_progress < min(5.0, self.timeout / 4)
                               and now - run_start < self.timeout * 1.5)
                if not progressing:
                    raise EngineError("角色请求达到时间预算；已保留任务进度")
                if not grace_logged:
                    grace_logged = True
                    self.store.event(task_id, 'ROLE_EVENT', role=role, step_id=request_id,
                        message='响应仍在持续接收，保留当前请求并使用有上限的流式宽限',
                        data={'base_timeout_ms': self.timeout * 1000, 'hard_timeout_ms': self.timeout * 1500,
                              'phone_action_replayed': False})
            try:
                line = lines.get(timeout=0.2)
            except queue.Empty:
                continue
            if line is None:
                eof = True
                continue
            if metrics["first_event_ms"] is None:
                metrics["first_event_ms"] = round((time.monotonic() - run_start) * 1000, 2)
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if event.get("type") in ("error", "turn.failed"):
                detail = _safe_cli_error(event)
                detail["received_ms"] = round((time.monotonic() - run_start) * 1000, 2)
                if len(cli_errors) < 16:
                    cli_errors.append(detail)
                    self.store.event(task_id, "ROLE_EVENT", role=role, step_id=request_id,
                                     message="CLI报告错误：" + detail["message"], data={"cli_error": detail})
                if event.get("type") == "turn.failed":
                    raise EngineError("CLI turn.failed: " + detail["message"])
            elif event.get("type") == "item.completed":
                item = event.get("item", {})
                if item.get("type") == "agent_message":
                    content = item.get("text", "")
                    if metrics["first_content_ms"] is None:
                        metrics["first_content_ms"] = round((time.monotonic() - run_start) * 1000, 2)
                elif item.get("type") in ("command_execution", "mcp_tool_call", "web_search"):
                    self.store.event(task_id, "ROLE_EVENT", role=role, step_id=request_id,
                        message="角色工具事件", data={"tool": item.get("type"), "status": item.get("status"),
                            "command": safe_text(str(item.get("command", "")))[:500]})
            elif event.get("type") == "turn.completed":
                turn_completed = True
                metrics['turn_completed_ms'] = round((time.monotonic() - run_start) * 1000, 2)
                self.store.event(task_id, "ROLE_USAGE", role=role, step_id=request_id, message="角色调用用量",
                                 data={"usage": event.get("usage", {})})
                # The completed turn is the protocol boundary. CLI
                # shutdown (including telemetry) may hang after it;
                # never spend the model budget waiting for process EOF.
                break
        return content, turn_completed

    @staticmethod
    def _parse_answer(content, answer_path, schema, metrics):
        parse_start = time.monotonic()
        # Prefer the final message from the completed turn. The CLI's
        # --output-last-message file may not be flushed before cleanup.
        if not content and answer_path.is_file() and answer_path.stat().st_size:
            content = answer_path.read_text()
        if not content:
            raise EngineError("角色未返回结构化结果")
        answer = json.loads(content)
        metrics["parse_ms"] = round((time.monotonic() - parse_start) * 1000, 2)
        validate_start = time.monotonic()
        if jsonschema:
            jsonschema.validate(answer, schema)
        elif not all(key in answer for key in ("status", "summary", "data", "evidence_refs", "missing_fields", "conflicts")):
            raise EngineError("角色结果缺少必要字段")
        else:
            validate_shape(answer, schema)
        metrics["validation_ms"] = round((time.monotonic() - validate_start) * 1000, 2)
        return answer


