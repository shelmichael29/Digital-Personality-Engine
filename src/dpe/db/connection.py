import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from dpe.errors import DPEError
from dpe.ingest.fingerprint import holdout_overlap, signature3, similar
from dpe.db.migrate import legacy_url


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def connect(path):
    db = sqlite3.connect(path, isolation_level=None)
    db.create_function("dpe_normalize_url", 1, legacy_url, deterministic=True)
    db.create_function("dpe_passage_signature", 1, lambda body: signature3(body or "")[0], deterministic=True)
    db.create_function("dpe_overlap", 4, holdout_overlap, deterministic=True)
    db.create_function("dpe_similar", 2, similar, deterministic=True)
    db.row_factory = sqlite3.Row
    try:
        db.execute("CREATE VIRTUAL TABLE temp.fts_probe USING fts5(x)")
        db.execute("DROP TABLE temp.fts_probe")
    except sqlite3.OperationalError as exc:
        db.close()
        raise DPEError("SQLite: FTS5 support required") from exc
    db.execute("PRAGMA foreign_keys=ON")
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
    return dict(row)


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
