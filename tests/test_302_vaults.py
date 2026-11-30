import json
import sqlite3
import subprocess

import pytest

from dpe.cli import main
from dpe.db.connection import connect
from dpe.errors import DPEError
from dpe.vault.access import AccessContext


@pytest.fixture
def family(tmp_path, capsys):
    path = tmp_path / "vault.sqlite"

    def invoke(*args, code=0):
        status = main(["--db", str(path), "--json", *map(str, args)])
        result = capsys.readouterr()
        assert status == code, result
        return json.loads(result.out) if not code else result.err

    invoke("vault", "init", "--kind", "family", "--id", "FAM-TEST", "--owner", "Synthetic Owner")
    invoke("subject", "add", "--kind", "personal", "--id", "FAM-T001",
           "--name", "Synthetic Subject", "--viewer", "OWNER")
    return path, invoke


def test_302_vault_initialization(family, cli, db, tmp_path, monkeypatch):
    path, invoke = family
    info = invoke("vault", "show", "--viewer", "OWNER")
    assert info["kind"] == "family" and info["id"] == "FAM-TEST"
    from pathlib import Path
    import os

    if os.name == "posix":
        assert Path(info["media_dir"]).stat().st_mode & 0o777 == 0o700
        assert Path(info["ledger"]).stat().st_mode & 0o777 == 0o600
        assert path.stat().st_mode & 0o777 == 0o600
    assert "already established" in invoke("vault", "init", "--kind", "family", "--id", "SECOND",
                                           "--owner", "Other Owner", code=2)
    assert "--owner" in invoke("vault", "init", "--kind", "family", "--id", "SECOND", code=2)
    assert "incompatible" in invoke("subject", "add", "--id", "PUBLIC",
                                    "--name", "Fixture", "--viewer", "OWNER", code=2)
    assert "incompatible" in cli("subject", "add", "--kind", "personal",
                                 "--id", "PERSONAL", "--name", "Fixture", code=2)
    checkout = tmp_path / "checkout"
    subprocess.run(["git", "init", "-q", str(checkout)], check=True)
    monkeypatch.chdir(checkout)
    error = cli("vault", "init", "--db", tmp_path / "new.sqlite", "--kind", "family",
                "--id", "NEW-VAULT", "--owner", "Fixture Owner", "--media-dir", checkout / "open", code=2)
    assert "git-ignored" in error


def test_303_consent_evidence_and_history(family, tmp_path):
    path, invoke = family
    invoke("person", "add", "--subject", "FAM-T001", "--key", "FINCH", "--name", "Fixture",
           "--viewer", "OWNER", "--is-subject")
    evidence = tmp_path / "evidence.txt"
    evidence.write_text("Synthetic consent evidence held outside the vault.")
    for action in ("grant", "revoke"):
        invoke("consent", action, "--subject", "FAM-T001", "--person", "FINCH", "--scope",
               "transfer", "--viewer", "OWNER", "--evidence", evidence)
    current = invoke("consent", "list", "--subject", "FAM-T001", "--viewer", "OWNER")
    assert len(current) == 1 and current[0]["action"] == "revoke"
    with sqlite3.connect(path) as connection:
        assert all(len(row[0]) == 64 for row in connection.execute("SELECT evidence_sha256 FROM consent_events"))
        assert evidence.read_text() not in "\n".join(connection.iterdump())
        for sql in ("UPDATE consent_events SET note=NULL", "DELETE FROM consent_events"):
            with pytest.raises(sqlite3.IntegrityError, match="append-only"):
                connection.execute(sql)


def test_329_family_library_open_refused(family):
    path, _ = family
    with pytest.raises(DPEError, match="authentication not implemented"):
        AccessContext("OWNER", "owner", "authenticated")
    with pytest.raises(DPEError, match="trusted local CLI"):
        connect(path)
