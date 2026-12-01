import json
import sqlite3

from test_302_vaults import family  # noqa: F401
from test_305_recording_packages import builder, import_example, packages  # noqa: F401


def test_342_v1_asset_limit_and_offsets(packages):  # noqa: F811
    path, invoke, root = packages
    package = root / "R0001"
    builder.edit(package, lambda m: m["audio"][0].update(offset_ms=1200))
    import_example(invoke, root, "R0001")
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT min(start_ms) FROM segments").fetchone()[0] == 1200
    builder.edit(package, lambda m: m["audio"].append(dict(m["audio"][0])))
    refused = invoke("recording", "import", package, "--subject", builder.SUBJECT, "--viewer", "OWNER", code=2)
    assert "multiple audio files per package are not supported until the wearable package format" in refused


def v2_package(root):
    package = root / "R0001"
    manifest = json.loads((package / "recording.json").read_text())
    first = manifest["audio"][0]
    manifest.update(package_version=2)
    import wave
    import hashlib
    second = package / "audio/second.wav"
    with wave.open(str(second), "wb") as wav:
        wav.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        wav.writeframes(b"\x23\x01" * 32000)
    manifest["audio"].append(dict(first, path="audio/second.wav", offset_ms=first["duration_ms"] + 2000,
                                  sha256=hashlib.sha256(second.read_bytes()).hexdigest()))
    manifest["transcript"].update(path="transcript.json", format="dpe_json")
    (package / "recording.json").write_text(json.dumps(manifest))
    transcript = {"segments": [dict(start_ms=0, end_ms=1000, speaker="FINCH", text="The fictional bell rang.", asset=0),
                                dict(start_ms=first["duration_ms"] + 2100, end_ms=first["duration_ms"] + 3100,
                                     speaker="FINCH", text="The fictional brass dial stopped.", asset=1)]}
    (package / "transcript.json").write_text(json.dumps(transcript))
    return package, manifest, transcript


def test_343_v2_asset_mapping(packages):  # noqa: F811
    path, invoke, root = packages
    package, _, transcript = v2_package(root)
    import_example(invoke, root, "R0001")
    with sqlite3.connect(path) as db:
        rows = db.execute("SELECT g.start_ms,a.offset_ms FROM segments g JOIN media_assets a ON a.id=g.media_asset_id ORDER BY g.ordinal").fetchall()
        assert rows == [(0, 0), (transcript["segments"][1]["start_ms"], transcript["segments"][1]["start_ms"] - 100)]
    import wave
    with sqlite3.connect(path) as db:
        ref = db.execute("SELECT id FROM segments ORDER BY ordinal DESC LIMIT 1").fetchone()[0]
    output = root / "second-clip.wav"
    invoke("source", "clip", ref, "--out", output, "--pad-ms", 0, "--viewer", "OWNER")
    with wave.open(str(output), "rb") as clip, wave.open(str(package / "audio/second.wav"), "rb") as original:
        original.setpos(800)
        assert clip.readframes(clip.getnframes()) == original.readframes(8000)
    transcript["segments"][1]["asset"] = 0
    (package / "transcript.json").write_text(json.dumps(transcript))
    assert "disagrees" in invoke("recording", "import", package, "--subject", builder.SUBJECT, "--viewer", "OWNER", code=2)


def test_344_gaps_and_overlaps_refused(packages):  # noqa: F811
    path, invoke, root = packages
    package, manifest, transcript = v2_package(root)
    transcript["segments"][1].update(start_ms=manifest["audio"][0]["duration_ms"] + 100,
                                      end_ms=manifest["audio"][0]["duration_ms"] + 200)
    (package / "transcript.json").write_text(json.dumps(transcript))
    args = ("recording", "import", package, "--subject", builder.SUBJECT, "--viewer", "OWNER")
    assert "ambiguous asset mapping" in invoke(*args, code=2)
    builder.edit(package, lambda m: m["audio"][1].update(offset_ms=100))
    assert "overlap" in invoke(*args, code=2)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM sources").fetchone()[0] == 0


def test_345_audio_only_validation_and_import(packages):  # noqa: F811
    _, invoke, root = packages
    package = root / "R0001"
    builder.edit(package, lambda m: m.update(transcript=None))
    assert invoke("recording", "validate", package)["packages"][0]["status"] == "needs_transcription"
    assert "transcribe this package first: dpe recording transcribe" in invoke(
        "recording", "import", package, "--subject", builder.SUBJECT, "--viewer", "OWNER", code=2)


