import csv
import hashlib
import json

import pytest

from dpe.errors import DPEError
from dpe.eval.sets import build, curate
from dpe.eval.storage import PRIVATE, read_records


@pytest.fixture
def interview(tmp_path, db, cli):
    from argparse import Namespace

    cli("subject", "add", "--id", "FICTION", "--name", "Synthetic")
    folder = tmp_path / "private" / "LAB"
    folder.mkdir(parents=True)
    lines = ["H: Which synthetic dial did the instrument team inspect?",
             "S: We inspected the orange sample dial during the third simulated pressure cycle.",
             "H: Why?", "S: Calibration.", "H: Next?", "S: Another very long synthetic sample follows."]
    data = "\n".join(lines).encode()
    (folder / "transcript.txt").write_bytes(data)
    sha = hashlib.sha256(data).hexdigest()
    (folder / "manifest.json").write_text(json.dumps(dict(subject_id="FICTION",
        source=dict(source_key="LAB", speaker_basis="labeled"),
        speakers={"H": {"role": "host"}, "S": {"role": "subject"}},
        files=[dict(format="transcript", path="transcript.txt", transcript_method="human")])))
    reg = tmp_path / "register.csv"
    reg.write_text(f"source_key,sha256\nLAB,{sha}\n")
    db.execute("INSERT INTO holdouts(subject_id,source_key,sha256,reserved_on) VALUES (?,?,?,?)",
               ("FICTION", "LAB", sha, "2026"))
    return tmp_path / "evaluation", Namespace(subject="FICTION", set="bench", split="dev",
        holdout_dir=folder.parent, register=reg, sources="LAB", min_answer_words=3,
        max_question_chars=1200, max_items_per_source=2), folder


def test_201_membership_and_digest(db, interview):
    root, args, folder = interview
    args.sources = "UNKNOWN"
    with pytest.raises(DPEError, match="UNKNOWN: missing"):
        build(db, root, args)
    args.sources = "LAB"
    (folder / "transcript.txt").write_text("Private fixture sentinel.")
    with pytest.raises(DPEError, match="LAB: transcript sha256 mismatch") as exc:
        build(db, root, args)
    assert "sentinel" not in str(exc.value)


def test_204_build_exclusions(db, interview, monkeypatch):
    root, args, folder = interview
    from dpe.eval import sets

    monkeypatch.setattr(sets, "contamination", lambda db, sid, text: 42 if "orange" in text else None)
    build(db, root, args)
    path = root / "FICTION/sets/bench.jsonl"
    before = path.read_bytes()
    _, items = read_records(path)
    assert [r["exclude_reason"] for r in items] == ["contaminated", "short answer", "source cap"]
    assert items[0]["contamination_segment_id"] == 42
    build(db, root, args)
    assert before == path.read_bytes()


def test_205_curation(db, interview):
    root, args, folder = interview
    initial = build(db, root, args)
    path = root / "FICTION/sets/bench.curation.csv"
    args.file = path
    with path.open(newline="") as f:
        assert f.readline().strip() == "# " + PRIVATE
        rows = list(csv.DictReader(f))
    rows[0].update(include="0", context_note="Synthetic calibration note")
    def save():
        with path.open("w", newline="") as stream:
            stream.write("# " + PRIVATE + "\n")
            writer = csv.DictWriter(stream, fieldnames=rows[0])
            writer.writeheader()
            writer.writerows(rows)
    save()
    assert curate(root, args)["sha256"] != initial["sha256"]
    for field, value in [("include", "9"), ("item_id", "unknown")]:
        old = rows[0][field]
        rows[0][field] = value
        save()
        with pytest.raises(DPEError, match="invalid item"):
            curate(root, args)
        rows[0][field] = old


def test_206_shared_exchange_rule(db, interview, monkeypatch):
    from unittest.mock import Mock
    from dpe.ingest import exchanges, readers

    root, args, folder = interview
    for mod, name in [(exchanges, "exchange_runs"), (readers, "transcript")]:
        monkeypatch.setattr(mod, name, Mock(wraps=getattr(mod, name)))
    build(db, root, args)
    exchanges.exchange_runs.assert_called_once()
    readers.transcript.assert_called_once()
    path = folder / "manifest.json"
    manifest = json.loads(path.read_text())
    manifest["source"]["speaker_basis"] = "unlabeled"
    path.write_text(json.dumps(manifest))
    with pytest.raises(DPEError, match="holdout needs labeled speakers to build items"):
        build(db, root, args)
