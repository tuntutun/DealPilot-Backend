"""Local task persistence and the separate, versioned experience library."""

import copy
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import threading
from datetime import datetime, timezone
import uuid
import zipfile


_SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z")
_EXPERIENCE_TYPES = {"prompt", "skill", "navigation", "model_rule"}
_EXPERIENCE_STATUSES = {"draft", "session_verified", "active", "disabled"}
_PLATFORMS = {"ANY", "TAOBAO_FAMILY", "JD"}
_TEXT_EXPORT_DIRECTORIES = {"prompt": "prompts", "navigation": "navigation", "model_rule": "model_rules"}


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _identifier(value):
    if not isinstance(value, str) or not _SAFE_ID.fullmatch(value):
        raise ValueError("Invalid identifier")
    return value


class Store:
    """One shared Store is safe to use from runtime and HTTP worker threads.

    Experience content, its database, and its immutable snapshots all live in
    library_dir. The task database contains no copy of that library.
    """

    def __init__(self, data_dir, library_dir):
        self.data_dir = Path(data_dir).expanduser().resolve()
        self.library_dir = Path(library_dir).expanduser().resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        (self.data_dir / "tasks").mkdir(exist_ok=True)
        self.library_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        # Library disk sync/export must not hold up task events or device work.
        self._library_lock = threading.RLock()
        self._closed = False
        self._db = self._connect(self.data_dir / "tasks.sqlite3")
        self._library = self._connect(self.library_dir / "library.sqlite3")
        self._db.executescript("""
            CREATE TABLE IF NOT EXISTS tasks (
                id TEXT PRIMARY KEY, created_at TEXT NOT NULL, data_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id TEXT, timestamp TEXT NOT NULL, kind TEXT NOT NULL,
                role TEXT NOT NULL, step_id TEXT NOT NULL, message TEXT NOT NULL,
                data_json TEXT, duration_ms REAL, status TEXT
            );
            CREATE INDEX IF NOT EXISTS events_task_id ON events(task_id, id);
            CREATE TABLE IF NOT EXISTS deleted_tasks (id TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS telemetry_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        """)
        columns = {row['name'] for row in self._db.execute('PRAGMA table_info(events)')}
        if 'context_json' not in columns:
            self._db.execute('ALTER TABLE events ADD COLUMN context_json TEXT')
        self._db.execute('INSERT OR IGNORE INTO telemetry_settings VALUES (?,?)',
                         ('source_id', str(uuid.uuid4())))
        self.source_id = self._db.execute("SELECT value FROM telemetry_settings WHERE key='source_id'").fetchone()[0]
        self._library.executescript("""
            CREATE TABLE IF NOT EXISTS experiences (
                id TEXT PRIMARY KEY, updated_at TEXT NOT NULL, data_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS versions (
                id TEXT PRIMARY KEY, entry_id TEXT NOT NULL, revision INTEGER NOT NULL,
                created_at TEXT NOT NULL, reason TEXT NOT NULL, data_json TEXT NOT NULL,
                UNIQUE(entry_id, revision)
            );
            CREATE INDEX IF NOT EXISTS versions_entry ON versions(entry_id, revision);
        """)
        self._db.commit()
        self._library.commit()

    @staticmethod
    def _connect(path):
        connection = sqlite3.connect(str(path), timeout=10, check_same_thread=False)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA busy_timeout=10000")
        connection.execute("PRAGMA secure_delete=ON")
        return connection

    def create_task(self, payload):
        if not isinstance(payload, dict):
            raise ValueError("Task input must be an object")
        # Round-trip before entering the transaction; reject non-JSON input.
        task_input = json.loads(_json(payload))
        timestamp = _now()
        task = {
            "id": str(uuid.uuid4()), "status": "QUEUED", "input": task_input,
            "phase": "DEMAND", "side": "SOURCE",
            "platform": task_input.get("source_platform", "AUTO"), "context": {},
            "manual_request": None, "result": None, "error": None,
            "created_at": timestamp, "updated_at": timestamp, "revision": 0,
            "timing": {"state_since": timestamp},
        }
        with self._lock, self._db:
            self._db.execute("INSERT INTO tasks VALUES (?, ?, ?)",
                             (task["id"], timestamp, _json(task)))
            self._insert_event(task["id"], "TASK_CREATED", message="Task queued")
        return task

    def get_task(self, task_id):
        with self._lock:
            row = self._db.execute("SELECT data_json FROM tasks WHERE id=?", (task_id,)).fetchone()
            return json.loads(row["data_json"]) if row else None

    def list_tasks(self, archived=False):
        with self._lock:
            rows = self._db.execute("SELECT data_json FROM tasks ORDER BY created_at DESC, rowid DESC").fetchall()
            tasks = [json.loads(row["data_json"]) for row in rows]
            return [task for task in tasks if archived is None or bool(task.get("archived_at")) == archived]

    def screenshots(self, task_id):
        from task_cleanup import screenshots
        return screenshots(self, task_id)

    def delete_screenshots(self, task_id, names=None, all_images=False):
        from task_cleanup import delete_screenshots
        return delete_screenshots(self, task_id, names, all_images)

    def delete_task(self, task_id):
        from task_cleanup import delete_task
        return delete_task(self, task_id)

    def set_task_archived(self, task_id, archived):
        with self._lock, self._db:
            self._db.execute("BEGIN IMMEDIATE")
            row = self._db.execute("SELECT data_json FROM tasks WHERE id=?", (task_id,)).fetchone()
            if row is None:
                raise KeyError(task_id)
            task = json.loads(row["data_json"])
            if bool(task.get("archived_at")) == archived:
                return task
            if task["status"] not in {"PAUSED", "COMPLETED", "CANCELLED", "ERROR"}:
                raise RuntimeError("Stop the task before archiving or restoring it")
            task["archived_at"] = _now() if archived else None
            task["updated_at"] = _now()
            task["revision"] += 1
            self._db.execute("UPDATE tasks SET data_json=? WHERE id=?", (_json(task), task_id))
            self._insert_event(task_id, "TASK_ARCHIVED" if archived else "TASK_RESTORED",
                               message="任务已归档，记录与进度保留" if archived else "任务已恢复到列表，未自动运行")
        return task

    def update_task(self, task_id, patch):
        if not isinstance(patch, dict):
            raise ValueError("Task patch must be an object")
        patch = json.loads(_json(patch))
        with self._lock, self._db:
            self._db.execute("BEGIN IMMEDIATE")
            row = self._db.execute("SELECT data_json FROM tasks WHERE id=?", (task_id,)).fetchone()
            if row is None:
                raise KeyError(task_id)
            task = json.loads(row["data_json"])
            previous_status = task['status']
            previous_since = (task.get('timing') or {}).get('state_since')
            for key, value in patch.items():
                if key not in {"id", "created_at", "updated_at", "revision", "timing"}:
                    task[key] = value
            task["updated_at"] = _now()
            task["revision"] += 1
            if task['status'] != previous_status:
                task['timing'] = {'state_since': task['updated_at']}
            self._db.execute("UPDATE tasks SET data_json=? WHERE id=?", (_json(task), task_id))
            if task['status'] != previous_status:
                if previous_since:
                    self._state_duration(task_id, previous_status, previous_since, task['updated_at'])
                if task['status'] in {'COMPLETED', 'CANCELLED', 'ERROR'}:
                    self._state_duration(task_id, 'wall', task['created_at'], task['updated_at'],
                                         kind='TASK_DURATION', status=task['status'])
        return task

    def _state_duration(self, task_id, stage, started_at, ended_at, kind='STATE_DURATION', status='OK'):
        elapsed = (datetime.fromisoformat(ended_at.replace('Z', '+00:00')) -
                   datetime.fromisoformat(started_at.replace('Z', '+00:00'))).total_seconds() * 1000
        self._insert_event(task_id, kind, duration_ms=elapsed if elapsed >= 0 else None,
                           status=status, data={'module': 'task' if kind == 'TASK_DURATION' else 'task_state',
                                               'stage': stage.lower(), 'started_at': started_at,
                                               'ended_at': ended_at, 'clock': 'wall'})

    def _insert_event(self, task_id, kind, role="", step_id="", message="", data=None,
                      duration_ms=None, status=None):
        if task_id and self._db.execute('SELECT 1 FROM deleted_tasks WHERE id=?', (task_id,)).fetchone():
            return None
        timestamp = _now()
        row = self._db.execute('SELECT data_json FROM tasks WHERE id=?', (task_id,)).fetchone() if task_id else None
        task = json.loads(row[0]) if row else {}
        experiment = task.get('experiment') or {}
        context = {'phase': task.get('phase', ''), 'platform': task.get('platform', ''),
                   'side': task.get('side', ''), 'mode': task.get('mode', 'LIVE_WORKFLOW'),
                   'model': experiment.get('model') or '',
                   'algorithm_commit': (experiment.get('algorithm') or {}).get('git_commit') or '',
                   'algorithm_hash': (experiment.get('algorithm') or {}).get('sha256') or ''}
        cursor = self._db.execute(
            "INSERT INTO events(task_id,timestamp,kind,role,step_id,message,data_json,duration_ms,status,context_json) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (task_id, timestamp, kind, role, step_id, message,
             _json(data) if data is not None else None, duration_ms, status, _json(context)))
        return {"id": cursor.lastrowid, "task_id": task_id, "timestamp": timestamp,
                "kind": kind, "role": role, "step_id": step_id, "message": message,
                "data": copy.deepcopy(data), "duration_ms": duration_ms, "status": status}

    def event(self, task_id, kind, role="", step_id="", message="", data=None,
              duration_ms=None, status=None):
        if not isinstance(kind, str) or not kind:
            raise ValueError("Event kind is required")
        if duration_ms is not None:
            if isinstance(duration_ms, bool) or not isinstance(duration_ms, (int, float)) or duration_ms < 0:
                raise ValueError("duration_ms must be a non-negative measured interval or null")
            _json(duration_ms)  # Also rejects NaN and infinity.
        with self._lock, self._db:
            return self._insert_event(task_id, kind, role, step_id, message, data, duration_ms, status)

    def events(self, task_id=None, after=0):
        if isinstance(after, bool) or not isinstance(after, int) or after < 0 or after > 9223372036854775807:
            raise ValueError("after must be a non-negative event identifier")
        with self._lock:
            query = "SELECT * FROM events WHERE id>?"
            parameters = [after]
            if task_id is not None:
                query += " AND task_id=?"
                parameters.append(task_id)
            rows = self._db.execute(query + " ORDER BY id ASC LIMIT 1000", parameters).fetchall()
            events = []
            for row in rows:
                event = dict(row)
                encoded_data = event.pop("data_json")
                event.pop('context_json', None)
                event["data"] = json.loads(encoded_data) if encoded_data is not None else None
                events.append(event)
            return events

    def telemetry_batch(self, after, limit=500):
        with self._lock:
            rows = self._db.execute('SELECT * FROM events WHERE id>? ORDER BY id LIMIT ?',
                                    (after, min(max(int(limit), 1), 1000))).fetchall()
            result = []
            for row in rows:
                event = dict(row)
                event['data'] = json.loads(event.pop('data_json') or '{}')
                event['context'] = json.loads(event.pop('context_json') or '{}')
                result.append(event)
            return result

    def telemetry_checkpoint(self, destination, after=None):
        key = 'cursor:' + destination
        with self._lock, self._db:
            if after is not None:
                self._db.execute('INSERT INTO telemetry_settings VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                                 (key, str(after)))
            row = self._db.execute('SELECT value FROM telemetry_settings WHERE key=?', (key,)).fetchone()
            return int(row[0]) if row else 0

    def list_experiences(self):
        with self._library_lock:
            rows = self._library.execute(
                "SELECT data_json FROM experiences ORDER BY updated_at DESC, rowid DESC").fetchall()
            return [json.loads(row["data_json"]) for row in rows]

    def get_experience(self, entry_id):
        _identifier(entry_id)
        with self._library_lock:
            row = self._library.execute("SELECT data_json FROM experiences WHERE id=?", (entry_id,)).fetchone()
            return json.loads(row["data_json"]) if row else None

    @staticmethod
    def _validate_experience(entry):
        if not isinstance(entry.get("type"), str) or entry["type"] not in _EXPERIENCE_TYPES:
            raise ValueError("Experience type must be prompt, skill, navigation, or model_rule")
        if not isinstance(entry.get("platform"), str) or entry["platform"] not in _PLATFORMS:
            raise ValueError("Experience platform must be ANY, TAOBAO_FAMILY, or JD")
        if not isinstance(entry.get("status"), str) or entry["status"] not in _EXPERIENCE_STATUSES:
            raise ValueError("Invalid experience status")
        for field, limit in (("title", 500), ("role", 128), ("scope", 1000), ("content", 1000000)):
            value = entry.get(field)
            if not isinstance(value, str) or not value.strip() or len(value) > limit:
                raise ValueError("Experience %s must be a non-empty string (maximum %d characters)" % (field, limit))
        if not isinstance(entry.get("provenance"), dict):
            raise ValueError("Experience provenance must be an object")
        provenance = entry["provenance"]
        provenance.setdefault("task_id", None)
        provenance.setdefault("step_id", None)
        provenance.setdefault("reason", "")
        provenance.setdefault("evidence_refs", [])
        if not isinstance(provenance["reason"], str) or not isinstance(provenance["evidence_refs"], list):
            raise ValueError("Experience provenance requires a reason string and evidence_refs list")
        if not isinstance(entry.get("validation"), dict):
            raise ValueError("Experience validation must be an object")

    def _entry_directory(self, entry_id):
        entry_dir = self.library_dir / _identifier(entry_id)
        if entry_dir.is_symlink() or (entry_dir / "versions").is_symlink():
            raise ValueError("Experience directories may not be symbolic links")
        entry_dir.mkdir(exist_ok=True)
        (entry_dir / "versions").mkdir(exist_ok=True)
        return entry_dir

    def _skill_mirror_path(self, entry_id, create=False):
        skill_root = self.library_dir / "skills"
        skill_dir = skill_root / _identifier(entry_id)
        for directory in (skill_root, skill_dir):
            if directory.is_symlink() or (directory.exists() and not directory.is_dir()):
                raise ValueError("Skill directories must be real directories")
            if create:
                directory.mkdir(exist_ok=True)
        path = skill_dir / "SKILL.md"
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError("Skill mirror must be a regular file")
        return path

    @staticmethod
    def _atomic_bytes(path, value):
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="wb", dir=str(path.parent),
                                             prefix=".content-", suffix=".tmp", delete=False) as output:
                temporary = Path(output.name)
                output.write(value)
                output.flush()
                os.fsync(output.fileno())
            os.replace(str(temporary), str(path))
        finally:
            if temporary is not None and temporary.exists():
                temporary.unlink()

    @staticmethod
    def _atomic_json(path, value):
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=str(path.parent),
                                             prefix=".current-", suffix=".tmp", delete=False) as output:
                temporary = Path(output.name)
                json.dump(value, output, ensure_ascii=False, allow_nan=False, indent=2)
                output.write("\n")
                output.flush()
                os.fsync(output.fileno())
            os.replace(str(temporary), str(path))
        finally:
            if temporary is not None and temporary.exists():
                temporary.unlink()

    def save_experience(self, payload, entry_id=None):
        if not isinstance(payload, dict):
            raise ValueError("Experience must be an object")
        payload = json.loads(_json(payload))
        entry_id = _identifier(entry_id or payload.get("id") or str(uuid.uuid4()))
        with self._library_lock:
            self._library.execute("BEGIN IMMEDIATE")
            version_path = None
            version_created = False
            current_path = None
            previous = None
            current_replaced = False
            mirror_path = None
            mirror_previous = None
            mirror_changed = False
            try:
                row = self._library.execute("SELECT data_json FROM experiences WHERE id=?", (entry_id,)).fetchone()
                previous = json.loads(row["data_json"]) if row else None
                entry = copy.deepcopy(previous) if previous else {
                    "id": entry_id, "type": "prompt", "title": "", "role": "all",
                    "platform": "ANY", "scope": "task", "content": "", "status": "draft",
                    "provenance": {"task_id": None, "step_id": None, "reason": "", "evidence_refs": []},
                    "validation": {}, "created_at": _now(), "revision": 0,
                }
                for key, value in payload.items():
                    if key not in {"id", "revision", "versions", "created_at", "updated_at", "current_version_id"}:
                        entry[key] = value
                self._validate_experience(entry)
                entry["revision"] += 1
                entry["updated_at"] = _now()
                version_id = "v%06d-%s" % (entry["revision"], uuid.uuid4().hex)
                metadata = {"id": version_id, "version_id": version_id, "entry_id": entry_id,
                            "revision": entry["revision"], "created_at": entry["updated_at"],
                            "reason": entry["provenance"].get("reason", "")}
                entry["versions"] = copy.deepcopy(previous.get("versions", [])) if previous else []
                entry["versions"].append(metadata)
                entry["current_version_id"] = version_id
                entry_dir = self._entry_directory(entry_id)
                current_path = entry_dir / "current.json"
                version_path = entry_dir / "versions" / (version_id + ".json")
                if entry["type"] == "skill" or (previous and previous["type"] == "skill"):
                    mirror_path = self._skill_mirror_path(entry_id, create=entry["type"] == "skill")
                    mirror_previous = mirror_path.read_bytes() if mirror_path.exists() else None
                # Exclusive creation guarantees an already-written version is never edited.
                with version_path.open("x", encoding="utf-8") as output:
                    version_created = True
                    json.dump(entry, output, ensure_ascii=False, allow_nan=False, indent=2)
                    output.write("\n")
                    output.flush()
                    os.fsync(output.fileno())
                self._library.execute("INSERT INTO versions VALUES(?,?,?,?,?,?)",
                                      (version_id, entry_id, entry["revision"], entry["updated_at"],
                                       metadata["reason"], _json(entry)))
                self._library.execute("INSERT OR REPLACE INTO experiences VALUES(?,?,?)",
                                      (entry_id, entry["updated_at"], _json(entry)))
                self._atomic_json(current_path, entry)
                current_replaced = True
                if entry["type"] == "skill":
                    self._atomic_bytes(mirror_path, entry["content"].encode("utf-8"))
                    mirror_changed = True
                elif mirror_path is not None and mirror_previous is not None:
                    mirror_path.unlink()
                    mirror_changed = True
                self._library.commit()
                return entry
            except Exception:
                self._library.rollback()
                if version_created and version_path is not None and version_path.exists():
                    version_path.unlink()
                if mirror_changed:
                    if mirror_previous is None:
                        mirror_path.unlink(missing_ok=True)
                    else:
                        self._atomic_bytes(mirror_path, mirror_previous)
                if current_replaced and current_path is not None:
                    if previous is None:
                        current_path.unlink(missing_ok=True)
                    else:
                        self._atomic_json(current_path, previous)
                raise

    def experience_versions(self, entry_id):
        _identifier(entry_id)
        with self._library_lock:
            if self.get_experience(entry_id) is None:
                raise KeyError(entry_id)
            rows = self._library.execute(
                "SELECT * FROM versions WHERE entry_id=? ORDER BY revision DESC", (entry_id,)).fetchall()
            return [{"id": row["id"], "version_id": row["id"], "entry_id": row["entry_id"],
                     "revision": row["revision"], "created_at": row["created_at"], "reason": row["reason"],
                     "snapshot": json.loads(row["data_json"])} for row in rows]

    def restore_experience(self, entry_id, version_id):
        _identifier(entry_id)
        _identifier(version_id)
        with self._library_lock:
            if self.get_experience(entry_id) is None:
                raise KeyError(entry_id)
            row = self._library.execute("SELECT * FROM versions WHERE id=? AND entry_id=?",
                                        (version_id, entry_id)).fetchone()
            if row is None:
                raise KeyError(version_id)
            snapshot = json.loads(row["data_json"])
            snapshot["provenance"]["reason"] = "Restored revision %d" % row["revision"]
            snapshot["provenance"]["restored_from"] = version_id
            return self.save_experience(snapshot, entry_id)

    def experience_export(self):
        # Export database snapshots, never arbitrary files or SQLite WAL files.
        with self._library_lock, self._library:
            self._library.execute("BEGIN")
            entries = self._library.execute("SELECT id,data_json FROM experiences ORDER BY id").fetchall()
            versions = self._library.execute("SELECT id,entry_id,data_json FROM versions ORDER BY entry_id,revision").fetchall()
        reusable_files = []
        for row in entries:
            entry_id = _identifier(row["id"])
            entry = json.loads(row["data_json"])
            self._validate_experience(entry)
            if entry["type"] == "skill":
                path = "skills/%s/SKILL.md" % entry_id
            else:
                directory = _TEXT_EXPORT_DIRECTORIES[entry["type"]]
                suffix = ".txt" if entry["type"] == "prompt" else ".md"
                path = "%s/%s%s" % (directory, entry_id, suffix)
            reusable_files.append(({"path": path, "entry_id": entry_id, "type": entry["type"],
                                    "revision": entry["revision"], "version_id": entry["current_version_id"]},
                                   entry["content"]))
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("manifest.json", _json({"schema_version": 1, "exported_at": _now(),
                                                    "entry_count": len(entries), "version_count": len(versions),
                                                    "reusable_files": [item[0] for item in reusable_files]}))
            for row in entries:
                archive.writestr("experiences/%s/current.json" % _identifier(row["id"]), row["data_json"])
            for row in versions:
                archive.writestr("experiences/%s/versions/%s.json" %
                                 (_identifier(row["entry_id"]), _identifier(row["id"])), row["data_json"])
            for metadata, content in reusable_files:
                archive.writestr(metadata["path"], content)
        return output.getvalue()

    def close(self):
        with self._lock, self._library_lock:
            if not self._closed:
                self._db.close()
                self._library.close()
                self._closed = True