def audio_only_mock(root):
    import hashlib
    package = root / "R0001"
    builder.edit(package, lambda m: m.update(transcript=None))
    audio = package / "audio/sample.wav"
    result = dict(audio_sha256=hashlib.sha256(audio.read_bytes()).hexdigest(), language="en", duration_ms=4000,
                  speakers=["SPEAKER_00"], segments=[dict(start_ms=0, end_ms=2000, text="The fictional dial turned.",
                  words=[dict(text="The fictional dial turned.", start_ms=0, end_ms=2000, p=.9, speaker="SPEAKER_00")])])
    audio.with_name(audio.name + ".mock_asr.json").write_text(json.dumps(result))
    return package


def test_353_staging_private_files(packages):  # noqa: F811
    import os
    from pathlib import Path
    path, invoke, root = packages
    package = audio_only_mock(root)
    result = invoke("recording", "transcribe", package, "--subject", builder.SUBJECT, "--viewer", "OWNER", "--engine", "mock")
    staged = Path(result["packages"][0]["staged"])
    assert staged == path.parent / "staging" / builder.SUBJECT / "R0001"
    assert {p.name for p in staged.iterdir()} == {"recording.json", "transcript.json", "staging.json"}
    for operation, extra in (("list", ()), ("show", ("R0001",))):
        assert "owner or executor required" in invoke(
            "recording", "staging", operation, *extra, "--subject", builder.SUBJECT, "--viewer", "MEMBER", code=2)
    leftover = staged.parent / "interrupted-temp"
    leftover.mkdir()
    assert len(invoke("recording", "staging", "list", "--subject", builder.SUBJECT, "--viewer", "OWNER")["staged"]) == 1
    assert "fictional dial" not in json.dumps(result)
    if os.name == "posix":
        assert staged.stat().st_mode & 0o777 == 0o700
        assert all(p.stat().st_mode & 0o777 == 0o600 for p in staged.iterdir())


def test_355_explicit_mapping_and_import(packages):  # noqa: F811
    from pathlib import Path
    path, invoke, root = packages
    package = audio_only_mock(root)
    result = invoke("recording", "transcribe", package, "--subject", builder.SUBJECT, "--viewer", "OWNER", "--engine", "mock")
    staged = Path(result["packages"][0]["staged"])
    args = ("recording", "assign-speakers", "R0001", "--subject", builder.SUBJECT, "--viewer", "OWNER")
    assert "undeclared" in invoke(*args, "--map", "UNKNOWN_1=UNDECLARED", code=2)
    invoke(*args, "--single-speaker")
    invoke("recording", "import", staged, "--subject", builder.SUBJECT, "--viewer", "OWNER")
    assert not staged.exists()
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT engine_name FROM transcription_runs").fetchone()[0] == "mock"
        assert db.execute("SELECT count(*) FROM segment_words").fetchone()[0] == 1


def test_354_consent_and_admin_before_audio_reads(packages, monkeypatch):  # noqa: F811
    from pathlib import Path
    _, invoke, root = packages
    package = audio_only_mock(root)
    args = ("recording", "transcribe", package, "--subject", builder.SUBJECT, "--engine", "mock")
    assert "owner or executor required" in invoke(*args, "--viewer", "MEMBER", code=2)
    invoke("consent", "revoke", "--subject", builder.SUBJECT, "--person", "FINCH", "--scope", "capture", "--viewer", "OWNER")
    original = Path.open
    def guarded(path, *args, **kwargs):
        assert path.suffix != ".wav", "audio was opened before consent"
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, "open", guarded)
    assert "FINCH lacks active capture" in invoke(*args, "--viewer", "OWNER", code=2)


def test_358_handwritten_words_and_engine_provenance(packages):  # noqa: F811
    path, invoke, root = packages
    builder.edit(root / "R0003", lambda m: m["transcript"].update(method="asr", engine=dict(name="fixture", version="1")))
    import_example(invoke, root, "R0003")
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM transcription_runs").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM segment_words").fetchone()[0] > 0


