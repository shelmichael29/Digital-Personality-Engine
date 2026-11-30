"""Private session storage and current-permission history checks."""

import json
import os
from pathlib import Path

from dpe.errors import DPEError
from dpe.eval.storage import canonical, inside
from dpe.retrieval.guards import EXCHANGE_FROM, SEGMENT_FROM, VISIBLE_DOCUMENT, VISIBLE_EXCHANGE, VISIBLE_SEGMENT

from .storage import private_path

WITHHELD = "[earlier answer withheld: source no longer available]"


def location(db, sid, stamp, requested):
    vault = Path(db.execute("PRAGMA database_list").fetchone()[2]).resolve().parent
    parent = inside(vault, "sessions")
    root = inside(parent, sid)
    if requested:
        path = Path(requested).resolve()
        if path.parent != root:
            raise DPEError("session must be stored under the vault sessions directory")
    else:
        path = inside(root, stamp + ".jsonl")
    private_path(parent, directory=True, create=True)
    private_path(root, directory=True, create=True)
    private_path(path)
    return path


def load(path, sid, viewer):
    if not path.exists():
        return []
    try:
        records = [json.loads(line) for line in path.read_text(encoding="utf8").splitlines()]
        if records[0]["subject_id"] != sid or records[0]["viewer_key"] != viewer:
            raise DPEError("session: subject or viewer mismatch")
        return records[1:]
    except (OSError, ValueError, KeyError, IndexError):
        raise DPEError("session: invalid private session") from None


def append(path, header, record):
    created = not path.exists()
    fd = os.open(path, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w", encoding="utf8") as stream:
        if created:
            stream.write(canonical(header) + "\n")
        stream.write(canonical(record) + "\n")
        stream.flush()
        os.fsync(stream.fileno())


def visible(db, evidence):
    kind = evidence["kind"]
    ident = evidence.get("db_id")
    if kind == "segment":
        return bool(db.execute(f"""SELECT 1 FROM segments g {SEGMENT_FROM}
            WHERE g.id=? AND g.source_id=? AND g.content_hash=? AND ({VISIBLE_DOCUMENT}) AND ({VISIBLE_SEGMENT})""",
            (ident, evidence.get("source_id"), evidence.get("content_sha256"))).fetchone())
    if kind == "exchange":
        return bool(db.execute(f"""SELECT 1 FROM exchanges x {EXCHANGE_FROM}
            WHERE x.id=? AND x.source_id=? AND first_answer.content_hash=?
            AND ({VISIBLE_EXCHANGE})""",
                               (ident, evidence.get("source_id"), evidence.get("content_sha256"))).fetchone())
    return False


def filtered(db, record):
    if not record or all(visible(db, item) for item in record.get("evidence_refs", record["evidence"])):
        return record
    safe = {**record, "question": WITHHELD, "answer": WITHHELD, "evidence": [], "checks": {}, "withheld": True}
    for field in ("quotes", "failures", "evidence_ids", "evidence_refs"):
        safe.pop(field, None)
    return safe


def history(db, records):
    messages = []
    for record in records[-6:]:
        if record["class"] != "sources_request":
            safe = filtered(db, record)
            messages.extend([{"role": "user", "content": safe["question"]},
                             {"role": "assistant", "content": safe["answer"]}])
    return messages


def export_session(db, sid, path, access):
    from .access import audit, bind_access

    if access is None:
        raise DPEError("viewer required for personal subject")
    path = location(db, sid, "export", path)
    records = load(path, sid, access.viewer_key)
    try:
        with path.open(encoding="utf8") as stream:
            header = json.loads(next(stream))
    except (OSError, ValueError, StopIteration):
        raise DPEError("session: invalid private session") from None
    bind_access(db, access, external=header.get("external", False))
    safe = [filtered(db, record) for record in records]
    audit(db, access, "session export", sid, [path.name], external=header.get("external", False))
    return {"subject_id": sid, "viewer_key": access.viewer_key, "turns": safe}
