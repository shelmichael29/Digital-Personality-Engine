import subprocess

import pytest

from dpe.errors import DPEError
from dpe.eval.storage import PRIVATE, eval_root, inside, read_records, records_hash, write_records


def test_203_private_storage(tmp_path, monkeypatch):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    monkeypatch.chdir(tmp_path)
    with pytest.raises(DPEError, match="git-ignored"):
        eval_root("public")
    (tmp_path / ".gitignore").write_text("data/eval/\n")
    root = eval_root()
    path = inside(root, "subject", "sets", "demo.jsonl")
    items = [{"item_id": "demo:fixture:1", "question": "Synthetic question?"}]
    write_records(path, items, sha256=records_hash(items))
    header, loaded = read_records(path)
    assert loaded == items and header["notice"] == PRIVATE and header["sha256"] == records_hash(items)
    with pytest.raises(DPEError, match="outside"):
        inside(root, "..", "outside")