def test_359_asr_deletion_cascades(packages, tmp_path):  # noqa: F811
    from pathlib import Path
    path, invoke, root = packages
    package = audio_only_mock(root)
    run = invoke("recording", "transcribe", package, "--subject", builder.SUBJECT, "--viewer", "OWNER", "--engine", "mock")
    staged = Path(run["packages"][0]["staged"])
    invoke("recording", "assign-speakers", "R0001", "--subject", builder.SUBJECT, "--viewer", "OWNER", "--single-speaker")
    invoke("recording", "import", staged, "--subject", builder.SUBJECT, "--viewer", "OWNER")
    backup = tmp_path / "backup"
    invoke("vault", "backup", "--out", backup, "--viewer", "OWNER")
    invoke("recording", "delete", "R0001", "--subject", builder.SUBJECT, "--reason", "Synthetic deletion", "--viewer", "OWNER")
    restored = tmp_path / "restored/vault.sqlite"
    invoke("vault", "restore", backup, "--db", restored, "--ledger", path.parent / "FAM-TEST.ledger.jsonl", "--viewer", "OWNER")
    for database in (path, restored):
        with sqlite3.connect(database) as db:
            for table in ("segment_words", "transcription_runs"):
                assert db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0
        assert invoke("db", "check", "--db", database)["integrity"] == "ok"


def test_360_staged_retention_deletion(packages, tmp_path):  # noqa: F811
    from pathlib import Path
    path, invoke, root = packages
    package = audio_only_mock(root)
    run = invoke("recording", "transcribe", package, "--subject", builder.SUBJECT, "--viewer", "OWNER", "--engine", "mock")
    staged = Path(run["packages"][0]["staged"])
    backup = tmp_path / "backup"
    invoke("vault", "backup", "--out", backup, "--viewer", "OWNER")
    assert not (backup / "staging").exists()
    invoke("consent", "revoke", "--person", "FINCH", "--scope", "retention", "--subject", builder.SUBJECT, "--viewer", "OWNER")
    assert not staged.exists()
    record = json.loads((path.parent / "FAM-TEST.ledger.jsonl").read_text().splitlines()[0])
    assert staged.relative_to(path.parent).as_posix() in record["staging"]
    staged.mkdir()
    assert "deleted staged package is present" in invoke("db", "check", code=3)


def test_356_unmapped_import_never_subject_evidence(packages):  # noqa: F811
    from pathlib import Path
    path, invoke, root = packages
    package = audio_only_mock(root)
    run = invoke("recording", "transcribe", package, "--subject", builder.SUBJECT, "--viewer", "OWNER", "--engine", "mock")
    staged = Path(run["packages"][0]["staged"])
    invoke("recording", "import", staged, "--subject", builder.SUBJECT, "--viewer", "OWNER", "--keep-staged")
    assert staged.exists()
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT is_subject,person_id FROM speakers").fetchone() == (0, None)


def test_357_v2_transcribe_keeps_asset_local_labels(packages):  # noqa: F811
    from pathlib import Path
    path, invoke, root = packages
    package = audio_only_mock(root)
    builder.edit(package, lambda m: m.update(package_version=2, audio=[m["audio"][0], dict(m["audio"][0], offset_ms=6000)]))
    run = invoke("recording", "transcribe", package, "--subject", builder.SUBJECT, "--viewer", "OWNER", "--engine", "mock")
    result = run["packages"][0]
    assert result["labels"] == ["UNKNOWN_1", "UNKNOWN_2"]
    staged = Path(result["staged"])
    invoke("recording", "assign-speakers", "R0001", "--subject", builder.SUBJECT, "--viewer", "OWNER",
           "--map", "UNKNOWN_1=FINCH", "--map", "UNKNOWN_2=FINCH", "--merge")
    invoke("recording", "import", staged, "--subject", builder.SUBJECT, "--viewer", "OWNER")
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(DISTINCT media_asset_id) FROM segments").fetchone()[0] == 2
        assert db.execute("SELECT start_ms FROM segments ORDER BY ordinal").fetchall() == [(0,), (6000,)]


