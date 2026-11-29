import hashlib
import json
import re
import sqlite3
from pathlib import Path

from dpe.runtime.export import export


def test_116_export_visibility(cli, db, sample, tmp_path):
    cli("import", sample)
    text = db.execute("SELECT text FROM segments ORDER BY id").fetchone()[0]
    for policy in ("private", "redistributable", "revoked", "duplicate", "holdout"):
        if policy == "redistributable":
            db.execute("UPDATE sources SET redistributable=1")
        if policy == "revoked":
            db.execute("UPDATE sources SET rights_status='unknown'")
        if policy == "duplicate":
            db.execute("UPDATE sources SET rights_status='open_license'")
            db.execute("UPDATE documents SET duplicate_of=id")
        if policy == "holdout":
            db.execute("UPDATE documents SET duplicate_of=NULL")
            db.execute("""INSERT INTO holdouts(subject_id,source_key,reserved_on,reason)
                VALUES ('TEST-001','FIXTURE','2025','synthetic')""")
        dest = tmp_path / policy
        export(db, "TEST-001", dest, ["json", "text", "sqlite"], None, "fixed")
        package = json.loads((dest / "package.json").read_text())
        assert bool(package["segments"]) == (policy == "redistributable")
        with sqlite3.connect(dest / "package.sqlite") as subset:
            assert bool(subset.execute("SELECT text FROM segments").fetchall()) == bool(package["segments"])
            names = {r[0] for r in subset.execute("SELECT name FROM sqlite_master")}
            assert names.isdisjoint({"holdouts", "passage_anchor_counts", "rights_events"})
        if policy != "redistributable":
            assert text not in (dest / "profile.md").read_text()
            assert text.encode() not in (dest / "package.sqlite").read_bytes()


def test_117_reproducible(db, seed, tmp_path):
    paths = [tmp_path / "first", tmp_path / "second"]
    for path in paths:
        manifest = export(db, "JP-001", path, ["json", "text", "sqlite"], None, "fixed")
        for name, digest in manifest["files"].items():
            assert hashlib.sha256((path / name).read_bytes()).hexdigest() == digest
    for file in paths[0].iterdir():
        assert file.read_bytes() == (paths[1] / file.name).read_bytes()


def test_118_bundle(db, seed, tmp_path):
    from dpe.runtime.export import LABEL

    dest = tmp_path / "bundle"
    export(db, "JP-001", dest, ["text"], "third_person", "fixed")
    bundle = (dest / "profile.md").read_text()
    assert bundle.startswith("# " + LABEL)
    assert "This is an unofficial AI simulation" in bundle
    assert "documented views in third person" in bundle


def test_119_secret_scan():
    import subprocess

    paths = subprocess.check_output(["git", "ls-files", "-z"]).decode().split("\0")
    pattern = re.compile(rb"(?:sk-(?:ant-)?[A-Za-z0-9_-]{20,}|AKIA[A-Z0-9]{16})")
    for name in filter(None, paths):
        path = Path(name)
        if path.is_file() and path.name != Path(__file__).name:
            assert not pattern.search(path.read_bytes()), name


def test_124_interview_attribution(db, batch, tmp_path, cli):
    from test_corpus_intake import authorized
    from conftest import edit

    manifest = authorized(batch)
    edit(manifest, lambda data: data["source"].update(redistributable=True))
    cli("import", manifest)
    dest = tmp_path / "interview"
    export(db, "TEST-002", dest, ["json", "text", "sqlite"], None, "fixed")
    package = json.loads((dest / "package.json").read_text())
    hosts = [s for s in package["segments"] if s["speaker_label"] == "HOST"]
    assert hosts and all(s["is_subject"] == 0 and s["attribution_confidence"] == "high" for s in hosts)
    sides = package["exchanges"][0]["sides"]
    assert [s["evidence_side"] for s in sides] == ["prompt", "answer"]
    assert sides[0]["speaker_label"] == "HOST"
    with sqlite3.connect(dest / "package.sqlite") as subset:
        assert subset.execute("SELECT is_subject FROM segments WHERE speaker_label='HOST'").fetchone() == (0,)
        assert subset.execute("SELECT speaker_label FROM exchange_sides WHERE evidence_side='prompt'").fetchone() == ("HOST",)
    profile = (dest / "profile.md").read_text()
    assert "speaker_label=HOST | is_subject=0" in profile and "evidence_side=prompt" in profile
