from conftest import SEED


def test_33_cli_end_to_end(cli, db, sample):
    assert cli("db", "migrate")["version"] == 3
    assert cli("subject", "add", "--id", "EXTRA", "--name", "Example")["id"] == "EXTRA"
    assert len(cli("subject", "list")) == 2
    assert cli("subject", "show", "EXTRA")["slug"] == "extra"
    assert cli("seed", "import", SEED)["status"] == "success"
    assert cli("import", sample)["counts"]["documents"] == 1
    assert cli("source", "list", "--subject", "TEST-001")[0]["source_key"] == "FIXTURE"
    assert (
        cli("source", "show", "--subject", "TEST-001", "FIXTURE")["title"]
        == "Synthetic field notebook"
    )
    assert cli("stats", "--subject", "TEST-001")["counts"]["segments"] == 2
    assert cli("search", "copper", "--subject", "TEST-001")["segments"]
    assert "--subject" in cli("stats", code=2)
    assert "subject not found" in cli("stats", "--subject", "MISSING", code=2)
    assert cli("db", "check")["integrity"] == "ok"
    db.execute("DELETE FROM schema_migrations")
    assert "schema version" in cli("db", "check", code=3)