def test_361_external_preflight_before_audio(packages, monkeypatch):  # noqa: F811
    from pathlib import Path
    from dpe.asr.registry import REGISTRY
    from dpe.asr.mock import MockTranscriber
    path, invoke, root = packages
    package = audio_only_mock(root)
    class External(MockTranscriber):
        name = "fake_external"
        external = True
    monkeypatch.setitem(REGISTRY, "mock", External)
    args = ("recording", "transcribe", package, "--subject", builder.SUBJECT, "--viewer", "OWNER", "--engine", "mock")
    original = Path.open
    def guarded(path, *a, **kw):
        assert path.suffix != ".wav", "external gate opened audio"
        return original(path, *a, **kw)
    monkeypatch.setattr(Path, "open", guarded)
    assert "not allow-listed" in invoke(*args, code=2)
    with sqlite3.connect(path) as db:
        db.execute("UPDATE vault SET external_asr_allowed=?", (json.dumps(["fake_external"]),))
    assert "transfer consent required for external transcription: FINCH" in invoke(*args, code=2)
    builder.edit(package, lambda m: m["participants"].append(builder.UNKNOWN))
    assert "unknown speakers can't be sent" in invoke(*args, code=2)


def test_362_external_extra_speaker_incident(packages, monkeypatch):  # noqa: F811
    from dpe.asr.registry import REGISTRY
    from dpe.asr.mock import MockTranscriber
    from dpe.asr.interface import TranscriptResult
    path, invoke, root = packages
    package = audio_only_mock(root)
    class External(MockTranscriber):
        name = "fake_external"
        external = True
        def transcribe(self, *a, **kw):
            return TranscriptResult("en", 4000, [], ["A", "B"])
    monkeypatch.setitem(REGISTRY, "mock", External)
    with sqlite3.connect(path) as db:
        db.execute("UPDATE vault SET external_asr_allowed=?", (json.dumps(["fake_external"]),))
    invoke("consent", "grant", "--subject", builder.SUBJECT, "--person", "FINCH", "--scope", "transfer", "--viewer", "OWNER")
    error = invoke("recording", "transcribe", package, "--subject", builder.SUBJECT, "--viewer", "OWNER", "--engine", "mock", code=2)
    assert "external result has undeclared speakers; rerun with a local engine" in error
    assert not (path.parent / "staging" / builder.SUBJECT / "R0001").exists()
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT command FROM access_log WHERE command='asr_speaker_count_incident'").fetchone()


def test_364_bench_vault_boundary_and_deletion(packages, monkeypatch):  # noqa: F811
    path, invoke, root = packages
    package = audio_only_mock(root)
    builder.edit(package, lambda m: m.update(transcript=dict(path="reference.json", format="dpe_json", method="human")))
    (package / "reference.json").write_text(json.dumps({"segments": [dict(start_ms=0, end_ms=2000, speaker="FINCH", text="The fictional dial turned.")]}))
    args = ("asr", "bench", "--engine", "mock", "--ref", package, "--viewer", "OWNER")
    public = path.parent / "public.sqlite"
    invoke("db", "migrate", "--db", public)
    outside = root / "outside-family-vault"
    from pathlib import Path
    original_open = Path.open
    def guarded_audio(path, *args, **kwargs):
        assert path.suffix != ".wav", "family audio read through public bench"
        return original_open(path, *args, **kwargs)
    with monkeypatch.context() as patcher:
        patcher.setattr(Path, "open", guarded_audio)
        assert "personal recordings must be benchmarked inside their family vault (--db VAULT)" in invoke(
            *args, "--db", public, "--hyp-out", outside, code=2)
    assert not outside.exists()
    assert "inside the vault" in invoke(*args, "--hyp-out", root / "reports", code=2)
    output = path.parent / "eval/asr/fixture"
    report = invoke(*args, "--hyp-out", output)
    assert report["recordings"][0]["wer"]["wer"] == 0
    assert report["overlap_scored"] and report["collar_ms"] == 250
    assert (output / "report.md").is_file()
    invoke("consent", "revoke", "--subject", builder.SUBJECT, "--person", "FINCH", "--scope", "retention", "--viewer", "OWNER")
    assert not output.exists()


def test_365_public_utility_opens_no_database(packages, monkeypatch, tmp_path):  # noqa: F811
    from dpe.cli import main
    _, _, root = packages
    audio_only_mock(root)
    audio = root / "R0001/audio/sample.wav"
    output = tmp_path / "fixture.vtt"
    def forbidden(*args, **kwargs):
        raise AssertionError("public transcription opened a database")
    monkeypatch.setattr(sqlite3, "connect", forbidden)
    assert main(["asr", "transcribe-file", str(audio), "--out", str(output), "--engine", "mock"]) == 0
    assert "<v UNKNOWN_1>" in output.read_text()
    assert json.loads(output.with_name(output.name + ".engine.json").read_text())["name"] == "mock"
