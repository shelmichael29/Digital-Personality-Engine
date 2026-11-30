import sqlite3

import pytest

from dpe.db.connection import insert
from dpe.db.migrate import check, migrate


def test_01_version_and_noop(db, cli):
    assert migrate(db) == {"applied": [], "version": 6}
    assert db.execute("PRAGMA user_version").fetchone()[0] == 6
    db.execute("PRAGMA user_version=7")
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


def test_38_sql_enum_lists_match_models(db):
    import re
    from dpe import models

    fields = {
        ("subject_assets", "kind"): models.AssetKind, ("sources", "source_type"): models.SourceType,
        ("sources", "date_precision"): models.Precision, ("sources", "coverage"): models.Coverage,
        ("sources", "rights_status"): models.Rights, ("sources", "acquisition_method"): models.Acquisition,
        ("documents", "media_format"): models.Media, ("documents", "transcript_method"): models.Method,
        ("speakers", "role"): models.Role, ("segments", "attribution_confidence"): models.Confidence,
        ("principles", "status"): models.Status, ("principles", "review_state"): models.Review,
        ("principle_evidence", "relation"): models.Relation, ("evaluation_cases", "case_kind"): models.CaseKind,
        ("import_runs", "kind"): models.RunKind, ("import_runs", "status"): models.RunStatus,
    }
    fields.update({
        ("sources", "date_basis"): models.DateBasis,
        ("sources", "speaker_basis"): models.SpeakerBasis,
        ("source_urls", "kind"): models.UrlKind,
        ("source_metadata", "completeness"): models.Completeness,
        ("rights_events", "origin"): models.RightsOrigin,
        ("source_tags", "origin"): models.TagOrigin,
        ("subject_settings", "response_mode"): models.ResponseMode,
        ("exchange_tags", "origin"): models.TagOrigin,
    })
    found = {}
    for table, sql in db.execute("SELECT name,sql FROM sqlite_master WHERE type='table'"):
        for col, values in re.findall(r"CHECK\(\s*(\w+)\s+IN\s*\(([^)]+)\)", sql, re.I):
            if "'" in values:
                found[table, col] = set(re.findall(r"'([^']+)'", values))
    expected = {key: {entry.value for entry in enum} for key, enum in fields.items()}
    expected.update({
        ("vault", "vault_kind"): {"public", "family"},
        ("subjects", "subject_kind"): {"public_figure", "personal"},
        ("consent_events", "scope"): {
            "capture", "retention", "transfer", "identification", "persona_use", "cloning", "posthumous",
        },
        ("consent_events", "action"): {"grant", "revoke"},
        ("consent_events", "method"): {"signed_form", "recorded_verbal", "in_app"},
        ("viewers", "role"): {"owner", "executor", "family", "guest"},
        ("media_assets", "state"): {"present", "deleted", "redacted"},
        ("quarantine", "state"): {"open", "confirmed", "reassigned", "discarded"},
    })
    assert found == expected
