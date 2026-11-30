import ast
import json
import sqlite3
import subprocess
from pathlib import Path

import pytest

from dpe.errors import DPEError
from dpe.runtime import session as runtime
from dpe.runtime.providers import MockProvider, provider_external
from dpe.vault import ledger
from test_302_vaults import family  # noqa: F401
from test_305_recording_packages import builder, import_example, packages, personal_run  # noqa: F401

SID = builder.SUBJECT


def test_304_subject_identity_and_public_admin(packages, cli, db):  # noqa: F811
    _, invoke, root = packages
    assert "UNIQUE" in invoke("person", "add", "--subject", SID, "--key", "ROBIN", "--name", "Synthetic",
                              "--is-subject", "--viewer", "OWNER", code=2)
    for action in (("person", "list", "--subject", SID), ("consent", "list", "--subject", SID), ("viewer", "list")):
        assert "family vault required" in cli(*action, code=2)
    dbpath, _, _ = packages
    with sqlite3.connect(dbpath) as family_db:
        family_db.execute("DROP TRIGGER last_owner_delete")
        family_db.execute("DELETE FROM viewers WHERE viewer_key='OWNER'")
    err = invoke("recording", "import", root / "R0001", "--subject", SID, "--viewer", "EXECUTOR", code=2)
    assert "requires an owner" in err


def test_309_public_caption_import(sample, cli, db):
    manifest = json.loads(sample.read_text())
    manifest["speakers"] = {"FINCH": {"role": "subject", "display_name": "Fixture Finch"}}
    manifest["source"]["source_type"] = "lecture"
    for kind, text in (
        ("webvtt", "WEBVTT\n\n00:00.000 --> 00:01.000\n<v FINCH>Turquoise metronome."),
        ("srt", "1\n00:00:00,000 --> 00:00:01,000\nFINCH: Vermilion telescope."),
    ):
        manifest["source"]["source_key"] = kind
        manifest["files"] = [dict(path=kind + ".txt", format=kind, transcript_method="human")]
        (sample.parent / (kind + ".txt")).write_text(text)
        sample.write_text(json.dumps(manifest))
        cli("import", sample)
    assert [row[0] for row in db.execute("SELECT media_format FROM documents ORDER BY id")] == [
        "transcript", "transcript",
    ]
    assert cli("search", "metronome", "--subject", manifest["subject_id"])["segments"]


def test_316_family_reads_require_viewer(packages, tmp_path, monkeypatch):  # noqa: F811
    _, invoke, root = packages
    monkeypatch.delenv("DPE_VIEWER", raising=False)
    pairs = [
        ("search", "fictional", "--subject", SID), ("evidence", "list", "--subject", SID),
        ("exchange", "show", "1"), ("ask", "--subject", SID, "What happened?"),
        ("chat", "--subject", SID), ("export", "--subject", SID, "--out", tmp_path / "export"),
        ("smoke", "--subject", SID), ("eval", "run", "--subject", SID, "--set", "smoke"),
        ("eval", "holdout", "build", "--subject", SID, "--set", "dev", "--register", root / "register.csv",
         "--holdout-dir", root, "--split", "dev"), ("quarantine", "list", "--subject", SID),
        ("source", "clip", "1", "--out", tmp_path / "clip.wav"),
    ]
    for args in pairs:
        assert "viewer required for personal subject" in invoke(*args, code=2)


def test_318_provider_only_receives_sql_visible_evidence(packages, monkeypatch):  # noqa: F811
    _, invoke, root = packages
    import_example(invoke, root, "R0001")
    import_example(invoke, root, "R0004")
    calls = []
    original = MockProvider.generate

    def capture(self, system, messages, max_tokens, temperature):
        calls.append(json.loads(messages[-1]["content"])["evidence"])
        return original(self, system, messages, max_tokens, temperature)

    monkeypatch.setattr(MockProvider, "generate", capture)
    for viewer in ("MEMBER", "SPOUSE"):
        invoke("ask", "--subject", SID, "--viewer", viewer, "--no-log", "Tell me about the quartz lantern.")
    assert calls[0] == []
    assert calls[1] and {row["source_key"] for row in calls[1]} == {"R0004"}


