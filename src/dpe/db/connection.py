import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from dpe.errors import DPEError
from dpe.db.anchors import overlap
from dpe.ingest.fingerprint import similar
from dpe.db.migrate import legacy_url


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def connect(path, *, _cli=False, readonly=False):
    if readonly:
        db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, isolation_level=None)
    else:
        db = sqlite3.connect(path, isolation_level=None)
    db.create_function("dpe_normalize_url", 1, legacy_url, deterministic=True)
    db.create_function("dpe_overlap", 5, lambda *args: overlap(db,*args))
    db.create_function("dpe_similar", 2, similar, deterministic=True)
    db.create_function("dpe_viewer", 0, lambda: None)
    db.create_function("dpe_external", 0, lambda: 0)
    db.create_function("dpe_log_redact", 0, lambda: 0)
    db.row_factory = sqlite3.Row
    try:
        db.execute("CREATE VIRTUAL TABLE temp.fts_probe USING fts5(x)")
        db.execute("DROP TABLE temp.fts_probe")
    except sqlite3.OperationalError as exc:
        db.close()
        raise DPEError("SQLite: FTS5 support required") from exc
    db.execute("PRAGMA foreign_keys=ON")
    if not _cli and db.execute("SELECT 1 FROM sqlite_master WHERE name='vault'").fetchone():
        if db.execute("SELECT 1 FROM vault WHERE vault_kind='family' AND access_mode='local_only'").fetchone():
            db.close()
            raise DPEError("family vault access is restricted to the trusted local CLI")
    if not readonly:
        db.execute("PRAGMA journal_mode=WAL")
    return db


def insert(db, table, **values):
    # Identifiers come only from engine constants or validated manifest fields.
    columns = ", ".join(values)
    marks = ", ".join("?" for _ in values)
    return db.execute(f"INSERT INTO {table} ({columns}) VALUES ({marks})",
                      tuple(values.values())).lastrowid


def subject(db, key):
    row = db.execute("SELECT * FROM subjects WHERE id=?", (key,)).fetchone()
    if row is None:
        raise DPEError(f"subject_id {key}: subject not found")
    value = dict(row)
    if value.get("subject_kind") == "public_figure":
        value.pop("subject_kind")
    return value


@contextmanager
def import_run(db, kind, path, dry=False):
    started = now()
    result = {"status": "success", "counts": {}, "input_sha256": None}
    db.execute("BEGIN IMMEDIATE")
    try:
        run = insert(db, "import_runs", kind=kind, input_name=path.name,
                     started_at=started, status="success")
        yield run, result
        db.execute("""UPDATE import_runs SET status=?,counts_json=?,finished_at=?,
                   input_sha256=? WHERE id=?""", (result["status"], json.dumps(result["counts"]),
                                                  now(), result["input_sha256"], run))
        db.execute("ROLLBACK" if dry else "COMMIT")
    except Exception as exc:
        db.rollback()
        if not dry:
            insert(db, "import_runs", kind=kind, input_name=path.name, started_at=started,
                   input_sha256=result["input_sha256"], finished_at=now(), status="failed",
                   counts_json="{}", message=str(exc).replace(str(path.parent) + "/", ""))
        raise


def advance_recording_id(db, name, ident):
    db.execute("""INSERT INTO recording_ids(name,last_id) VALUES(?,?)
        ON CONFLICT(name) DO UPDATE SET last_id=max(last_id,excluded.last_id)""", (name, ident))


def recording_id(db, table):
    row = db.execute("SELECT last_id FROM recording_ids WHERE name=?", (table,)).fetchone()
    ident = 1 + max(row[0] if row else 0, db.execute(f"SELECT coalesce(max(id),0) FROM {table}").fetchone()[0])
    advance_recording_id(db, table, ident)
    return ident
