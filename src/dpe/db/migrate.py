import json
import sqlite3

from dpe.db.anchors import count_document
from pathlib import Path

from dpe.errors import DPEError, IntegrityFailure

from dpe.ingest.fingerprint import signature3
from dpe.urls import normalize_url

SCRIPTS = sorted((Path(__file__).parent / "migrations").glob("[0-9]*.sql"))
VERSION = int(SCRIPTS[-1].stem.split("_")[0])


def version(db):
    return db.execute("PRAGMA user_version").fetchone()[0]


def legacy_url(value):
    # V1 accepted arbitrary URL strings. Preserve the original field even if
    # no normalized HTTP identity can be calculated during the upgrade.
    try:
        return normalize_url(value)
    except ValueError:
        return None


def migrate(db):
    db.create_function("dpe_legacy_url", 1, legacy_url, deterministic=True)
    # SQLite requires FK enforcement off while replacing a referenced parent table.
    db.execute("PRAGMA foreign_keys=OFF")
    db.execute("BEGIN IMMEDIATE")
    applied = []
    try:
        current = version(db)
        if current > VERSION:
            raise DPEError(f"database user_version {current}: newer than supported {VERSION}")
        for path in SCRIPTS:
            number = int(path.stem.split("_")[0])
            # Round-one preview databases already recorded 0005. Apply only the
            # missing additive columns from its revised, still-unreleased script.
            if number == current == 5:
                for line in path.read_text(encoding="utf8").splitlines():
                    if line.startswith("ALTER TABLE "):
                        _, _, table, _, _, column, *_ = line.split()
                        names = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
                        if column not in names:
                            db.execute(line)
            if number <= current:
                continue
            sql = ""
            for line in path.read_text(encoding="utf8").splitlines(True):
                sql += line
                if sqlite3.complete_statement(sql):
                    db.execute(sql)
                    sql = ""
            if sql.strip():
                raise ValueError(f"{path.name}: incomplete SQL")
            if number == 3:
                for (doc,) in db.execute("SELECT id FROM documents ORDER BY id"):
                    rows = db.execute("SELECT text FROM segments WHERE document_id=? ORDER BY ordinal", (doc,))
                    fingerprint, count = signature3(" ".join(r[0] for r in rows))
                    db.execute("UPDATE documents SET minhash3=?,shingles3=? WHERE id=?", (fingerprint,count,doc))
            if number == 4:
                for doc,sid,old,held in db.execute("""SELECT d.id,s.subject_id,d.minhash3,s.is_holdout
                        OR EXISTS(SELECT 1 FROM holdouts h WHERE h.subject_id=s.subject_id AND h.source_key=s.source_key)
                        FROM documents d JOIN sources s ON s.id=d.source_id"""):
                    if not old or '"positions"' not in old:
                        rows = db.execute("SELECT text FROM segments WHERE document_id=? ORDER BY ordinal",(doc,))
                        fresh, count = signature3(" ".join(r[0] for r in rows))
                        if fresh and old:
                            data, previous = json.loads(fresh),json.loads(old)
                            data["sketch"] = previous["sketch"] if isinstance(previous,dict) else previous
                            fresh = json.dumps(data,separators=(",",":"))
                        db.execute("UPDATE documents SET minhash3=?,shingles3=coalesce(shingles3,?) WHERE id=?",
                                   (fresh,count,doc))
                        old = fresh
                    if not held:
                        count_document(db,sid,old)
            db.execute("INSERT INTO schema_migrations(version,name) VALUES (?,?)", (number,path.name))
            db.execute(f"PRAGMA user_version={number}")
            applied.append(number)
        if db.execute("PRAGMA foreign_key_check").fetchone():
            raise IntegrityFailure("migration: foreign key check failed")
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.execute("PRAGMA foreign_keys=ON")
    return {"applied": applied, "version": VERSION}


def check(db):
    try:
        if version(db) != VERSION or [r[0] for r in db.execute(
                "SELECT version FROM schema_migrations ORDER BY version")] != list(range(1, VERSION+1)):
            raise IntegrityFailure("database: schema version mismatch")
        for pragma, expected in [("integrity_check", ["ok"]), ("foreign_key_check", [])]:
            rows = [r[0] for r in db.execute(f"PRAGMA {pragma}")]
            if rows != expected:
                raise IntegrityFailure(f"database {pragma}: {rows}")
        for table in ("principles_fts", "segments_fts", "exchanges_fts"):
            db.execute(f"INSERT INTO {table}({table},rank) VALUES('integrity-check',1)")
    except sqlite3.DatabaseError as exc:
        raise IntegrityFailure(f"database integrity: {exc}") from exc
    return {"schema_version": VERSION, "integrity": "ok", "foreign_keys": "ok", "fts": "ok"}
