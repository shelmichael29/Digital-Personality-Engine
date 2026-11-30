"""Portable family vault snapshots and replay of the current deletion chain."""

import hashlib
import os
import shutil
import sys
import tempfile
from contextlib import closing

from dpe.db.connection import connect
from dpe.db.migrate import check
from dpe.errors import DPEError, IntegrityFailure
from dpe.eval.storage import inside, locked, read_json, write_json

from .access import audit, require_access
from .ledger import (
    append, backup_database, check_ledger, finish, hash_record, read_ledger, verify_head,
)
from .storage import private_path


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def copy(source, destination):
    if not source.is_file() or source.is_symlink():
        raise DPEError("vault backup: missing or unsafe artifact")
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as stream:
        temporary = destination.with_name(os.path.basename(stream.name))
        try:
            with source.open("rb") as original:
                shutil.copyfileobj(original, stream)
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            temporary.replace(destination)
        finally:
            temporary.unlink(missing_ok=True)


def backup(db, path, output, access):
    require_access(db, access, admin=True)
    from .ledger import paths

    if output.exists():
        raise DPEError("backup output already exists")
    media, ledger = paths(db, path)
    if output.resolve().is_relative_to(path.resolve().parent / "eval"):
        raise DPEError("vault backup: output cannot be inside the evaluation directory")
    private_path(output, directory=True)
    with locked(ledger.parent):
        check_ledger(db, path)
        audit(db, access, "vault backup")
        private_path(output, directory=True, create=True)
        try:
            backup_database(db, output / "vault.sqlite")
            copy(ledger, output / "ledger.jsonl")
            for rel, in db.execute("SELECT DISTINCT rel_path FROM media_assets WHERE state='present'"):
                copy(inside(media, rel), inside(output, "media", rel))
            for session in sorted((path.parent / "sessions").glob("*/*.jsonl")):
                relative = session.relative_to(path.parent)
                copy(inside(path.parent, relative), inside(output, relative))
            eval_dir = inside(path.parent, "eval")
            for artifact in sorted(eval_dir.rglob("*")):
                if artifact.is_symlink():
                    raise DPEError("vault backup: unsafe evaluation artifact")
                if artifact.is_file():
                    relative = artifact.relative_to(path.parent)
                    copy(inside(path.parent, relative), inside(output, relative))
            files = {f.relative_to(output).as_posix(): sha(f) for f in output.rglob("*") if f.is_file()}
            write_json(output / "manifest.json", {"version": 1, "files": files})
        except BaseException:
            shutil.rmtree(output)
            raise
    return {"files": len(files)}


def verify_backup(folder):
    manifest = read_json(inside(folder, "manifest.json"))
    if not isinstance(manifest, dict) or manifest.get("version") != 1 or not isinstance(manifest.get("files"), dict):
        raise IntegrityFailure("vault backup: invalid manifest")
    files = manifest["files"]
    if not {"vault.sqlite", "ledger.jsonl"}.issubset(files):
        raise IntegrityFailure("vault backup: missing required artifacts")
    for rel, digest in files.items():
        path = inside(folder, rel)
        if (rel not in {"vault.sqlite", "ledger.jsonl"} and not rel.startswith(("media/", "sessions/", "eval/"))
                or not path.is_file() or path.is_symlink() or sha(path) != digest):
            raise IntegrityFailure("vault backup: artifact hash does not match")
    return files


def restore(folder, destination, current_ledger, override, get_access):
    private_path(destination)
    with locked(destination.resolve().parent):
        return _restore(folder, destination, current_ledger, override, get_access)


def _restore(folder, destination, current_ledger, override, get_access):
    if destination.exists():
        raise DPEError("restore destination already exists")
    private_path(destination)
    files = verify_backup(folder)
    mirror = folder / "ledger.jsonl"
    historical, completed = read_ledger(mirror)
    with closing(connect(folder / "vault.sqlite", _cli=True, readonly=True)) as original:
        access = get_access(original)
        require_access(original, access, admin=True)
        verify_head(original, historical, completed)
        identity = original.execute("SELECT vault_id,vault_instance FROM vault WHERE vault_kind='family'").fetchone()
        if identity is None:
            raise IntegrityFailure("backup database is not a family vault")
        vault_id, instance = identity
    warning = "Deletions made after the backup date may have been undone."
    overridden = False
    try:
        if not current_ledger:
            raise DPEError("restore requires --ledger CURRENT_LEDGER")
        current, finished = read_ledger(current_ledger)
        if current[:len(historical)] != historical or len(current) < len(historical) or len(finished) != len(current) or any(
                record.get("vault_instance") != instance for record in current):
            raise IntegrityFailure("current ledger is incomplete or diverges from the backup chain")
    except DPEError:
        if not override or not override.strip():
            raise
        if access.role != "owner":
            raise DPEError("owner required for restore without current ledger")
        current = historical
        overridden = True

    media = destination.parent / "media"
    ledger = destination.parent / (vault_id + ".ledger.jsonl")
    session_root = destination.parent / "sessions"
    eval_root = destination.parent / "eval"
    for path in (ledger, media, session_root, eval_root):
        if path.exists():
            raise DPEError("restore requires a private directory with no existing vault artifacts")
        private_path(path, directory=path != ledger)
    with tempfile.TemporaryDirectory(dir=destination.parent, suffix=".sqlite") as temporary:
        stage = destination.parent / os.path.basename(temporary)
        private_path(stage, directory=True)
        stage_db, stage_media, stage_ledger = stage / destination.name, stage / "media", stage / ledger.name
        private_path(stage_media, directory=True, create=True)
        copy(folder / "vault.sqlite", stage_db)
        copy(mirror, stage_ledger)
        if any(rel.startswith("sessions/") for rel in files):
            private_path(stage / "sessions", directory=True, create=True)
        if any(rel.startswith("eval/") for rel in files):
            private_path(stage / "eval", directory=True, create=True)
        for rel in files:
            if rel not in {"vault.sqlite", "ledger.jsonl"}:
                copy(inside(folder, rel), inside(stage, rel))

        replayed = []
        with closing(connect(stage_db, _cli=True)) as db:
            db.execute("UPDATE vault SET media_dir=?", (str(stage_media),))
            for record in current[len(historical):]:
                append(stage_ledger, record)
                finish(db, stage_db, stage_media, stage_ledger, record)
                replayed.append(record["seq"])
            if overridden:
                from .ledger import plan

                record = plan(db, stage_db, "restore_without_ledger", None, vault_id, override, access)
                record.update(state="pending", seq=len(current) + 1,
                              prev_sha256=hash_record(current[-1]) if current else None)
                append(stage_ledger, record)
                finish(db, stage_db, stage_media, stage_ledger, record)
            audit(db, access, "vault restore without current ledger" if overridden else "vault restore", refs=replayed)
            check(db)
            check_ledger(db, stage_db)
            db.execute("UPDATE vault SET media_dir=?", (str(media),))
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")

        published = []
        try:
            for staged, final in ((stage_ledger, ledger), (stage_media, media), (stage / "sessions", session_root),
                                  (stage / "eval", eval_root)):
                if staged.exists():
                    staged.rename(final)
                    published.append(final)
            os.link(stage_db, destination)
        except OSError:
            for final in reversed(published):
                if final.is_dir():
                    shutil.rmtree(final)
                else:
                    final.unlink()
            raise
    if overridden:
        print("warning: " + warning, file=sys.stderr)
    return {"reapplied": replayed, **({"warning": warning} if overridden else {})}
