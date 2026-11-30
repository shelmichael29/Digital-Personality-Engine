import importlib.util
import json
import os
import sqlite3
from pathlib import Path

import pytest

from dpe.errors import DPEError
from dpe.recording.package import load_package
from dpe.recording.readers import read_turns
from test_302_vaults import family  # noqa: F401

FIXTURE = Path(__file__).parent / "fixtures/family/builder.py"
spec = importlib.util.spec_from_file_location("family_fixture", FIXTURE)
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


@pytest.fixture
def packages(tmp_path, family):  # noqa: F811
    path, invoke = family
    builder.setup(invoke)
    root = tmp_path / "packages"
    builder.build(root)
    return path, invoke, root


def test_305_validate_closed_manifest_and_hash(packages):
    db_file, invoke, root = packages
    with pytest.raises(DPEError, match="R0006.*sha256"):
        load_package(root / "R0006")
    for changes, error in [
        (lambda m: m.update(extra=True), "unknown key"),
        (lambda m: m["transcript"].update(path="../outside"), "transcript.path"),
        (lambda m: m["audio"][0].update(sample_rate=16000), "WAV metadata"),
        (lambda m: m["audio"][0].update(regions=[dict(start_ms=0, end_ms=1000), dict(start_ms=900, end_ms=1200)]),
         "overlapping"),
        (lambda m: m.update(participants=[builder.WREN]), "unmapped speaker"),
        (lambda m: m.update(participants=[builder.FINCH, dict(builder.FINCH, label="DOVE")]), "multiple subject"),
        (lambda m: m.update(participants=[dict(builder.UNKNOWN, person_key="WREN")]), "person_key"),
        (lambda m: m.pop("utc_uncertainty_ms"), "utc_uncertainty_ms"),
    ]:
        path = root / "R0001"
        original = (path / "recording.json").read_text()
        builder.edit(path, changes)
        with pytest.raises(DPEError, match=error) as caught:
            load_package(path)
        assert "R0001" in str(caught.value) and builder.STORY not in str(caught.value)
        (path / "recording.json").write_text(original)

    builder.edit(path, lambda manifest: manifest["audio"].append(manifest["audio"][0].copy()))
    message = "R0001: audio: multiple audio files per package are not supported until the wearable package format"
    with pytest.raises(DPEError, match=message):
        load_package(path)
    for command in (("validate", path), ("import", path, "--subject", builder.SUBJECT, "--viewer", "OWNER")):
        invoke("recording", *command, code=2)
    with sqlite3.connect(db_file) as db:
        assert db.execute("SELECT count(*) FROM sources").fetchone()[0] == 0
    assert not list((db_file.parent / "media").rglob("*.wav"))


def test_306_capture_required(packages):
    path, invoke, root = packages
    error = invoke("recording", "import", root / "R0005", "--subject", builder.SUBJECT, "--viewer", "OWNER", code=2)
    assert "LARK lacks active capture" in error
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM sources").fetchone()[0] == 0


