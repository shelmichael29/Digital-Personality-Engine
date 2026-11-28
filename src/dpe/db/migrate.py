import sqlite3
from pathlib import Path

from dpe.errors import DPEError, IntegrityFailure

SCRIPTS = sorted((Path(__file__).parent / "migrations").glob("[0-9]*.sql"))
VERSION = int(SCRIPTS[-1].stem.split("_")[0])


def version(db):
    return db.execute("PRAGMA user_version").fetchone()[0]


def migrate(db):
    db.execute("BEGIN IMMEDIATE")
    applied = []
    try:
        current = version(db)
        if current > VERSION:
            raise DPEError(f"database user_version {current}: newer than supported {VERSION}")
        for path in SCRIPTS:
            number = int(path.stem.split("_")[0])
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
            db.execute("INSERT INTO schema_migrations(version,name) VALUES (?,?)", (number,path.name))
            db.execute(f"PRAGMA user_version={number}")
            applied.append(number)
        db.commit()
    except Exception:
        db.rollback()
        raise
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
        for table in ("principles_fts", "segments_fts"):
            db.execute(f"INSERT INTO {table}({table},rank) VALUES('integrity-check',1)")
    except sqlite3.DatabaseError as exc:
        raise IntegrityFailure(f"database integrity: {exc}") from exc
    return {"schema_version": VERSION, "integrity": "ok", "foreign_keys": "ok", "fts": "ok"}
