from conftest import counts, edit


def test_05_valid_text(sample, cli):
    edit(sample, lambda m: m["files"][0].update(format="text"))
    assert cli("import", sample)["counts"] == {
        "sources": 1,
        "documents": 1,
        "segments": 2,
    }


def test_12_idempotent(sample, cli, db):
    cli("import", sample)
    before = counts(db)
    assert cli("import", sample)["status"] == "unchanged"
    before["import_runs"] += 1
    assert counts(db) == before


def test_13_partial_rollback(sample, cli, db):
    edit(sample, lambda m: m["files"].append(dict(m["files"][0], path="missing.txt")))
    before = counts(db)
    assert "missing.txt" in cli("import", sample, code=2)
    before["import_runs"] += 1
    assert counts(db) == before
    assert db.execute("SELECT status FROM import_runs").fetchone()[0] == "failed"


def test_14_dry_run_all_tables(sample, cli, db):
    before = counts(db)
    result = cli("import", sample, "--dry-run")
    assert result["dry_run"] is True and result["counts"]["segments"] == 2
    assert counts(db) == before


def test_15_duplicate_excluded(sample, cli, db):
    cli("import", sample)
    edit(sample, lambda m: m["source"].update(source_key="COPY"))
    cli("import", sample)
    assert list(
        map(
            tuple,
            db.execute(
                "SELECT id,duplicate_of FROM segments WHERE duplicate_of IS NOT NULL"
            ),
        )
    ) == [(3, 1), (4, 2)]
    assert len(cli("search", "copper", "--subject", "TEST-001")["segments"]) == 1