def test_320_export_visible_media_opt_in(packages, tmp_path):  # noqa: F811
    _, invoke, root = packages
    import_example(invoke, root, "R0004")
    args = ("export", "--subject", SID, "--formats", "json")
    assert "viewer required" in invoke(*args, "--out", tmp_path / "missing", code=2)
    for label, viewer, media in (("only-text", "SPOUSE", False), ("with-media", "SPOUSE", True),
                                 ("filtered", "MEMBER", True)):
        out = tmp_path / label
        result = invoke(*args, "--out", out, "--viewer", viewer, *(["--include-media"] if media else []))
        assert result["viewer"] == viewer
        assert bool(list(out.rglob("*.wav"))) == (media and viewer == "SPOUSE")
        assert ("quartz lantern" in (out / "package.json").read_text()) == (viewer == "SPOUSE")


def test_324_retention_revocation_preserves_others(packages):  # noqa: F811
    path, invoke, root = packages
    import_example(invoke, root, "R0002")
    with sqlite3.connect(path) as db:
        clip, = db.execute("SELECT g.id FROM segments g JOIN speakers v ON g.speaker_id=v.id"
                           " WHERE v.is_subject=1 ORDER BY g.id LIMIT 1").fetchone()
    run = personal_run(path, invoke)
    result = invoke("consent", "revoke", "--subject", SID, "--person", "WREN", "--scope", "retention",
                    "--viewer", "OWNER")
    assert result["tombstone"] == 1
    intent = json.loads((path.parent / "FAM-TEST.ledger.jsonl").read_text().splitlines()[0])
    assert intent["eval_runs"] == [run.relative_to(path.parent).as_posix()]
    assert not run.exists()
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM segments").fetchone()[0] == 3
        assert db.execute("SELECT state FROM media_assets").fetchone()[0] == "redacted"
        assert not db.execute("SELECT 1 FROM segments WHERE text LIKE 'Where did%'").fetchone()
    assert "audio no longer available" in invoke("source", "clip", clip, "--viewer", "OWNER",
                                                 "--out", root / "absent.wav", code=2)
    assert not list((path.parent / "media").rglob("*.wav"))


def test_326_ledger_disagreement_and_reintroduced_recording(packages):  # noqa: F811
    path, invoke, root = packages
    import_example(invoke, root, "R0001")
    with sqlite3.connect(path) as db:
        fields = [r[1] for r in db.execute("PRAGMA table_info(sources)")]
        original = db.execute("SELECT * FROM sources").fetchone()
    invoke("recording", "delete", "R0001", "--subject", SID, "--viewer", "OWNER", "--reason", "Fixture")
    with sqlite3.connect(path) as db:
        db.execute(f"INSERT INTO sources({','.join(fields)}) VALUES({','.join('?' for _ in fields)})", original)
    assert "deleted recording is present" in invoke("db", "check", code=3)
    with sqlite3.connect(path) as db:
        db.execute("DELETE FROM sources")
        db.execute("UPDATE deletion_ledger SET sha256='modified'")
    assert "heads disagree" in invoke("db", "check", code=3)


def test_327_subject_agnostic_and_stdlib():
    repo = Path(__file__).resolve().parents[1]
    grep = subprocess.run(["git", "grep", "-nE", "JP-001|Peterson|routines|scripture", "--", "src/dpe"],
                          cwd=repo, capture_output=True)
    assert grep.returncode == 1, grep.stdout
    import tomllib
    assert tomllib.loads((repo / "pyproject.toml").read_text())["project"]["dependencies"] == []


