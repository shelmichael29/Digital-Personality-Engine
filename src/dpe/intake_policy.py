import csv
import json
import re
from contextlib import contextmanager
from pathlib import Path

from dpe.db.connection import insert
from dpe.errors import DPEError
from dpe.db.anchors import count_document, overlap
from dpe.retrieval.guards import VISIBLE_SOURCE
from dpe.ingest.fingerprint import signature, signature3, similar
from dpe.ingest.normalize import decode, normalize, read_bytes
from dpe.models import Rights
from dpe.urls import normalize_url


@contextmanager
def transaction(db):
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.commit()
    except Exception:
        db.rollback()
        raise


def csv_rows(path, required, optional=()):
    try:
        with Path(path).open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream, strict=True)
            fields = reader.fieldnames or []
            if (len(fields) != len(set(fields)) or set(required) - set(fields)
                    or set(fields) - set(required) - set(optional)):
                raise DPEError(f"{path}: invalid header; expected {', '.join(required)}")
            rows = list(reader)
            if any(None in row or None in row.values() for row in rows):
                raise DPEError(f"{path}: row width differs from header")
            return rows
    except (OSError, ValueError, csv.Error) as exc:
        raise DPEError(f"{path}: {exc}") from exc


def url_value(value):
    try:
        return normalize_url(value)
    except ValueError as exc:
        raise DPEError(f"url: {exc}") from exc


def source_urls(source):
    urls = {}
    for value in source.get("alt_urls", []):
        urls[url_value(value)] = "alt"
    if source.get("url"):
        urls[url_value(source["url"])] = "canonical"
    return urls


def reserve(db, subject, path, files=None):
    rows = csv_rows(path, "source_key sha256 date_value reason_selected reserved_on reserved_by".split(), ["url"])
    with transaction(db):
        for row in rows:
            key = row["source_key"]
            if not key or key in {".", ".."} or "/" in key or "\\" in key:
                raise DPEError(f"{path}: invalid source_key")
            sha = row["sha256"].lower() or None
            if sha and not re.fullmatch("[a-f0-9]{64}", sha):
                raise DPEError(f"{key}: invalid sha256")
            fingerprint = three = count = None
            if files:
                candidate = (Path(files) / key / "transcript.txt").resolve()
                if not candidate.is_relative_to(Path(files).resolve()):
                    raise DPEError(f"{key}: file outside holdout directory")
                if candidate.is_file():
                    body = normalize(decode(read_bytes(candidate), key))
                    fingerprint = signature(body)
                    three, count = signature3(body)
            url = url_value(row["url"]) if row.get("url") else None
            old = db.execute("SELECT * FROM holdouts WHERE subject_id=? AND source_key=?", (subject,key)).fetchone()
            signals = {"sha256": sha, "url": url, "minhash": fingerprint, "minhash3": three, "shingles3": count}
            if old:
                for field, value in signals.items():
                    if field == "minhash3" and value and old[field] and (old[field].startswith("[") or '"positions"' not in old[field]):
                        old_data = json.loads(old[field])
                        if (old_data if isinstance(old_data,list) else old_data["sketch"]) == json.loads(value)["sketch"]:
                            db.execute("UPDATE holdouts SET minhash3=? WHERE id=?", (value,old["id"]))
                            continue
                    if value and old[field] and old[field] != value:
                        raise DPEError(f"{key}: conflicting registered {field}")
                    if value and not old[field]:
                        db.execute(f"UPDATE holdouts SET {field}=? WHERE id=?", (value,old["id"]))
                continue
            insert(db, "holdouts", subject_id=subject, source_key=key, date_value=row["date_value"],
                   reason=row["reason_selected"], reserved_on=row["reserved_on"], reserved_by=row["reserved_by"],
                   **signals)
        # Evaluate against the existing counts before replacing the subject's census.
        visible = list(db.execute(f"""SELECT d.minhash3 FROM documents d JOIN sources s ON s.id=d.source_id
                           WHERE s.subject_id=? AND {VISIBLE_SOURCE}""",(subject,)))
        db.execute("DELETE FROM passage_anchor_counts WHERE subject_id=?",(subject,))
        for (signature_value,) in visible:
            count_document(db,subject,signature_value)
    return {"registered": len(rows)}


def holdout_signal(rows, key, urls=(), hashes=(), minhash=None, three=None, count=None, db=None):
    for row in rows:
        if row["source_key"] == key:
            return f"source_key ({row['source_key']})"
        if row["url"] and row["url"] in urls:
            return f"url ({row['source_key']})"
        if row["sha256"] and row["sha256"] in hashes:
            return f"sha256 ({row['source_key']})"
        if similar(minhash, row["minhash"]):
            return f"minhash ({row['source_key']})"
        signal = overlap(db,row["subject_id"],three,count,row["minhash3"],row["shingles3"]) if three else None
        if signal:
            return f"{signal} ({row['source_key']})"
    return None


def rights_file(path):
    result = {}
    for row in csv_rows(path, "source_key rights_status rights_note redistributable".split()):
        key = row.pop("source_key")
        flag = row["redistributable"].lower()
        if key in result or not key or row["rights_status"] not in list(Rights) or not row["rights_note"].strip():
            raise DPEError(f"{path}: {key}: invalid or repeated rights entry")
        if flag not in ("true", "false", "1", "0"):
            raise DPEError(f"{path}: {key}: redistributable must be boolean")
        row["redistributable"] = flag in ("true", "1")
        result[key] = row
    return result


def change_rights(db, sid, old, status, note, redistributable, origin):
    if not note.strip() or status not in list(Rights):
        raise DPEError(f"source {sid}: invalid rights status or empty note")
    if old and (old["rights_status"],old["rights_note"],old["redistributable"]) == (status,note,redistributable):
        return
    db.execute("UPDATE sources SET rights_status=?,rights_note=?,redistributable=? WHERE id=?",
               (status,note,redistributable,sid))
    insert(db, "rights_events", source_id=sid, old_status=old["rights_status"] if old else None,
           new_status=status, old_redistributable=old["redistributable"] if old else None,
           new_redistributable=redistributable, note=note, origin=origin)


def tag_slug(value):
    name = re.sub(r"[^a-z0-9]+", "-", value.strip().lower()).strip("-")
    if not 1 <= len(name) <= 40:
        raise DPEError(f"tag {value!r}: expected 1 to 40 slug characters")
    return name


def tag_id(db, subject, value):
    name = tag_slug(value)
    db.execute("INSERT OR IGNORE INTO tags(subject_id,name) VALUES(?,?)", (subject,name))
    return db.execute("SELECT id FROM tags WHERE subject_id=? AND name=?", (subject,name)).fetchone()[0]


def apply_tags(db, subject, source_id, names, origin):
    for name in names:
        tid = tag_id(db, subject, name)
        db.execute("INSERT OR IGNORE INTO source_tags VALUES(?,?,?)", (source_id,tid,origin))
