"""SQLite checkpoint store with optimistic concurrency and portable backups."""
import base64
import hashlib
import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

MAX_ATTACHMENT = 8 * 1024 * 1024
MAX_PAYLOAD = 24 * 1024 * 1024
MAX_BACKUP = 128 * 1024 * 1024

class ConflictError(RuntimeError):
    """The expected revision is stale or the restore target is not empty."""

class IntegrityError(RuntimeError):
    """A checkpoint or backup failed integrity validation."""

def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")

def _sha(data):
    return hashlib.sha256(data).hexdigest()

def _name(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", value):
        raise ValueError("Use a nonempty identifier with letters, digits, '.', '_' or '-'.")
    return value

def _payload(state, attachments):
    if not isinstance(state, dict):
        raise ValueError("state must be a JSON object")
    files = {}
    total = 0
    for name, content in (attachments or {}).items():
        _name(name)
        if not isinstance(content, bytes) or len(content) > MAX_ATTACHMENT:
            raise ValueError("attachments must be bytes, at most 8 MiB each")
        total += len(content)
        if total > 16 * 1024 * 1024:
            raise ValueError("attachments exceed 16 MiB total")
        files[name] = {"sha256": _sha(content), "base64": base64.b64encode(content).decode("ascii")}
    data = _canonical({"state": state, "attachments": files})
    if len(data) > MAX_PAYLOAD:
        raise ValueError("checkpoint exceeds 24 MiB")
    return data

def _check_payload(data):
    if not isinstance(data, dict) or set(data) != {"state", "attachments"} or not isinstance(data["attachments"], dict):
        raise ValueError("invalid checkpoint payload")
    decoded = {}
    for name, file in data["attachments"].items():
        content = base64.b64decode(file["base64"], validate=True)
        if _sha(content) != file["sha256"]:
            raise ValueError("attachment hash mismatch")
        decoded[name] = content
    if _canonical(data) != _payload(data["state"], decoded):
        raise ValueError("noncanonical checkpoint payload")

def _digest(project, revision, created_at, previous, payload):
    return _sha(_canonical({"project": project, "revision": revision, "created_at": created_at,
                            "previous": previous, "payload": payload}))

class Memory:
    """One connection per instance. Share the database, not the instance, across threads."""
    def __init__(self, path):
        self._db = sqlite3.connect(path, isolation_level=None, timeout=10)
        self._db.row_factory = sqlite3.Row
        self._db.execute("""CREATE TABLE IF NOT EXISTS checkpoints (
            project TEXT NOT NULL, revision INTEGER NOT NULL, created_at TEXT NOT NULL,
            previous TEXT, payload TEXT NOT NULL, digest TEXT NOT NULL,
            PRIMARY KEY(project, revision))""")

    def close(self):
        self._db.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    @contextmanager
    def _transaction(self, write=False):
        self._db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        try:
            yield
            self._db.execute("COMMIT")
        except BaseException:
            if self._db.in_transaction:
                self._db.execute("ROLLBACK")
            raise

    @staticmethod
    def _record(row):
        if row is None:
            return None
        record = dict(row)
        record["payload"] = json.loads(record["payload"])
        return record

    def _rows(self, project=None):
        if project is None:
            rows = self._db.execute("SELECT * FROM checkpoints ORDER BY project, revision")
        else:
            rows = self._db.execute("SELECT * FROM checkpoints WHERE project=? ORDER BY revision", (_name(project),))
        return [self._record(row) for row in rows]

    @staticmethod
    def _verify(records):
        heads = {}
        try:
            for r in records:
                if set(r) != {"project", "revision", "created_at", "previous", "payload", "digest"}:
                    raise ValueError("unknown record fields")
                project = _name(r["project"])
                revision, previous = heads.get(project, (0, None))
                if type(r["revision"]) is not int or r["revision"] != revision + 1 or r["previous"] != previous:
                    raise ValueError("broken revision chain")
                if not isinstance(r["created_at"], str):
                    raise ValueError("invalid timestamp")
                _check_payload(r["payload"])
                expected = _digest(project, r["revision"], r["created_at"], previous, r["payload"])
                if r["digest"] != expected:
                    raise ValueError("record checksum mismatch")
                heads[project] = (r["revision"], expected)
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
            raise IntegrityError(str(exc)) from exc

    def history(self, project):
        records = self._rows(project)
        self._verify(records)
        return records

    def latest(self, project):
        records = self.history(project)
        return records[-1] if records else None

    def checkpoint(self, project, state, *, expected_revision, attachments=None):
        project = _name(project)
        if type(expected_revision) is not int or expected_revision < 0:
            raise ValueError("expected_revision must be a nonnegative integer")
        payload = json.loads(_payload(state, attachments))
        with self._transaction(write=True):
            head = self.latest(project)
            rev = head["revision"] if head else 0
            if expected_revision != rev:
                raise ConflictError(f"expected revision {expected_revision}; current revision {rev}")
            previous = head["digest"] if head else None
            created_at = datetime.now(timezone.utc).isoformat()
            record = dict(project=project, revision=rev+1, created_at=created_at, previous=previous,
                          payload=payload, digest=_digest(project, rev+1, created_at, previous, payload))
            self._insert(record)
        return record

    def _insert(self, r):
        self._db.execute("INSERT INTO checkpoints VALUES (?, ?, ?, ?, ?, ?)",
                         (r["project"], r["revision"], r["created_at"], r["previous"],
                          _canonical(r["payload"]).decode("utf-8"), r["digest"]))

    def verify(self):
        records = self._rows()
        self._verify(records)
        return len(records)

    def attachment(self, project, revision, name):
        _name(name)
        for record in self.history(project):
            if record["revision"] == revision:
                return base64.b64decode(record["payload"]["attachments"][name]["base64"], validate=True)
        raise KeyError(revision)

    def export(self):
        records = self._rows()
        self._verify(records)
        body = {"format": "aios-memory-v1", "records": records}
        data = _canonical({"body": body, "sha256": _sha(_canonical(body))})
        if len(data) > MAX_BACKUP:
            raise ValueError("backup exceeds 128 MiB")
        return data

    def restore(self, data):
        """Verify and import a backup into an empty store only, atomically."""
        if not isinstance(data, bytes) or len(data) > MAX_BACKUP:
            raise ValueError("invalid backup size")
        try:
            envelope = json.loads(data)
            body = envelope["body"]
            if set(envelope) != {"body", "sha256"} or set(body) != {"format", "records"}:
                raise ValueError("invalid backup envelope")
            if body["format"] != "aios-memory-v1" or envelope["sha256"] != _sha(_canonical(body)):
                raise ValueError("backup version or checksum mismatch")
            records = body["records"]
            if not isinstance(records, list):
                raise ValueError("invalid records")
            self._verify(records)
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise IntegrityError(str(exc)) from exc
        with self._transaction(write=True):
            if self._db.execute("SELECT 1 FROM checkpoints LIMIT 1").fetchone():
                raise ConflictError("restore requires an empty database")
            for r in records:
                self._insert(r)
        return len(records)