def test_328_admin_requires_explicit_authorized_viewer(packages, monkeypatch):  # noqa: F811
    path, invoke, root = packages
    monkeypatch.setenv("DPE_VIEWER", "OWNER")
    args = [
        ("consent", "grant", "--subject", SID, "--person", "FINCH", "--scope", "transfer"),
        ("consent", "revoke", "--subject", SID, "--person", "FINCH", "--scope", "retention"),
        ("person", "add", "--subject", SID, "--key", "HAWK", "--name", "Synthetic"),
        ("person", "delete", "WREN", "--subject", SID, "--reason", "Fixture"),
        ("viewer", "add", "--key", "SECOND", "--name", "Fixture", "--role", "owner"), ("group", "add", "--key", "X"),
        ("recording", "import", root / "R0001", "--subject", SID),
        ("recording", "delete", "R0004", "--subject", SID, "--reason", "Fixture"),
        ("recording", "audience", "R0004", "--subject", SID),
        ("quarantine", "resolve", "1", "--by", "Fixture", "--discard"),
        ("vault", "backup", "--out", root / "backup"), ("vault", "repair"),
    ]
    with sqlite3.connect(path) as db:
        before = list(db.iterdump())
        for command in args:
            for flag in ([], ["--viewer", "MEMBER"], ["--viewer", "GUEST"]):
                assert "owner or executor required" in invoke(*command, *flag, code=2)
        assert list(db.iterdump()) == before
        with pytest.raises(sqlite3.IntegrityError, match="last owner"):
            db.execute("UPDATE viewers SET role='guest' WHERE viewer_key='OWNER'")


def test_329_context_constructor_is_cli_only():
    src = Path(__file__).resolve().parents[1] / "src/dpe"
    for path in src.rglob("*.py"):
        tree = ast.parse(path.read_text())
        allowed = {child.lineno for node in ast.walk(tree)
                   if isinstance(node, ast.FunctionDef) and node.name == "cli_access"
                   for child in ast.walk(node) if hasattr(child, "lineno")} if path == src / "cli.py" else set()
        assert all(node.lineno in allowed for node in ast.walk(tree)
                   if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "AccessContext")


def test_330_audit_history_and_deleted_refs(packages):  # noqa: F811
    path, invoke, root = packages
    import_example(invoke, root, "R0001")
    invoke("search", "luminous moon", "--subject", SID, "--viewer", "OWNER")
    assert "owner required" in invoke("vault", "access-log", "--viewer", "MEMBER", code=2)
    before = invoke("vault", "access-log", "--viewer", "OWNER")
    assert any(row["command"] == "recording import" and "R0001" in row["refs"] for row in before)
    assert any(row["command"] == "search" and row["refs"] == "[1]" for row in before)
    assert builder.STORY not in json.dumps(before)
    with sqlite3.connect(path) as db:
        with pytest.raises(sqlite3.DatabaseError):
            db.execute("DELETE FROM access_log")
    invoke("recording", "delete", "R0001", "--subject", SID, "--viewer", "OWNER", "--reason", "Fixture")
    after = invoke("vault", "access-log", "--viewer", "OWNER")
    assert all("R0001" not in row["refs"] for row in after)
    assert any(row["command"] == "search" and "tombstone:1" in row["refs"] for row in after)


def saved_turn(setup, *, viewer="SPOUSE"):
    path, invoke, root = setup
    import_example(invoke, root, "R0004")
    session = path.parent / "sessions" / SID / "fixture.jsonl"
    result = invoke("ask", "--subject", SID, "--session", session, "--viewer", viewer, "Tell me about the quartz lantern.")
    assert result["evidence"]
    return path, invoke, session


def test_331_history_and_session_export_recheck_permission(packages, monkeypatch):  # noqa: F811
    _, invoke, session = saved_turn(packages)
    invoke("recording", "audience", "R0004", "--subject", SID, "--viewer", "OWNER")
    captured = []
    original = MockProvider.generate

    def intercept(self, system, messages, max_tokens, temperature):
        captured.extend(messages)
        return original(self, system, messages, max_tokens, temperature)

    monkeypatch.setattr(MockProvider, "generate", intercept)
    invoke("ask", "--subject", SID, "--viewer", "SPOUSE", "--session", session, "Imagine a paper boat.")
    assert "earlier answer withheld" in json.dumps(captured) and builder.SPOUSE_STORY not in json.dumps(captured)
    exported = invoke("session", "export", session, "--subject", SID, "--viewer", "SPOUSE")
    assert "earlier answer withheld" in json.dumps(exported) and builder.SPOUSE_STORY not in json.dumps(exported)
    assert builder.SPOUSE_STORY in session.read_text()


