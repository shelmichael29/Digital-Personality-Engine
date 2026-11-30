import importlib

import pytest

from dpe.db.connection import connect
from dpe.errors import DPEError
from dpe.runtime.context import build_pack, external_pack
from dpe.runtime.session import Session


def test_91_upgrade(tmp_path, monkeypatch):
    migration = importlib.import_module("dpe.db.migrate")
    db = connect(tmp_path / "old.db")
    try:
        with monkeypatch.context() as patch:
            patch.setattr(migration, "SCRIPTS", migration.SCRIPTS[:4])
            migration.migrate(db)
        db.execute("INSERT INTO subjects(id,slug,display_name) VALUES ('T','t','Synthetic')")
        original_subjects = "SELECT id, display_name, slug, description, created_at FROM subjects ORDER BY id"
        before = [tuple(row) for row in db.execute(original_subjects)]
        # Reproduce the released-version-5 preview repair before upgrading to schema 6.
        with monkeypatch.context() as patch:
            patch.setattr(migration, "SCRIPTS", migration.SCRIPTS[:5])
            migration.migrate(db)
            assert db.execute("SELECT response_mode FROM subject_settings").fetchone()[0] == "third_person"
            db.execute("ALTER TABLE subject_settings DROP COLUMN query_expansions_json")
            db.execute("ALTER TABLE evaluation_cases DROP COLUMN expected_class")
            migration.migrate(db)
            assert db.execute("SELECT query_expansions_json FROM subject_settings").fetchone()[0] == "{}"
            assert not db.execute("SELECT expected_class FROM evaluation_cases").fetchall()
        migration.migrate(db)
        assert [tuple(row) for row in db.execute(original_subjects)] == before
        assert [row[0] for row in db.execute("SELECT subject_kind FROM subjects")] == ["public_figure"] * len(before)
        assert db.execute("SELECT response_mode FROM subject_settings").fetchone()[0] == "third_person"
        migration.migrate(db)
        assert db.execute("SELECT count(*) FROM schema_migrations").fetchone()[0] == 6
        db.execute("PRAGMA user_version=7")
        with pytest.raises(DPEError, match="newer"):
            migration.migrate(db)
    finally:
        db.close()


def test_92_settings(cli, db, seed):
    args = ["--subject", "JP-001"]
    assert cli("subject", "settings", *args)["response_mode"] == "first_person"
    cli("subject", "set", *args, "--mode", "third_person", "--disclosure", "Demo",
        "--ban", "echo", "--ban", "again", "--advice-note", "Ask a professional.",
        "--corpus-end", "2020")
    cli("subject", "set", *args, "--unban", "echo")
    settings = cli("subject", "settings", *args)
    assert settings["banned_phrases"] == ["again"] and settings["disclosure_text"] == "Demo"
    assert settings["response_mode"] == "third_person" and settings["corpus_end_override"] == "2020"


def test_99_guarded_pack(db, cli, sample):
    cli("import", sample)
    def pack():
        return build_pack(db, "TEST-001", "copper")
    original = pack()
    assert original and original == pack() and len(original) <= 3
    assert sum(len(i["text"]) for i in original) <= 9000
    for sql in ["UPDATE segments SET attribution_confidence='low'",
                "UPDATE documents SET duplicate_of=id", "UPDATE sources SET rights_status='unknown'",
                "UPDATE sources SET authored_by_subject=0"]:
        db.execute("SAVEPOINT policy")
        db.execute(sql)
        assert not pack()
        db.execute("ROLLBACK TO policy")
        db.execute("RELEASE policy")


def test_100_external_policy(db, cli, sample, monkeypatch):
    cli("import", sample)
    pack = build_pack(db, "TEST-001", "copper")
    assert pack and pack[0]["text"]
    monkeypatch.setenv("DPE_PROVIDER_RIGHTS", "public_domain")
    assert all(not i["text"] for i in external_pack(pack))
    class Capture:
        name = "openai_compatible"
        model = "synthetic"

        def generate(self, system, messages, max_tokens, temperature):
            assert pack[0]["text"] not in str(messages)
            return '{"answer":"A synthetic reply.","inferred":true,"evidence_ids":["E1"],"quotes":[]}'

    session = Session(db, "TEST-001", log=False)
    session.provider = Capture()
    assert not session.turn("What do you think about copper?")["fallback_used"]


def test_120_empty_expansions(db, sample, monkeypatch):
    queries = []

    def capture(db, query, sid, **kwargs):
        queries.append(query)
        return {"segments": []}

    monkeypatch.setattr("dpe.runtime.context.search", capture)
    build_pack(db, "TEST-001", "Routines, copper and scripture?")
    assert queries == ["routines copper scripture"]
