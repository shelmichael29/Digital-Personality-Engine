import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

from conftest import SEED
from dpe.db.connection import connect
from dpe.eval.storage import canonical

M4 = "5a55b6011fe2218e6344dacebceeb54ab41e24a2"
PUBLIC = ["--subject", "JP-001"]
COMPATIBILITY_METADATA = {"engine_version", "schema_version"}
TIMING_METADATA = {"started_at", "ended_at", "latency_ms"}


def comparable(value, ignored=COMPATIBILITY_METADATA | TIMING_METADATA):
    if isinstance(value, dict):
        return {key: comparable(item, ignored) for key, item in value.items() if key not in ignored}
    if isinstance(value, list):
        return [comparable(item, ignored) for item in value]
    return value


def test_301_upgrade_public_outputs(tmp_path):
    legacy = tmp_path / "legacy"
    archive = subprocess.check_output(["git", "archive", M4, "src/dpe"])
    with tarfile.open(fileobj=io.BytesIO(archive)) as source:
        for member in source:
            if member.isfile():
                dest = legacy / member.name
                dest.parent.mkdir(parents=True, exist_ok=True)
                with source.extractfile(member) as stream:
                    dest.write_bytes(stream.read())

    database = tmp_path / "upgrade.sqlite"
    root = tmp_path / "eval"
    repo_sources = Path(__file__).resolve().parents[1] / "src"

    def run(sources, *args):
        return subprocess.check_output(
            [sys.executable, "-m", "dpe.cli", "--db", str(database), "--json", *map(str, args)],
            cwd=tmp_path, env={**os.environ, "PYTHONPATH": str(sources), "DPE_PROVIDER": "mock"},
        )

    def outputs(sources):
        smoke = run(sources, "smoke", *PUBLIC, "--mode", "first_person")
        answer = json.loads(run(sources, "ask", *PUBLIC, "--no-log", "What is a documented view?"))
        assert answer["engine_version"] == ("0.4.0" if sources == legacy / "src" else "0.5.3")
        result = json.loads(run(sources, "eval", "run", *PUBLIC, "--set", "smoke", "--run-id", "compat",
                                "--seed", 1, "--eval-dir", root, "--provider", "mock"))
        directory = Path(result["run"])
        manifest = json.loads((directory / "manifest.json").read_text())
        responses = [json.loads(line) for line in (directory / "responses.jsonl").read_text().splitlines()]
        items = (directory / "items.jsonl").read_bytes()
        shutil.rmtree(directory)
        return smoke, canonical(comparable(responses)).encode(), items, canonical(comparable(answer)).encode(), manifest

    assert json.loads(run(legacy / "src", "db", "migrate"))["version"] == 5
    run(legacy / "src", "seed", "import", SEED.resolve())
    before = outputs(legacy / "src")
    assert json.loads(run(repo_sources, "db", "migrate"))["applied"] == [6,7]
    after = outputs(repo_sources)
    assert after[:-1] == before[:-1]
    assert canonical(comparable(after[-1])).encode() == canonical(comparable(before[-1])).encode()
    assert (after[-1]["engine_version"], after[-1]["schema_version"]) == ("0.5.3", 7)
    with connect(database) as db:
        assert tuple(db.execute("SELECT vault_kind,vault_id FROM vault").fetchone()) == ("public", "public")


def test_321_public_viewer_ignored(cli, seed, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def public_results(viewer):
        result = {
            "search": cli("search", "documented", *PUBLIC, *viewer),
            "ask": cli("ask", *PUBLIC, "What is a documented view?", "--no-log", *viewer),
        }
        export = tmp_path / "export"
        result["export_manifest"] = cli("export", *PUBLIC, "--out", export,
                                        "--timestamp", "2026-01-01T00:00:00Z", *viewer)
        exported_files = {path.name: path.read_bytes() for path in export.iterdir()}
        shutil.rmtree(export)
        run = cli("eval", "run", *PUBLIC, "--set", "smoke", "--run-id", "viewer-check",
                  "--eval-dir", tmp_path / "eval", "--provider", "mock", *viewer)
        folder = Path(run["run"])
        result["eval"] = {path.name: [json.loads(line) for line in path.read_text().splitlines()]
                          for path in folder.iterdir()}
        shutil.rmtree(folder)
        return canonical(comparable(result, TIMING_METADATA)).encode(), exported_files

    assert public_results([]) == public_results(["--viewer", "unknown-viewer"])
