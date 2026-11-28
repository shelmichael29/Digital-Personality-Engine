from conftest import edit


def test_16_turn_times_and_continuation(turns, cli, db):
    cli("import", turns)
    rows = db.execute(
        "SELECT start_ms,end_ms,text FROM segments ORDER BY ordinal"
    ).fetchall()
    assert [tuple(r[:2]) for r in rows] == [(2000, 7000), (7000, 10000), (10000, None)]
    assert rows[0][2].endswith("\nIt signals a pause.")


def test_17_speaker_boundaries(turns, cli, db):
    cli("import", turns)
    assert [
        r[0]
        for r in db.execute(
            "SELECT label FROM segments JOIN speakers ON speakers.id=speaker_id ORDER BY ordinal"
        )
    ] == ["Finch", "Wren", "Finch"]


def test_18_uncertain_label(turns, cli, db, caplog):
    cli("import", turns)
    assert "uncertain speaker Finch" in caplog.text
    assert (
        db.execute(
            "SELECT attribution_confidence FROM segments WHERE ordinal=3"
        ).fetchone()[0]
        == "low"
    )
    assert not cli("search", "mistflower", "--subject", "TEST-001")["segments"]


def test_19_unmapped_line(turns, cli):
    edit(turns, lambda m: m["speakers"].pop("Wren"))
    error = cli("import", turns, code=2)
    assert "line 3" in error and "Wren" in error


def test_20_attribution_guard_excludes_guest(turns, cli):
    cli("import", turns)
    args = ["search", "zyzzogeton", "--subject", "TEST-001"]
    assert cli(*args)["segments"] == []
    assert cli(*args, "--speaker", "any")["segments"][0]["speaker_role"] == "guest"
    assert (
        cli("search", "lanternberry", "--subject", "TEST-001")["segments"][0][
            "speaker_role"
        ]
        == "subject"
    )
