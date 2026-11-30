"""Run the synthetic family walkthrough and print the exact CLI transcript."""

import argparse
import io
import json
import os
import shlex
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from builder import SUBJECT, build, setup
from dpe.cli import main
from dpe.errors import DPEError
from dpe.eval.storage import require_ignored
from dpe.vault import ledger


def walk(root):
    require_ignored(root, "family fixture", directory=True)
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    database = root / "vault.sqlite"
    packages = root / "packages"
    build(packages)

    def invoke(*command, code=0, db=None):
        args = ["--db", str(db or database), "--json", *map(str, command)]
        print("$ " + shlex.join(["dpe", *args]), flush=True)
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            status = main(args)
        print(errors.getvalue() + output.getvalue(), end="")
        assert status == code, (status, code, args)
        return json.loads(output.getvalue()) if output.getvalue() else None

    owner = ("--viewer", "OWNER")
    personal = ("--subject", SUBJECT)
    invoke("vault", "init", "--kind", "family", "--id", "FAM-TEST", "--owner", "Synthetic Owner")
    invoke("subject", "add", "--kind", "personal", "--id", SUBJECT, "--name", "Fixture Finch", *owner)
    setup(invoke)
    invoke("recording", "validate", packages, code=2)
    for key in ("R0001", "R0002", "R0003", "R0004", "R0007"):
        invoke("recording", "import", packages / key, *personal, *owner)
    rows = invoke("quarantine", "list", *personal, *owner, "--show-text")
    selected = next(row for row in rows if "low_asr_confidence" in row["reasons"])
    invoke("quarantine", "resolve", selected["ref"], *owner, "--by", "Synthetic Reviewer", "--confirm")
    for viewer in ("MEMBER", "SPOUSE"):
        invoke("search", "quartz lantern", *personal, "--viewer", viewer)
        answer = invoke("ask", "Tell me about the quartz lantern.", *personal, "--viewer", viewer, "--provider", "mock")
    invoke("recording", "audience", "R0004", *personal, "--viewer", "MEMBER", code=2)
    ref = next(item["ref"] for item in answer["evidence"] if item.get("media"))
    invoke("source", "clip", ref, "--viewer", "SPOUSE", "--out", root / "fixture-clip.wav")
    invoke("export", *personal, "--viewer", "SPOUSE", "--out", root / "fixture-export", "--include-media")
    backup = root / "backup"
    invoke("vault", "backup", "--out", backup, *owner)
    invoke("recording", "delete", "R0002", *personal, *owner, "--reason", "Fixture deletion")
    restored = root / "restored/vault.sqlite"
    invoke("vault", "restore", backup, "--db", restored, "--ledger", root / "FAM-TEST.ledger.jsonl", *owner)
    with patch.object(ledger, "apply_database", side_effect=DPEError("fixture interruption after ledger intent")):
        invoke("recording", "delete", "R0003", *personal, *owner, "--reason", "Fixture interruption",
               db=restored, code=2)
    invoke("db", "check", db=restored, code=3)
    invoke("vault", "repair", *owner, db=restored)
    invoke("vault", "access-log", *owner, db=restored)
    invoke("db", "check", db=restored)
    invoke("db", "check")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True, type=Path)
    args = parser.parse_args()
    with patch.dict(os.environ, {"DPE_PROVIDER": "mock"}):
        walk(args.root.resolve())