@pytest.mark.parametrize("revoke", [False, True])
def test_332_redaction_survives_restore(packages, tmp_path, revoke):  # noqa: F811
    path, invoke, session = saved_turn(packages)
    backup = tmp_path / "snapshot"
    invoke("vault", "backup", "--viewer", "OWNER", "--out", backup)
    if revoke:
        invoke("consent", "revoke", "--subject", SID, "--person", "FINCH", "--scope", "retention", "--viewer", "OWNER")
    else:
        invoke("recording", "delete", "R0004", "--subject", SID, "--reason", "Fixture", "--viewer", "OWNER")
    ledger_file = path.parent / "FAM-TEST.ledger.jsonl"
    assert session.relative_to(path.parent).as_posix() in ledger_file.read_text()
    destination = tmp_path / "restored/vault.sqlite"
    invoke("vault", "restore", backup, "--db", destination, "--ledger", ledger_file, "--viewer", "OWNER")
    for file in (session, destination.parent / session.relative_to(path.parent)):
        assert "[redacted: 1]" in file.read_text() and builder.SPOUSE_STORY not in file.read_text()


def test_333_session_permissions_and_path(packages, tmp_path):  # noqa: F811
    _, invoke, session = saved_turn(packages)
    import os
    if os.name == "posix":
        assert session.stat().st_mode & 0o777 == 0o600 and session.parent.stat().st_mode & 0o777 == 0o700
    assert not (tmp_path / "data/sessions").exists()
    err = invoke("ask", "--subject", SID, "--viewer", "SPOUSE", "--session", tmp_path / "other.jsonl",
                 "Tell me about the lantern.", code=2)
    assert "vault sessions directory" in err


@pytest.mark.parametrize("committed", [False, True])
def test_334_pending_deletion_repair(packages, monkeypatch, committed):  # noqa: F811
    path, invoke, root = packages
    import_example(invoke, root, "R0001")
    real = ledger.apply_database

    def interrupted(db, record):
        if committed:
            real(db, record)
        raise DPEError("fixture interruption")

    with monkeypatch.context() as patch:
        patch.setattr(ledger, "apply_database", interrupted)
        assert "fixture interruption" in invoke("recording", "delete", "R0001", "--subject", SID,
                                                "--viewer", "OWNER", "--reason", "Fixture", code=2)
    assert "vault repair" in invoke("db", "check", code=3)
    assert "vault repair" in invoke("recording", "import", root / "R0003", "--subject", SID, "--viewer", "OWNER", code=2)
    assert invoke("vault", "repair", "--viewer", "OWNER")["repaired"] == [1]
    assert invoke("vault", "repair", "--viewer", "OWNER")["repaired"] == []
    assert invoke("db", "check")["integrity"] == "ok"
    assert not list((path.parent / "media").rglob("*.wav"))
    with sqlite3.connect(path) as db:
        assert not db.execute("SELECT 1 FROM segments").fetchone()


def test_335_shared_audio_deletion_and_voice_redaction(packages):  # noqa: F811
    path, invoke, root = packages
    import_example(invoke, root, "R0001")
    for key, body in (("SHARED-A", "The fictional usher hung a brass lantern."),
                      ("SHARED-B", "The fictional almanac charted twenty comets.")):
        builder.package(root, key, "bracket", f"[00:00:00] FINCH: {body}", [builder.FINCH])
        import_example(invoke, root, key)
    invoke("recording", "delete", "R0001", "--subject", SID, "--viewer", "OWNER", "--reason", "Fixture")
    assert len(list((path.parent / "media").rglob("*.wav"))) == 1
    with sqlite3.connect(path) as db:
        refs = [row[0] for row in db.execute("SELECT id FROM segments ORDER BY id")]
    assert len(refs) == 2
    invoke("consent", "revoke", "--person", "FINCH", "--scope", "retention", "--viewer", "OWNER", "--subject", SID)
    assert not list((path.parent / "media").rglob("*.wav"))
    for ref in refs:
        invoke("source", "clip", ref, "--viewer", "OWNER", "--out", root / "redacted.wav", code=2)
    assert not (root / "redacted.wav").exists()
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT DISTINCT state FROM media_assets").fetchall() == [("redacted",)]