def test_307_reader_turns(monkeypatch):
    labels = {"FINCH": builder.FINCH, "WREN": builder.WREN}
    variants = {
        "bracket": "[00:00:00] FINCH: The dial moved.\nAcross the tray.\n[00:00:02] WREN: It stopped.",
        "webvtt": "WEBVTT\n\nNOTE Fixture note\n\n00:00.000 --> 00:01.000\n<v FINCH>The dial moved.\n\n"
                  "00:01.000 --> 00:02.000 align:start\nFINCH: Across the tray.\n\n"
                  "00:02.000 --> 00:03.000\n<v WREN>It stopped.",
        "srt": "1\n00:00:00,000 --> 00:00:01,000\nFINCH: The dial moved.\n\n"
               "2\n00:00:01,000 --> 00:00:02,000\nAcross the tray.\n\n"
               "3\n00:00:02,000 --> 00:00:03,000\nWREN: It stopped.",
        "dpe_json": json.dumps({"segments": [
            dict(speaker="FINCH", start_ms=0, end_ms=1000, text="The dial moved.", confidence=.9),
            dict(speaker="FINCH", start_ms=1000, end_ms=2000, text="Across the tray.", confidence=.65,
                 words=[{"w": "Across"}, {"w": "the", "end_ms": 1500}]),
            dict(speaker="WREN", start_ms=2000, end_ms=3000, text="It stopped."),
        ]}),
    }
    from dpe.recording import readers
    calls = []
    segmenter = readers.segment_turns

    def capture(text, turns, limit):
        calls.append((text, turns, limit))
        return segmenter(text, turns, limit)

    monkeypatch.setattr(readers, "segment_turns", capture)
    body, spans = readers.caption_segments(variants["webvtt"], "webvtt", labels, "human", 1200)
    assert list(spans) and calls[0][0] == body
    for kind, raw in variants.items():
        text, turns = read_turns(raw, kind, labels, "human", end_ms=3000)
        assert [(t.label, t.start_ms, t.end_ms, text[t.start:t.end]) for t in turns] == [
            ("FINCH", 0, 2000, "The dial moved.\nAcross the tray."), ("WREN", 2000, 3000, "It stopped."),
        ]
        assert turns[0].asr_confidence == (.65 if kind == "dpe_json" else None)


def test_308_audio_timing(packages):
    path, invoke, root = packages
    package = root / "R0001"
    transcript = package / "transcript.txt"
    original = transcript.read_text()
    transcript.write_text(original.partition("] ")[2])
    with pytest.raises(DPEError, match="every turn needs start and end"):
        load_package(package)
    transcript.write_text(original)
    builder.edit(package, lambda m: m["audio"][0].update(offset_ms=500))
    invoke("recording", "import", package, "--subject", builder.SUBJECT, "--viewer", "OWNER")
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT start_ms,end_ms FROM segments").fetchone() == (500, 4500)


def test_310_import_media_and_idempotency(packages):
    path, invoke, root = packages
    package = root / "R0001"
    audio = (package / "audio/sample.wav").read_bytes()
    args = ("recording", "import", package, "--subject", builder.SUBJECT, "--viewer", "OWNER")
    assert invoke(*args, "--dry-run")["packages"][0]["status"] == "success"
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM import_runs").fetchone()[0] == 0
    assert invoke(*args)["packages"][0]["segments"] == 1
    assert invoke(*args)["packages"][0]["status"] == "unchanged"
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT source_type,rights_status,speaker_basis FROM sources").fetchone() == (
            "personal_recording", "consented_personal", "single_speaker_verified")
        assert db.execute("SELECT count(*) FROM import_runs").fetchone()[0] == 1
        rel, = db.execute("SELECT rel_path FROM media_assets").fetchone()
    assert (path.parent / "media" / rel).read_bytes() == audio == (package / "audio/sample.wav").read_bytes()


def import_example(invoke, root, key):
    return invoke("recording", "import", root / key, "--subject", builder.SUBJECT, "--viewer", "OWNER")


def test_311_labeled_import_and_provenance(packages):
    path, invoke, root = packages
    import_example(invoke, root, "R0002")
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT role,person_id IS NOT NULL FROM speakers ORDER BY id").fetchall() == [
            ("subject", 1), ("host", 1), ("unknown", 0),
        ]
        assert db.execute("SELECT count(*) FROM exchanges").fetchone()[0] == 1
        assert db.execute("SELECT capture_start_utc,utc_uncertainty_ms,clock_source FROM sources").fetchone() == (
            "2025-02-03T12:00:00Z", 100, "phone_network")
    result = invoke("search", "imaginary glass gears", "--subject", builder.SUBJECT, "--viewer", "OWNER")
    assert all(row["speaker_label"] != "UNKNOWN_1" for row in result["segments"])


