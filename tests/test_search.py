from conftest import edit


def test_27_responsibility_ranking(seed, cli):
    p = cli("search", "responsibility", "--subject", "JP-001")["principles"][0]
    assert p["principle_key"] == "P01" and p["source_keys"] == ["S01", "S02", "S03"]


def test_28_stemming(seed, cli):
    assert (
        cli("search", "responsibilities", "--subject", "JP-001")["principles"][0][
            "principle_key"
        ]
        == "P01"
    )


def test_29_hostile_input(seed, cli):
    for query in ['"', "*", "🙂", ""]:
        assert "query" in cli("search", "--subject", "JP-001", "--", query, code=2)
    for query in ["NEAR(", "AND OR", "-x"]:
        assert "principles" in cli("search", "--subject", "JP-001", "--", query)


def test_30_exclude_inference(seed, cli):
    args = ["search", "experiment interpretation", "--subject", "JP-001"]
    rows = cli(*args, "--status", "inference")["principles"]
    assert {p["principle_key"] for p in rows} == {"P14", "P15"}
    assert all(p["status"] == "inference" for p in rows)
    assert not cli(*args, "--status", "inference", "--exclude-inference")["principles"]


def test_31_holdout(turns, cli, db):
    edit(turns, lambda m: m.update(is_holdout=True))
    assert "holdouts are never imported" in cli("import",turns,code=2)
    edit(turns, lambda m: m.update(is_holdout=False))
    cli("import", turns)
    db.execute("INSERT INTO holdouts(subject_id,source_key,reserved_on) VALUES('TEST-001','FIXTURE','2026-01-01')")
    assert not any(cli("search","lanternberry","--subject","TEST-001","--speaker","any").values())
    db.execute("DELETE FROM holdouts")
    db.execute("UPDATE sources SET is_holdout=1")
    for kind in ["all", "principles", "segments"]:
        for speaker in ["any", "subject"]:
            result = cli(
                "search",
                "lanternberry",
                "--subject",
                "TEST-001",
                "--kind",
                kind,
                "--speaker",
                speaker,
            )
            assert not any(result.values())


def test_32_json_provenance(seed, turns, cli):
    fields = set(
        "source_key title source_type date_value date_raw coverage rights_status locator".split()
    )
    base = {"subject_id", "kind", "snippet", "score"}
    p = cli("search", "responsibility", "--subject", "JP-001")["principles"][0]
    assert base | {"principle_key", "status", "caveat", "source_keys"} <= p.keys()
    assert all(fields <= s.keys() for s in p["sources"])
    cli("import", turns)
    g = cli("search", "lanternberry", "--subject", "TEST-001")["segments"][0]
    assert (
        fields | base | {"segment_id", "speaker_role", "attribution_confidence"}
        <= g.keys()
    )


def test_35_default_attribution_for_legacy_documents(sample, cli, db):
    cli("import", sample)
    for kind in ("book", "book_excerpt", "article", "biography", "research_paper", "other",
                 "interview_transcript", "lecture", "podcast_episode", "video"):
        db.execute("UPDATE sources SET source_type=?", (kind,))
        args = ("search", "copper", "--subject", "TEST-001")
        assert cli(*args, "--speaker", "any")["segments"]
        assert bool(cli(*args)["segments"]) == (kind in (
            "book", "book_excerpt", "article", "biography", "research_paper", "other"))