def test_336_restore_override_and_ledger_validation(packages, tmp_path):  # noqa: F811
    path, invoke, root = packages
    import_example(invoke, root, "R0001")
    backup = tmp_path / "backup"
    invoke("vault", "backup", "--out", backup, "--viewer", "OWNER")
    invoke("recording", "delete", "R0001", "--subject", SID, "--viewer", "OWNER", "--reason", "Fixture")
    dest = tmp_path / "restored/vault.sqlite"
    args = ("vault", "restore", backup, "--db", dest, "--viewer", "OWNER")
    assert "--ledger" in invoke(*args, code=2)
    corrupt = tmp_path / "corrupt.jsonl"
    corrupt.write_text((path.parent / "FAM-TEST.ledger.jsonl").read_text().replace('"seq":1', '"seq":2'))
    assert "invalid chain" in invoke(*args, "--ledger", corrupt, code=3)
    result = invoke(*args, "--without-current-ledger", "Fixture ledger unavailable")
    assert "may have been undone" in result["warning"]
    assert result["warning"] == invoke("vault", "show", "--db", dest, "--viewer", "OWNER")["warning"]
    assert "restore without current ledger" in json.dumps(invoke("vault", "access-log", "--db", dest, "--viewer", "OWNER"))


def test_337_chain_gap_link_and_truncated_head(packages):  # noqa: F811
    path, invoke, root = packages
    for key in ("R0001", "R0003"):
        import_example(invoke, root, key)
        invoke("recording", "delete", key, "--subject", SID, "--viewer", "OWNER", "--reason", "Fixture")
    location = path.parent / "FAM-TEST.ledger.jsonl"
    original = location.read_text()
    lines = original.splitlines(keepends=True)
    for changed in (original.replace('"seq":2', '"seq":3'), original.replace('"prev_sha256":null', '"prev_sha256":"bad"'),
                    "".join(lines[:2])):
        location.write_text(changed)
        assert "deletion ledger" in invoke("db", "check", code=3)
    location.write_text(original)
    assert invoke("db", "check")["integrity"] == "ok"


class OfflineExternal(MockProvider):
    name = "openai_compatible"
    model = "fixture"
    external = True

    def __init__(self, calls):
        super().__init__()
        self.captured = calls

    def generate(self, system, messages, max_tokens, temperature):
        self.captured.append(messages.copy())
        return super().generate(system, messages, max_tokens, temperature)


def grant_transfer(invoke, person):
    invoke("consent", "grant", "--subject", SID, "--person", person, "--scope", "transfer", "--viewer", "OWNER")


def test_338_external_pack_gates_every_exchange_speaker(packages, monkeypatch):  # noqa: F811
    _, invoke, root = packages
    import_example(invoke, root, "R0002")
    grant_transfer(invoke, "FINCH")
    local, external = [], []
    base = MockProvider.generate

    def capture(self, system, messages, max_tokens, temperature):
        if self.name == "mock":
            local.append(messages.copy())
        return base(self, system, messages, max_tokens, temperature)

    monkeypatch.setattr(MockProvider, "generate", capture)
    monkeypatch.setattr(runtime, "select_provider", lambda name: OfflineExternal(external) if name != "mock" else MockProvider())
    args = ("ask", "--subject", SID, "--viewer", "MEMBER", "--no-log", "Tell me about the stargazer lens.")
    invoke(*args, "--provider", "mock")
    invoke(*args, "--provider", "openai_compatible")
    local_pack = json.loads(local[0][-1]["content"])["evidence"]
    external_pack = json.loads(external[0][-1]["content"])["evidence"]
    assert any(item["kind"] == "exchange" for item in local_pack)
    assert external_pack and all(item["kind"] == "segment" for item in external_pack)
    assert "glass gears" not in json.dumps(external_pack)