def test_312_unknown_speakers_are_recording_local(packages):
    path, invoke, root = packages
    for key, words in (("UNKNOWN-A", "A fictional turquoise panel."), ("UNKNOWN-B", "A fictional bronze panel.")):
        builder.package(root, key, "bracket", f"UNKNOWN_1: {words}", [builder.UNKNOWN], audio=False)
        import_example(invoke, root, key)
    with sqlite3.connect(path) as db:
        rows = db.execute("SELECT id,source_id,person_id FROM speakers WHERE label='UNKNOWN_1'").fetchall()
        assert len(rows) == 2 and len({row[1] for row in rows}) == 2 and all(row[2] is None for row in rows)


def test_313_persona_use_controls_existing_evidence(packages):
    _, invoke, root = packages
    command = ("consent", "revoke", "--subject", builder.SUBJECT, "--person", "FINCH", "--scope", "persona_use",
               "--viewer", "OWNER")
    invoke(*command)
    result = import_example(invoke, root, "R0001")
    assert result["packages"][0]["warnings"]
    search = ("search", "luminous moon dial", "--subject", builder.SUBJECT, "--viewer", "OWNER")
    assert not invoke(*search)["segments"]
    invoke("consent", "grant", *command[2:])
    assert invoke(*search)["segments"]


def test_314_quarantine_signals(packages):
    _, invoke, root = packages
    for key in ("R0002", "R0003"):
        import_example(invoke, root, key)
    rows = invoke("quarantine", "list", "--subject", builder.SUBJECT, "--viewer", "OWNER")
    reasons = {reason for row in rows for reason in row["reasons"]}
    assert reasons >= {"uncertain_label", "low_asr_confidence", "crosstalk", "overlapping_speech"}
    found = invoke("search", "cardboard sundial", "--subject", builder.SUBJECT, "--viewer", "OWNER")
    assert not ({r["ref"] for r in rows} & {r["segment_id"] for r in found["segments"]})


def test_315_quarantine_resolution(packages):
    path, invoke, root = packages
    import_example(invoke, root, "R0003")
    invoke("recording", "import", root / "R0002", "--subject", builder.SUBJECT, "--viewer", "OWNER")
    rows = invoke("quarantine", "list", "--subject", builder.SUBJECT, "--viewer", "OWNER")
    for reason, flags in (("low_asr_confidence", ["--confirm"]), ("uncertain_label", ["--speaker", "UNKNOWN_1"]),
                          ("crosstalk", ["--discard"])):
        row = next(row for row in rows if reason in row["reasons"])
        invoke("quarantine", "resolve", row["ref"], "--viewer", "OWNER", "--by", "Fixture Reviewer", *flags)
    assert invoke("search", "cardboard sundial", "--subject", builder.SUBJECT, "--viewer", "OWNER")["segments"]
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM access_log WHERE command='quarantine resolve'").fetchone()[0] == 3
        assert db.execute("SELECT state FROM quarantine WHERE state='discarded'").fetchone()[0] == "discarded"


def test_317_recording_audience_inside_search(packages, tmp_path):
    _, invoke, root = packages
    import_example(invoke, root, "R0004")
    args = ("search", "quartz lantern violet observatory", "--subject", builder.SUBJECT)
    assert not invoke(*args, "--viewer", "MEMBER")["segments"]
    for viewer in ("SPOUSE", "OWNER"):
        assert invoke(*args, "--viewer", viewer)["segments"][0]["source_key"] == "R0004"
    for viewer in ("MEMBER", "SPOUSE"):
        out = tmp_path / viewer
        invoke("export", "--subject", builder.SUBJECT, "--viewer", viewer, "--out", out, "--formats", "json")
        assert ("quartz lantern" in (out / "package.json").read_text()) == (viewer == "SPOUSE")


def test_319_session_viewer_and_audience_changes(packages):
    path, invoke, root = packages
    import_example(invoke, root, "R0004")
    session = path.parent / "sessions" / builder.SUBJECT / "fixture.jsonl"
    args = ("ask", "--subject", builder.SUBJECT, "--session", session)
    result = invoke(*args, "--viewer", "SPOUSE", "What is the documented quartz lantern observatory?")
    assert result["evidence"]
    assert "viewer mismatch" in invoke(*args, "--viewer", "MEMBER", "show sources", code=2)
    invoke("recording", "audience", "R0004", "--subject", builder.SUBJECT, "--viewer", "OWNER")
    result = invoke(*args, "--viewer", "SPOUSE", "show sources")
    assert "no longer available" in result["answer"] and not result["evidence"]
    assert builder.SPOUSE_STORY in session.read_text()


