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
    ] == ["FINCH", "WREN", "FINCH"]


def test_18_uncertain_label(turns, cli, db, capsys):
    from dpe.ingest.importer import local_import
    local_import(db, turns)
    assert capsys.readouterr().err == "warning: turns.txt: line 4: uncertain speaker FINCH\n"
    assert (
        db.execute(
            "SELECT attribution_confidence FROM segments WHERE ordinal=3"
        ).fetchone()[0]
        == "low"
    )
    assert not cli("search", "mistflower", "--subject", "TEST-001")["segments"]


def test_19_unmapped_line(turns, cli):
    edit(turns, lambda m: m["speakers"].pop("WREN"))
    error = cli("import", turns, code=2)
    assert "line 3" in error and "WREN" in error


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


def test_36_repeated_text_by_speaker_class(turns, cli, db):
    path = turns.with_name("turns.txt")
    edit(turns, lambda m: m["speakers"]["WREN"].update(role="host"))
    path.write_text("WREN: zorblax\nFINCH: zorblax")
    cli("import", turns)
    hit, = cli("search", "zorblax", "--subject", "TEST-001")["segments"]
    assert hit["speaker_role"] == "subject"
    path.write_text("FINCH: zorblax")
    edit(turns, lambda m: m["source"].update(source_key="SECOND"))
    cli("import", turns)
    row = db.execute("SELECT duplicate_of FROM segments ORDER BY id DESC LIMIT 1").fetchone()
    assert row[0] == hit["segment_id"]
    assert len(cli("search", "zorblax", "--subject", "TEST-001")["segments"]) == 1


def test_37_continuation_annotations_and_errors(turns, cli, db):
    path = turns.with_name("turns.txt")
    body = "Yes.\nHere is the thing: it works.\n[crosstalk]"
    path.write_text("FINCH: " + body)
    cli("import", turns)
    assert db.execute("SELECT text FROM segments").fetchone()[0] == body
    for invalid, reason in [("NOTE: example", "unmapped speaker NOTE"),
                            ("[1:2:3] FINCH: example", "timestamp")]:
        path.write_text("FINCH: Yes.\n\n" + invalid)
        error = cli("import", turns, "--update-source", code=2)
        assert "line 3" in error and reason in error
