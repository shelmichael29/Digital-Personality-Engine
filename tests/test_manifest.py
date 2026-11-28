from conftest import edit


def test_08_rights_gate(sample, cli, db):
    for status in ["unknown", "metadata_only"]:
        edit(sample, lambda m: m["source"].update(rights_status=status))
        assert "rights_status" in cli("import", sample, code=2)
    assert db.execute("SELECT count(*) FROM sources").fetchone()[0] == 0


def test_09_path_traversal(sample, cli):
    for path in ["../x.txt", str(sample.resolve())]:
        edit(sample, lambda m: m["files"][0].update(path=path))
        assert "files.path" in cli("import", sample, code=2)


def test_10_utf8_and_bom(sample, cli):
    p = sample.with_name("notebook.md")
    p.write_bytes(b"abc" + bytes([255]))
    error = cli("import", sample, code=2)
    assert p.name in error and "byte 3" in error
    p.write_bytes("hello".encode("utf-8-sig"))
    assert cli("import", sample)["counts"]["documents"] == 1


def test_11_unknown_key(sample, cli):
    edit(sample, lambda m: m.update(surprise=1))
    assert "unknown key surprise" in cli("import", sample, code=2)


def test_34_spoken_source_requires_transcript(sample, cli):
    for kind in ("interview_transcript", "podcast_episode", "lecture", "video"):
        for fmt in ("text", "markdown"):
            edit(sample, lambda m: m["source"].update(source_type=kind))
            edit(sample, lambda m: m["files"][0].update(format=fmt))
            assert f"files.format: spoken source_type {kind} requires format transcript" in cli(
                "import", sample, code=2)


def test_39_exactly_one_subject(turns, cli):
    for role in ("guest", "subject"):
        edit(turns, lambda m: [v.update(role=role) for v in m["speakers"].values()])
        assert "exactly one subject" in cli("import", turns, code=2)


def test_40_null_date(sample, cli, db):
    edit(sample, lambda m: m["source"].update(date_value=None))
    cli("import", sample)
    assert tuple(db.execute("SELECT date_value,date_precision FROM sources").fetchone()) == (None, "unknown")
