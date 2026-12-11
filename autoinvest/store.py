"""Immutable observations with local first-seen times and raw response provenance."""
import hashlib
import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))


class Store:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / "autoinvest.sqlite3"
        with self.connect() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY);
            INSERT OR IGNORE INTO schema_version VALUES (1);
            CREATE TABLE IF NOT EXISTS fetches (
                id TEXT PRIMARY KEY, provider TEXT NOT NULL, url TEXT NOT NULL,
                fetched_at TEXT NOT NULL, status INTEGER, sha256 TEXT, raw_path TEXT,
                error TEXT, provider_as_of TEXT, is_mock INTEGER);
            CREATE TABLE IF NOT EXISTS observations (
                id INTEGER PRIMARY KEY, kind TEXT NOT NULL, code TEXT NOT NULL,
                provider TEXT NOT NULL, logical_key TEXT NOT NULL, payload TEXT NOT NULL,
                sha256 TEXT NOT NULL, first_seen_at TEXT NOT NULL,
                raw_id TEXT NOT NULL REFERENCES fetches(id),
                UNIQUE(kind,code,provider,logical_key,sha256));
            CREATE INDEX IF NOT EXISTS obs_lookup ON observations(kind,code,logical_key);
            CREATE TABLE IF NOT EXISTS imports (
                sha256 TEXT PRIMARY KEY, filename TEXT NOT NULL, imported_at TEXT NOT NULL,
                as_of TEXT NOT NULL, raw_path TEXT NOT NULL, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS runs (
                id TEXT PRIMARY KEY, started_at TEXT NOT NULL, finished_at TEXT,
                status TEXT NOT NULL, detail TEXT, schedule_key TEXT UNIQUE);
            CREATE TABLE IF NOT EXISTS user_records (
                id INTEGER PRIMARY KEY, kind TEXT NOT NULL, saved_at TEXT NOT NULL,
                payload TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS user_records_kind ON user_records(kind,id);
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def record_fetch(self, provider, url, body=b"", status=None, error=None, meta=None):
        ident, fetched = uuid.uuid4().hex, now_iso()
        sha = hashlib.sha256(body).hexdigest()
        raw = self.directory / "raw" / sha[:2] / (sha + ".bin")
        raw.parent.mkdir(parents=True, exist_ok=True)
        if not raw.exists():
            with raw.open("xb") as stream:
                stream.write(body)
        with self.connect() as db:
            db.execute("INSERT INTO fetches VALUES (?,?,?,?,?,?,?,?,?,?)", (
                ident, provider, url, fetched, status, sha, str(raw.relative_to(self.directory)), error,
                (meta or {}).get("as_of"), (meta or {}).get("is_mock")))
        return {"id": ident, "fetched_at": fetched, "url": url, "provider": provider}

    def put_many(self, records, raw):
        count = 0
        with self.connect() as db:
            for kind, code, logical_key, payload in records:
                body = canonical(payload)
                result = db.execute("""INSERT OR IGNORE INTO observations
                    (kind,code,provider,logical_key,payload,sha256,first_seen_at,raw_id)
                    VALUES (?,?,?,?,?,?,?,?)""", (kind, code, raw["provider"], logical_key, body,
                    hashlib.sha256(body.encode()).hexdigest(), raw["fetched_at"], raw["id"]))
                count += result.rowcount
        return count

    def observations(self, kind, code=None, cutoff=None):
        params, clauses = [kind], ["o.kind=?"]
        if code:
            clauses.append("o.code=?")
            params.append(code)
        if cutoff:
            # Backfilled/revised data are not allowed before the local observation time.
            dt = datetime.fromisoformat(cutoff)
            if dt.tzinfo is None:
                raise ValueError("cutoff 必须包含时区")
            clauses.append("o.first_seen_at<=?")
            params.append(dt.astimezone(timezone.utc).isoformat())
        with self.connect() as db:
            rows = db.execute("""SELECT * FROM (
                SELECT o.*,f.url AS request_url,
                ROW_NUMBER() OVER (PARTITION BY o.code,o.provider,o.logical_key ORDER BY o.id DESC) AS rn
                FROM observations o JOIN fetches f ON f.id=o.raw_id WHERE """ + " AND ".join(clauses) +
                ") WHERE rn=1 ORDER BY logical_key,id", params).fetchall()
        return [dict(json.loads(r["payload"]), _provider=r["provider"], _first_seen_at=r["first_seen_at"],
                     _raw_id=r["raw_id"], _request_url=r["request_url"], _key=r["logical_key"], _code=r["code"]) for r in rows]

    def latest_import(self):
        with self.connect() as db:
            row = db.execute("SELECT * FROM imports ORDER BY as_of DESC,imported_at DESC LIMIT 1").fetchone()
        return dict(json.loads(row["payload"]), sha256=row["sha256"], imported_at=row["imported_at"]) if row else None

    def recent_runs(self):
        with self.connect() as db:
            return [dict(r) for r in db.execute("SELECT * FROM runs ORDER BY started_at DESC LIMIT 20")]

    def user_records(self, kind, *related_kinds):
        kinds = (kind, *related_kinds)
        placeholders = ','.join('?' for _ in kinds)
        with self.connect() as db:
            return [dict(json.loads(r['payload']), revision=r['id'], saved_at=r['saved_at'])
                    for r in db.execute(f'SELECT * FROM user_records WHERE kind IN ({placeholders}) ORDER BY id', kinds)]

    def save_user_record(self, kind, payload, expected_revision, *, related_kinds=()):
        kinds = (kind, *related_kinds)
        placeholders = ','.join('?' for _ in kinds)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            previous = db.execute(f'SELECT max(id) FROM user_records WHERE kind IN ({placeholders})', kinds).fetchone()[0] or 0
            if previous != expected_revision:
                raise RuntimeError('记录已被更新，请重新打开编辑窗口')
            return db.execute('INSERT INTO user_records(kind,saved_at,payload) VALUES (?,?,?)',
                              (kind, now_iso(), canonical(payload))).lastrowid
