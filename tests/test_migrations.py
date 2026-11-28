import sqlite3

import pytest

from dpe.db.connection import insert
from dpe.db.migrate import check, migrate


def test_01_version_and_noop(db, cli):
    assert migrate(db) == {"applied": [], "version": 1}
    assert db.execute("PRAGMA user_version").fetchone()[0] == 1
    db.execute("PRAGMA user_version=2")
    assert "newer" in cli("db", "migrate", code=2)


def test_02_missing_document(db, sample, cli):
    cli("import", sample)
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        db.execute("UPDATE segments SET document_id=999")


def test_03_invalid_rights_enum(db, seed):
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        db.execute("UPDATE sources SET rights_status='free'")


def test_04_fts_insert_update_delete(db, sample, cli):
    cli("import", sample)
    insert(
        db,
        "principles",
        subject_id="TEST-001",
        principle_key="P01",
        topic="copper",
        status="documented",
        summary="synthetic",
    )
    for table, field in [("principles", "topic"), ("segments", "text")]:
        fts = table + "_fts"

        def hits(word):
            return db.execute(
                f"SELECT count(*) FROM {fts} WHERE {fts} MATCH ?", (word,)
            ).fetchone()[0]

        assert hits("copper") == 1
        db.execute(f"UPDATE {table} SET {field}='xylophone'")
        assert hits("copper") == 0 and hits("xylophone") > 0
        db.execute(f"DELETE FROM {table}")
        assert hits("xylophone") == 0
    assert check(db)["fts"] == "ok"
