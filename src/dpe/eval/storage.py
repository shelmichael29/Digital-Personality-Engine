"""Filesystem boundary and canonical encoding for private evaluation artifacts."""

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from dpe.errors import DPEError


PRIVATE = "PRIVATE EVALUATION MATERIAL — contains held-out text. Do not share or import."


def identifier(value):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", value):
        raise DPEError("eval identifier: expected a single safe path component")
    return value


def eval_root(explicit=None, *, family_db=None):
    if family_db is not None:
        db_file = family_db.execute("PRAGMA database_list").fetchone()[2]
        root = Path(db_file).resolve().parent / "eval"
        overrides = (explicit, os.getenv("DPE_EVAL_DIR"))
        if root.is_symlink() or any(value and Path(value).resolve() != root for value in overrides):
            raise DPEError("personal evaluation must stay inside the vault")
        explicit = root

    path = Path(explicit or os.getenv("DPE_EVAL_DIR") or "data/eval").resolve()
    require_ignored(path, "eval root", directory=True)
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if family_db is not None:
        path.chmod(0o700)
    return path


def require_ignored(path, label, *, directory=False):
    anchor = next(p for p in (path, *path.parents) if p.is_dir())
    try:
        probe = subprocess.run(["git", "-C", str(anchor), "rev-parse", "--show-toplevel"],
                               capture_output=True, text=True)
        if probe.returncode == 0:
            worktree = Path(probe.stdout.strip()).resolve()
            relative = path.relative_to(worktree)
            ignored = subprocess.run(["git", "-C", str(worktree), "check-ignore", "-q",
                                      "--", relative.as_posix() + ("/" if directory else "")], capture_output=True)
            if ignored.returncode:
                raise DPEError(f"{label}: {'directory' if directory else 'file'} must be git-ignored")
    except FileNotFoundError:
        print(f"warning: {label}: git unavailable, ignore status unknown", file=sys.stderr)


def inside(root, *parts):
    path = root.joinpath(*parts)
    if not path.resolve().is_relative_to(root.resolve()):
        raise DPEError("eval path: outside private root")
    return path


def canonical(record):
    return json.dumps(record, ensure_ascii=False, separators=(",", ":"), sort_keys=True, allow_nan=False)


def records_hash(records):
    digest = hashlib.sha256()
    for record in records:
        digest.update((canonical(record) + "\n").encode())
    return digest.hexdigest()


def atomic_text(path, content):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf8",
                                     newline="", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def write_records(path, records, **metadata):
    header = {"notice": PRIVATE, **metadata}
    atomic_text(path, "\n".join([json.dumps(header, ensure_ascii=False),
                                 *(canonical(r) for r in records)]) + "\n")


def read_records(path):
    try:
        with path.open(encoding="utf8") as stream:
            header = json.loads(next(stream))
            if header.get("notice") != PRIVATE:
                raise ValueError
            return header, [json.loads(line) for line in stream]
    except (OSError, ValueError, StopIteration, AttributeError):
        raise DPEError("eval file: unreadable or invalid private records") from None


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf8"))
    except (OSError, ValueError):
        raise DPEError("eval file: unreadable or invalid JSON") from None


def write_json(path, value):
    atomic_text(path, canonical(value) + "\n")


def run_directory(path):
    path = Path(path).resolve()
    if len(path.parents) < 3 or path.parent.name != "runs" or not path.is_dir():
        raise DPEError("run: expected an existing <eval-root>/<subject>/runs/<id> directory")
    eval_root(path.parents[2])
    return path


_held_locks = ContextVar("dpe_held_locks", default=())


@contextmanager
def locked(directory):
    """Serialize local operations and let nested calls reuse the same lock."""
    directory = directory.resolve()
    held = _held_locks.get()
    if directory in held:
        yield
        return
    with _file_lock(directory):
        token = _held_locks.set((*held, directory))
        try:
            yield
        finally:
            _held_locks.reset(token)


@contextmanager
def _file_lock(directory):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name == "nt":
        import msvcrt

        with inside(directory, ".eval.lock").open("a+b") as stream:
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
            yield
    else:
        import fcntl

        fd = os.open(directory, os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)


def atomic_bytes(path, data):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