def test_322_clip_uses_original_frames(packages, tmp_path):
    import wave

    _, invoke, root = packages
    package = root / "R0001"
    (package / "transcript.txt").write_text(f"[00:00:01] FINCH: {builder.STORY}\n"
                                           "[00:00:02] FINCH: The synthetic bell rang.")
    import_example(invoke, root, "R0001")
    result = invoke("ask", "--subject", builder.SUBJECT, "--viewer", "OWNER", "--no-log",
                    "What is the documented luminous moon dial?")
    item = next(item for item in result["evidence"] if "luminous moon" in item["text"])
    assert item["media"]["start_ms"] == 1000 and item["media"]["end_ms"] == 2000
    out = tmp_path / "clip.wav"
    invoke("source", "clip", item["ref"], "--out", out, "--viewer", "OWNER", "--pad-ms", 100)
    with wave.open(str(out), "rb") as clipped, wave.open(str(package / "audio/sample.wav"), "rb") as original:
        original.setpos(7200)
        assert clipped.readframes(clipped.getnframes()) == original.readframes(9600)


def personal_run(db_file, invoke, *, systems="prompt_only"):
    with sqlite3.connect(db_file) as db:
        db.execute("""INSERT OR IGNORE INTO evaluation_cases(subject_id,case_key,question,expected_behavior,origin)
                   VALUES(?, 'fixture', 'Where did the fictional lens go?', 'Describe the lens.', 'fixture')""",
                   (builder.SUBJECT,))
    result = invoke("eval", "run", "--subject", builder.SUBJECT, "--set", "smoke", "--viewer", "OWNER",
                    "--provider", "mock", "--systems", systems)
    assert result["responses"] and result["errors"] == 0
    return Path(result["run"])


def test_323_recording_delete_removes_content(packages):
    path, invoke, root = packages
    import_example(invoke, root, "R0001")
    args = ("eval", "run", "--subject", builder.SUBJECT, "--set", "smoke", "--viewer", "OWNER")
    assert "personal evaluation must stay inside the vault" in invoke(*args, "--eval-dir", root / "eval", code=2)
    assert not (root / "eval").exists()
    run = personal_run(path, invoke)
    unaffected = personal_run(path, invoke, systems="generic")
    if os.name == "posix":
        assert (path.parent / "eval").stat().st_mode & 0o777 == 0o700
    deleted = invoke("recording", "delete", "R0001", "--subject", builder.SUBJECT, "--viewer", "OWNER",
                     "--reason", "Fixture deletion")
    assert deleted["tombstone"] == 1
    intent = json.loads((path.parent / "FAM-TEST.ledger.jsonl").read_text().splitlines()[0])
    assert intent["eval_runs"] == [run.relative_to(path.parent).as_posix()]
    assert not run.exists() and unaffected.is_dir()
    run.mkdir()
    assert "deleted evaluation run is present" in invoke("db", "check", code=3)
    run.rmdir()
    with sqlite3.connect(path) as db:
        for table in ("segments", "segments_fts", "sources", "media_assets", "speakers", "documents"):
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0
    assert not list((path.parent / "media").rglob("*.wav"))
    assert builder.STORY not in (path.parent / "FAM-TEST.ledger.jsonl").read_text()
    assert invoke("db", "check")["integrity"] == "ok"


