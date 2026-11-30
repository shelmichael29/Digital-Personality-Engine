"""Private paths and family vault initialization."""

import os
import re
import sys
from pathlib import Path
from uuid import uuid4

from dpe.db.connection import insert
from dpe.errors import DPEError
from dpe.eval.storage import require_ignored
from dpe.intake_policy import transaction

from .access import audit


def configured_paths(path, vault, explicit=None):
    media = Path(explicit or os.getenv("DPE_MEDIA_DIR") or vault["media_dir"] or path.parent / "media").resolve()
    ledger = path.parent.resolve() / (vault["vault_id"] + ".ledger.jsonl")
    return media, ledger


def private_path(path, *, directory=False, create=False):
    if path.is_symlink():
        raise DPEError("vault path: symlinks are not permitted")
    require_ignored(path.resolve(), "vault path", directory=directory)
    if create:
        if directory:
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
        else:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT, 0o600)
            os.close(fd)
    if os.name == "posix" and path.exists() and path.stat().st_mode & 0o077:
        print(f"warning: vault path permissions are wider than owner-only: {path.name}", file=sys.stderr)


def initialize(db, path, key, owner_name, access, explicit_media):
    if not re.fullmatch(r"[A-Z][A-Z0-9-]{2,31}", key):
        raise DPEError("vault id: expected 3–32 uppercase letters, digits or hyphens")
    if not owner_name or not owner_name.strip():
        raise DPEError("family init requires --owner")
    media, ledger = configured_paths(path, {"vault_id": key, "media_dir": None}, explicit_media)
    with transaction(db):
        old = db.execute("SELECT vault_kind FROM vault").fetchone()[0]
        if old != "public" or db.execute("SELECT 1 FROM subjects UNION ALL SELECT 1 FROM viewers").fetchone():
            raise DPEError("vault identity is already established")
        if ledger.exists():
            raise DPEError("vault ledger already exists")
        private_path(media, directory=True)
        private_path(ledger)
        private_path(media, directory=True, create=True)
        private_path(ledger, create=True)
        db.execute("UPDATE vault SET vault_kind='family',vault_id=?,media_dir=?,vault_instance=?", (key, str(media), uuid4().hex))
        insert(db, "viewers", viewer_key=access.viewer_key, role="owner", display_name=owner_name)
        audit(db, access, "vault init", refs=[key, access.viewer_key])


def describe(db, path):
    vault = db.execute("SELECT * FROM vault").fetchone()
    media, ledger = configured_paths(path, vault)
    result = dict(kind=vault["vault_kind"], id=vault["vault_id"],
                subjects=db.execute("SELECT count(*) FROM subjects").fetchone()[0],
                media_dir=str(media), ledger=str(ledger))
    if db.execute("SELECT 1 FROM deletion_ledger WHERE json_extract(record,'$.kind')='restore_without_ledger'").fetchone():
        result["warning"] = "Deletions made after the backup date may have been undone."
    return result
