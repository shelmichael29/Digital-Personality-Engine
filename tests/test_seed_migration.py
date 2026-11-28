import json
import shutil
import sqlite3
from contextlib import closing

import pytest

from conftest import SEED, counts
from dpe.db.connection import insert


def test_21_exact_counts(seed):
    assert seed["counts"] == dict(
        subjects=1,
        subject_assets=5,
        sources=13,
        principles=15,
        evaluation_cases=8,
        principle_evidence=21,
        evaluation_case_principles=9,
    )


def test_22_legacy_equivalence(db, seed):
    with closing(
        sqlite3.connect(f"file:{SEED}/knowledge.sqlite?mode=ro", uri=True)
    ) as legacy:
        for old, new in [
            (
                "id,topic,summary,status,caveat FROM principles",
                "principle_key,topic,summary,status,caveat FROM principles",
            ),
            (
                "id,title,url,date,locator FROM sources",
                "source_key,title,url,date_raw,locator_note FROM sources",
            ),
            (
                "principle_id,source_id FROM evidence",
                "principle_key,source_key FROM principle_evidence e "
                "JOIN principles p ON p.id=e.principle_id JOIN sources s ON s.id=e.source_id",
            ),
        ]:
            assert set(legacy.execute("SELECT " + old)) == set(
                map(tuple, db.execute("SELECT " + new))
            )


def test_23_seed_mappings(db, seed):
    expected = {
        "S03": (None, "unknown", "reviewed_excerpt", "interview_transcript"),
        "S07": ("1999", "year", "description_only", "publisher_description"),
        "S09": ("2017", "year", "description_only", "lecture"),
        "S12": (None, "unknown", "reviewed_excerpt", "biography"),
        "S13": (None, "ongoing", "catalog_only", "podcast_feed"),
    }
    for key, values in expected.items():
        row = db.execute(
            "SELECT date_value,date_precision,coverage,source_type FROM sources WHERE source_key=?",
            (key,),
        ).fetchone()
        assert tuple(row) == values
    assert db.execute("SELECT notes FROM sources WHERE source_key='S07'").fetchone()[0] == (
        "Publisher description of audio edition; original publication year; URL is the audio edition"
    )


def test_24_unchanged_seed(db, seed, cli):
    before = counts(db)
    repeat = cli("seed", "import", SEED)
    assert repeat["status"] == "unchanged"
    assert repeat["counts"] == seed["counts"]
    before["import_runs"] += 1
    assert before == counts(db)


def test_25_corrupt_evidence(db, cli, tmp_path):
    copy = tmp_path / "seed"
    shutil.copytree(SEED, copy)
    p = copy / "principles.json"
    rows = json.loads(p.read_text())
    rows[0]["source_ids"].append("S99")
    p.write_text(json.dumps(rows))
    before = counts(db)
    error = cli("seed", "import", copy, "--subject-name", "Synthetic", code=2)
    assert "P01" in error and "S99" in error
    before["import_runs"] += 1
    assert before == counts(db)


def test_26_subject_isolation(sample, seed, cli, db):
    from conftest import edit

    cli("subject", "add", "--id", "TEST-002", "--name", "Second")

    def modify(m):
        m["subject_id"] = "TEST-002"
        m["source"]["source_key"] = "S01"

    edit(sample, modify)
    cli("import", sample)
    pid = insert(
        db,
        "principles",
        subject_id="TEST-002",
        principle_key="P01",
        topic="responsibility",
        summary="Synthetic",
        status="documented",
    )
    src = db.execute("SELECT id FROM sources WHERE subject_id='TEST-002'").fetchone()[0]
    insert(db, "principle_evidence", principle_id=pid, source_id=src)
    with pytest.raises(sqlite3.IntegrityError, match="subject mismatch"):
        insert(db, "principle_evidence", principle_id=pid, source_id=1)
    results = cli("search", "responsibility", "--subject", "TEST-002")["principles"]
    assert [
        (r["subject_id"], r["principle_key"], r["source_keys"]) for r in results
    ] == [("TEST-002", "P01", ["S01"])]