def test_325_backup_and_delete_replay(packages, tmp_path):
    path, invoke, root = packages
    import_example(invoke, root, "R0002")
    run = personal_run(path, invoke).relative_to(path.parent)
    unrelated = personal_run(path, invoke, systems="generic").relative_to(path.parent)
    backup = tmp_path / "backup"
    invoke("vault", "backup", "--viewer", "OWNER", "--out", backup)
    invoke("recording", "delete", "R0002", "--subject", builder.SUBJECT, "--viewer", "OWNER",
           "--reason", "Fixture deletion")
    assert (backup / run / "responses.jsonl").is_file()
    new_db = tmp_path / "restored/vault.sqlite"
    restore = ("vault", "restore", backup, "--db", new_db, "--ledger", path.parent / "FAM-TEST.ledger.jsonl",
               "--viewer", "OWNER")
    assert invoke(*restore)["reapplied"] == [1]
    assert not (new_db.parent / run).exists()
    assert (new_db.parent / unrelated / "responses.jsonl").is_file()
    assert "already exists" in invoke(*restore, code=2)
    assert invoke("db", "check", "--db", new_db)["integrity"] == "ok"
    with sqlite3.connect(new_db) as db:
        assert not db.execute("SELECT 1 FROM sources WHERE source_key='R0002'").fetchone()


def test_341_wearable_region_validation(packages):
    _, _, root = packages
    path = root / "R0001"
    defaults = [dict(start_ms=0, end_ms=1000, boot_id="ONE", mono_start_sample=100, mono_clock_hz=8000),
                dict(start_ms=1000, end_ms=2000, boot_id="ONE", mono_start_sample=8100, mono_clock_hz=8000)]
    for change, reason in (({"mono_start_sample": 99}, "increase"), ({"mono_clock_hz": None}, "mono_clock_hz"),
                           ({"mono_start_sample": 201}, "sample gap")):
        regions = [defaults[0], dict(defaults[1], **change)]
        builder.edit(path, lambda m: m["audio"][0].update(regions=regions))
        with pytest.raises(DPEError, match=reason):
            load_package(path)
    regions = [defaults[0], dict(defaults[1], boot_id="TWO", mono_start_sample=0)]
    builder.edit(path, lambda m: m["audio"][0].update(regions=regions))
    assert [r["mono_start_sample"] for r in load_package(path)[1][0]["regions"]] == [100, 0]


def test_317_audience_gates_exchanges_principles_and_clips(packages, tmp_path):
    path, invoke, root = packages
    builder.edit(root / "R0004", lambda m: m["participants"].append(builder.WREN))
    (root / "R0004/transcript.txt").write_text(
        f"[00:00:00] WREN: Where is the quartz lantern?\n[00:00:01] FINCH: {builder.SPOUSE_STORY}")
    import_example(invoke, root, "R0004")
    with sqlite3.connect(path) as db:
        source, = db.execute("SELECT id FROM sources WHERE source_key='R0004'").fetchone()
        seg, excerpt = db.execute("SELECT id,text FROM segments ORDER BY ordinal DESC LIMIT 1").fetchone()
        principle = db.execute("""INSERT INTO principles(subject_id,principle_key,topic,summary,status)
            VALUES(?,?,?,?,?)""", (builder.SUBJECT, "P1", "quartz lantern", "The fixture principle", "documented")).lastrowid
        db.execute("""INSERT INTO principle_evidence(principle_id,source_id,segment_id,excerpt,relation)
            VALUES(?,?,?,?,?)""", (principle, source, seg, excerpt, "supports"))
        exchange, = db.execute("SELECT id FROM exchanges").fetchone()
    assert "unavailable" in invoke("exchange", "show", exchange, "--viewer", "MEMBER", code=2)
    assert not invoke("evidence", "list", "--subject", builder.SUBJECT, "--viewer", "MEMBER")
    assert "audio no longer available" in invoke("source", "clip", seg, "--viewer", "MEMBER",
                                                 "--out", tmp_path / "denied.wav", code=2)
    for viewer in ("SPOUSE", "OWNER"):
        assert invoke("exchange", "show", exchange, "--viewer", viewer)["source_key"] == "R0004"
        assert invoke("evidence", "list", "--subject", builder.SUBJECT, "--viewer", viewer)
        assert invoke("source", "clip", seg, "--viewer", viewer, "--out", tmp_path / (viewer + ".wav"))["playable"]
