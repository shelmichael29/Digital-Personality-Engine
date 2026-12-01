"""Compatibility with the released M5 tree, with explicit version metadata checks."""

import io
import json
import os
import subprocess
import sys
import tarfile
from pathlib import Path

from conftest import SEED
from dpe.eval.storage import canonical
from test_301_public_compatibility import comparable

M5 = "923373ccebdc491635059351485b60b231ee7d61"


def test_366_public_outputs_and_upgrade(tmp_path):
    legacy = tmp_path / "m5"
    archive = subprocess.check_output(["git", "archive", M5, "src/dpe"])
    with tarfile.open(fileobj=io.BytesIO(archive)) as tree:
        for member in tree:
            if member.isfile():
                target = legacy / member.name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(tree.extractfile(member).read())
    current = Path(__file__).resolve().parents[1] / "src"
    db = tmp_path / "public.sqlite"

    def run(sources, *args):
        return subprocess.check_output([sys.executable, "-m", "dpe.cli", "--db", str(db), "--json", *map(str, args)],
                                       cwd=tmp_path, env={**os.environ, "PYTHONPATH": str(sources), "DPE_PROVIDER": "mock"})

    def outputs(sources, version, schema):
        smoke = run(sources, "smoke", "--subject", "JP-001", "--mode", "first_person")
        answer = json.loads(run(sources, "ask", "--subject", "JP-001", "--no-log", "What is a documented view?"))
        assert answer["engine_version"] == version
        exported = tmp_path / ("export-" + version)
        run(sources, "export", "--subject", "JP-001", "--out", exported, "--timestamp", "2026-01-01T00:00:00Z")
        export_files = {p.name: p.read_bytes() for p in exported.iterdir() if p.name != "manifest.json"}
        export_manifest = json.loads((exported / "manifest.json").read_text())
        result = json.loads(run(sources, "eval", "run", "--subject", "JP-001", "--set", "smoke", "--seed", 1,
                                "--run-id", version, "--eval-dir", tmp_path / "eval"))
        directory = Path(result["run"])
        manifest = json.loads((directory / "manifest.json").read_text())
        assert (manifest["engine_version"], manifest["schema_version"]) == (version, schema)
        responses = [json.loads(line) for line in (directory / "responses.jsonl").read_text().splitlines()]
        return (smoke, canonical(comparable(answer)), canonical(comparable(responses)),
                (directory / "items.jsonl").read_bytes(), export_files, canonical(comparable(export_manifest)))

    assert json.loads(run(legacy / "src", "db", "migrate"))["version"] == 6
    run(legacy / "src", "seed", "import", SEED.resolve())
    before = outputs(legacy / "src", "0.5.0", 6)
    assert json.loads(run(current, "db", "migrate"))["applied"] == [7]
    after = outputs(current, "0.5.2", 7)
    assert before == after

    # Upgrade an actual M5 family database containing an imported recording.
    from test_305_recording_packages import builder
    import sqlite3
    db = tmp_path / "family/vault.sqlite"
    run(legacy / "src", "vault", "init", "--kind", "family", "--id", "FAM-TEST", "--owner", "Fixture Owner")
    run(legacy / "src", "subject", "add", "--kind", "personal", "--id", builder.SUBJECT,
        "--name", "Synthetic Subject", "--viewer", "OWNER")
    builder.setup(lambda *args: json.loads(run(legacy / "src", *args)))
    package = builder.package(tmp_path / "packages", "UPGRADE", "bracket",
                              "[00:00:00] FINCH: The fictional dial stood beside the brass lantern.", [builder.FINCH])
    run(legacy / "src", "recording", "import", package, "--subject", builder.SUBJECT, "--viewer", "OWNER")
    with sqlite3.connect(db) as connection:
        original = connection.execute("SELECT * FROM segments").fetchall()
    assert json.loads(run(current, "db", "migrate"))["applied"] == [7]
    with sqlite3.connect(db) as connection:
        assert connection.execute("SELECT * FROM segments").fetchall() == original
        assert connection.execute("SELECT external_asr_allowed FROM vault").fetchone() == (None,)
        assert connection.execute("SELECT count(*) FROM segment_words").fetchone() == (0,)