def test_339_transfer_preflight_and_history_revocation(packages, monkeypatch):  # noqa: F811
    path, invoke, root = packages
    import_example(invoke, root, "R0002")
    calls = []
    monkeypatch.setattr(runtime, "select_provider", lambda *a: OfflineExternal(calls))
    for action in ("ask", "chat"):
        question = ("Tell me about the lens.",) if action == "ask" else ()
        assert "transfer consent required" in invoke(action, "--subject", SID, "--viewer", "MEMBER",
                                                      "--provider", "openai_compatible", *question, code=2)
    for system in ("generic", "prompt_only", "dpe"):
        assert "transfer consent required" in invoke("eval", "run", "--subject", SID, "--set", "smoke",
                                                      "--eval-dir", root / "eval", "--systems", system,
                                                      "--provider", "openai_compatible", "--viewer", "MEMBER", code=2)
    run = invoke("eval", "run", "--subject", SID, "--set", "smoke", "--eval-dir", root / "eval",
                 "--provider", "mock", "--viewer", "MEMBER")["run"]
    assert "transfer consent required" in invoke("eval", "judge", "--run", run, "--viewer", "MEMBER",
                                                 "--provider", "openai_compatible", "--model", "fake", code=2)
    assert not calls
    for host in ("127.23.14.8", "[::1]", "localhost", "example.invalid"):
        monkeypatch.setenv("DPE_API_BASE", "http://" + host)
        assert provider_external("openai_compatible") == (host == "example.invalid")
    grant_transfer(invoke, "FINCH")
    grant_transfer(invoke, "WREN")
    session = path.parent / "sessions" / SID / "transfer.jsonl"
    args = ("ask", "--subject", SID, "--viewer", "MEMBER", "--provider", "openai_compatible", "--session", session)
    invoke(*args, "Tell me about the stargazer lens.")
    invoke("consent", "revoke", "--subject", SID, "--person", "WREN", "--scope", "transfer", "--viewer", "OWNER")
    invoke(*args, "Imagine a papier mache boat.")
    assert "earlier answer withheld" in json.dumps(calls[-1])


def test_340_region_round_trip(packages, tmp_path):  # noqa: F811
    path, invoke, root = packages
    region = dict(start_ms=0, end_ms=4000, boot_id=None, mono_start_sample=123456789, mono_clock_hz=8000)
    def update(manifest):
        manifest["device"]["boot_id"] = "fixture-boot"
        manifest["audio"][0]["regions"] = [region]
        manifest["captured_by"] = "wearable"
    builder.edit(root / "R0001", update)
    import_example(invoke, root, "R0001")
    import_example(invoke, root, "R0007")
    ask = ("ask", "--subject", SID, "--no-log", "--viewer", "OWNER", "Tell me about the luminous moon dial.")
    info = invoke(*ask)["evidence"][0]["media"]
    expected = ("fixture-boot", 123456789, 8000)
    fields = ("boot_id", "mono_start_sample", "mono_clock_hz")
    assert tuple(info[k] for k in fields) == expected
    out = tmp_path / "export"
    invoke("export", "--subject", SID, "--viewer", "OWNER", "--out", out, "--formats", "json")
    asset = json.loads((out / "package.json").read_text())["media"][0]
    assert tuple(asset["regions"][0][k] for k in fields) == expected
    backup, target = tmp_path / "backup", tmp_path / "restored/vault.sqlite"
    invoke("vault", "backup", "--viewer", "OWNER", "--out", backup)
    invoke("vault", "restore", backup, "--viewer", "OWNER", "--db", target,
           "--ledger", path.parent / "FAM-TEST.ledger.jsonl")
    assert tuple(invoke(*ask, "--db", target)["evidence"][0]["media"][k] for k in fields) == expected
    with sqlite3.connect(target) as restored:
        assert restored.execute("SELECT device_boot_id FROM sources WHERE source_key='R0007'").fetchone() == (None,)
