"""Durable tombstone intents, idempotent deletion and integrity verification."""

import hashlib
import json
import os
import shutil
from contextlib import closing
from pathlib import Path

from dpe.db.connection import advance_recording_id, insert, now
from dpe.errors import DPEError, IntegrityFailure
from dpe.eval.storage import atomic_text, canonical, identifier, inside, locked, read_json, read_records
from dpe.intake_policy import transaction

from .access import audit, require_access
from .storage import configured_paths, private_path


def hash_record(record):
    return hashlib.sha256(canonical(record).encode()).hexdigest()


def read_ledger(path):
    rows, completed, head = [], set(), None
    try:
        with path.open(encoding="utf8") as stream:
            for line in stream:
                if not line.endswith("\n"):
                    raise ValueError
                record = json.loads(line)
                if canonical(record) + "\n" != line:
                    raise ValueError
                if record.get("state") == "pending":
                    if rows and rows[-1]["seq"] not in completed:
                        raise ValueError
                    if record["seq"] != len(rows) + 1 or record["prev_sha256"] != head:
                        raise ValueError
                    if record["kind"] not in {"recording", "revoke", "person", "restore_without_ledger"}:
                        raise ValueError
                    rows.append(record)
                    head = hash_record(record)
                elif record.get("state") == "complete":
                    if not rows or record != {"state": "complete", "seq": rows[-1]["seq"], "sha256": head}:
                        raise ValueError
                    if record["seq"] in completed:
                        raise ValueError
                    completed.add(record["seq"])
                else:
                    raise ValueError
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        raise IntegrityFailure("deletion ledger: missing file or invalid chain") from None
    return rows, completed


def append(path, record):
    with path.open("a", encoding="utf8") as stream:
        stream.write(canonical(record) + "\n")
        stream.flush()
        os.fsync(stream.fileno())


def completed_record(record):
    return dict(state="complete", seq=record["seq"], sha256=hash_record(record))


def verify_head(db, rows, completed, *, allow_pending=False):
    vault = db.execute("SELECT ledger_seq,ledger_sha256,vault_instance FROM vault").fetchone()
    if any(record.get("vault_instance") != vault["vault_instance"] for record in rows):
        raise IntegrityFailure("deletion ledger: intent belongs to another vault")
    table = db.execute("SELECT seq,sha256,record FROM deletion_ledger ORDER BY seq").fetchall()
    expected = [(r["seq"], hash_record(r), canonical(r)) for r in rows[:len(table)]]
    if ([tuple(r) for r in table] != expected or vault["ledger_seq"] != len(table)
            or vault["ledger_sha256"] != (expected[-1][1] if expected else None)):
        raise IntegrityFailure("deletion ledger: file and database heads disagree")
    missing = {r["seq"] for r in rows} - completed
    if missing and not allow_pending:
        raise IntegrityFailure("deletion ledger: pending deletion; run dpe vault repair")
    if set(range(1, len(table) + 1)) | missing != set(range(1, len(rows) + 1)):
        raise IntegrityFailure("deletion ledger: file and database lengths disagree")
    if not missing and len(rows) != len(table):
        raise IntegrityFailure("deletion ledger: file and database lengths disagree")
    return missing


def paths(db, db_path):
    vault = db.execute("SELECT * FROM vault").fetchone()
    media, ledger = configured_paths(db_path, vault)
    private_path(ledger)
    private_path(media, directory=True)
    return media, ledger


def sessions_to_update(db_path, source_refs, segment_refs, exchange_refs):
    root = Path(db_path).resolve().parent
    out = []
    for path in sorted((root / "sessions").glob("*/*.jsonl")):
        inside(root, path.relative_to(root))
        records = session_records(path)
        if any(matches(r, source_refs, segment_refs, exchange_refs) for r in records[1:]):
            out.append(path.relative_to(root).as_posix())
    return out


def session_records(path):
    try:
        return [json.loads(line) for line in path.read_text(encoding="utf8").splitlines()]
    except (OSError, ValueError):
        raise DPEError("deletion: unreadable session file") from None


def matches(record, sources, segments, exchanges):
    return any((item.get("kind") == "segment" and item.get("db_id") in segments)
               or (item.get("kind") == "exchange" and item.get("db_id") in exchanges)
               or item.get("source_id") in sources for item in [*record.get("evidence", []), *record.get("evidence_refs", [])])


def source_ids(db, sid, key):
    return [row[0] for row in db.execute("SELECT id FROM sources WHERE subject_id=? AND source_key=?", (sid, key))]


def eval_run_path(db_path, sid, relative):
    root = Path(db_path).resolve().parent
    parts = Path(relative).parts
    regular = len(parts) == 4 and parts[:3] == ("eval", identifier(sid), "runs")
    bench = len(parts) >= 2 and parts[:2] == ("eval", "asr")
    if not regular and not bench:
        raise IntegrityFailure("deletion ledger: invalid evaluation run path")
    for component in parts:
        identifier(component)
    path = inside(root, *parts)
    if path != path.resolve():
        raise IntegrityFailure("deletion ledger: unsafe evaluation run path")
    return path


def affected_runs(db_path, record):
    sid = record["subject_id"]
    if not sid:
        return []
    root = Path(db_path).resolve().parent
    directory = inside(root, "eval", identifier(sid), "runs")
    refs = {kind: set(record[plural]) for kind, plural in
            (("source", "sources"), ("segment", "segments"), ("exchange", "exchanges"))}
    hashes = set(record["content_sha256"])
    keys = set(record.get("affected_source_keys", []))
    if record["kind"] == "recording":
        keys.add(record["key"])

    def references(value):
        if isinstance(value, list):
            return any(references(element) for element in value)
        if not isinstance(value, dict):
            return False
        return (value.get("db_id") in refs.get(value.get("kind"), ())
                or value.get("source_key") in keys
                or value.get("source_id") in refs["source"]
                or value.get("segment_id") in refs["segment"]
                or value.get("contamination_segment_id") in refs["segment"]
                or value.get("ref") in refs["segment"]
                or value.get("exchange_id") in refs["exchange"]
                or value.get("content_sha256") in hashes or value.get("content_hash") in hashes
                or any(references(child) for child in value.values()))

    affected = []
    for run in sorted(directory.glob("*")):
        if not run.is_dir():
            continue
        rel = run.relative_to(root).as_posix()
        eval_run_path(db_path, sid, rel)
        manifest = inside(run, "manifest.json")
        try:
            data = read_json(manifest)
            # Earlier personal baselines have no provenance for the exported prompt.
            legacy = "prompt_only" in data.get("systems", []) and "prompt_only_refs" not in data
            hit = legacy or references(data.get("prompt_only_refs", []))
            for name in ("items.jsonl", "responses.jsonl", "fabrication_log.jsonl"):
                artifact = inside(run, name)
                if not hit and artifact.exists():
                    hit = references(read_records(artifact)[1])
        except DPEError:
            # Partial or damaged artifacts cannot establish independent provenance.
            hit = True
        if hit:
            affected.append(rel)
    asr_root = inside(root, "eval", "asr")
    asr_dirs = {path.parent for pattern in ("report.json", "score.json", "*.hyp.json")
                for path in asr_root.rglob(pattern)}
    for directory in sorted(asr_dirs):
        relative = directory.relative_to(root).as_posix()
        eval_run_path(db_path, sid, relative)
        hypotheses = {path.name for path in directory.glob("*.hyp.json")}
        for filename in ("report.json", "score.json"):
            path = directory / filename
            if not path.exists():
                continue
            try:
                recordings = read_json(path)["recordings"]
                hit = any(row["subject_id"] == sid and (
                    row["recording_key"] == record["key"] if record["kind"] == "recording" else
                    any(p.get("person_key") == record["key"] for p in row["declared_participants"]))
                    for row in recordings)
                if filename == "report.json":
                    hypotheses.difference_update(row["recording_key"] + ".hyp.json" for row in recordings)
            except (DPEError, KeyError, TypeError, AttributeError):
                hit = True
            if hit:
                affected.append(relative)
                break
        else:
            # A hypothesis lacking its bench manifest cannot establish which people it contains.
            if hypotheses:
                affected.append(relative)
    return affected


def affected_staging(db_path, record):
    sid = record["subject_id"]
    if not sid:
        return []
    root = Path(db_path).resolve().parent
    directory = inside(root, "staging", identifier(sid))
    found = []
    for package in sorted(directory.glob("*")):
        if not package.is_dir():
            continue
        try:
            manifest = read_json(inside(package, "recording.json"))
            declared = manifest.get("declared_participants", manifest["participants"])
            affected = (record["kind"] == "recording" and manifest["recording_key"] == record["key"]
                        or record["kind"] in {"person", "revoke"}
                        and any(p["person_key"] == record["key"] for p in declared))
        except DPEError:
            affected = True
        if affected:
            found.append(package.relative_to(root).as_posix())
    return found


def staged_path(db_path, record, rel):
    parts = Path(rel).parts
    if len(parts) != 3 or parts[:2] != ("staging", identifier(record["subject_id"])):
        raise IntegrityFailure("deletion ledger: invalid staging path")
    identifier(parts[2])
    root = Path(db_path).resolve().parent
    return inside(root, *parts)


def plan(db, db_path, kind, sid, key, reason, access, scope=None):
    if not reason or not reason.strip():
        raise DPEError("deletion: a reason is required")
    sources, segment_rows, exchange_refs, assets = [], [], [], []
    if kind == "recording":
        sources = source_ids(db, sid, key)
        if sources:
            segment_rows = db.execute("SELECT id,content_hash FROM segments WHERE source_id=?", (sources[0],)).fetchall()
            assets = db.execute("SELECT sha256,rel_path FROM media_assets WHERE source_id=?", (sources[0],)).fetchall()
        elif not inside(Path(db_path).resolve().parent, "staging", identifier(sid), identifier(key)).is_dir():
            raise DPEError("recording unavailable")
    elif kind in {"person", "revoke"}:
        person = db.execute("SELECT id FROM persons WHERE subject_id=? AND person_key=?", (sid, key)).fetchone()
        if not person:
            raise DPEError("person unavailable")
        if kind == "person" and db.execute("SELECT is_subject FROM persons WHERE id=?", (person[0],)).fetchone()[0]:
            raise DPEError("delete the personal subject's recordings before removing its subject person")
        if kind == "person" and db.execute("SELECT role FROM viewers WHERE viewer_key=?", (key,)).fetchone():
            if db.execute("SELECT role FROM viewers WHERE viewer_key=?", (key,)).fetchone()[0] == "owner" and not db.execute(
                    "SELECT 1 FROM viewers WHERE viewer_key<>? AND role='owner'", (key,)).fetchone():
                raise DPEError("last owner cannot be removed")
        segment_rows = db.execute("""SELECT g.id,g.content_hash FROM segments g JOIN speakers v ON v.id=g.speaker_id
                                   WHERE v.person_id=?""", (person[0],)).fetchall()
        assets = db.execute("""SELECT DISTINCT a.sha256,a.rel_path FROM media_assets a
                WHERE a.source_id IN (SELECT source_id FROM speakers WHERE person_id=?)""", (person[0],)).fetchall()
    if kind in {"revoke", "person"} and assets:
        hashes = sorted({row["sha256"] for row in assets})
        assets = [row for sha in hashes for row in db.execute(
            "SELECT DISTINCT sha256,rel_path FROM media_assets WHERE sha256=?", (sha,))]
    segments = [row["id"] for row in segment_rows]
    for seg in segments:
        exchange_refs.extend(r[0] for r in db.execute("""SELECT x.id FROM exchanges x JOIN segments g
            ON g.document_id=x.document_id JOIN segments first ON first.id=x.prompt_first_segment
            JOIN segments last ON last.id=x.answer_last_segment
            WHERE g.id=? AND g.ordinal BETWEEN first.ordinal AND last.ordinal""", (seg,)))
    instance = db.execute("SELECT vault_instance FROM vault").fetchone()[0]
    record = dict(kind=kind, subject_id=sid, key=key, reason=reason, at=now(), scope=scope, vault_instance=instance,
                actor=access.viewer_key, role=access.role, trust=access.trust, sources=sources, segments=segments,
                exchanges=sorted(set(exchange_refs)), content_sha256=sorted({row["content_hash"] for row in segment_rows}),
                media_sha256=sorted({row["sha256"] for row in assets}),
                media_paths=sorted({row["rel_path"] for row in assets}),
                sessions=sessions_to_update(db_path, sources, segments, exchange_refs))

    record["affected_source_keys"] = sorted({row[0] for seg in segments for row in db.execute(
        "SELECT s.source_key FROM sources s JOIN segments g ON s.id=g.source_id WHERE g.id=?", (seg,))})
    record["eval_runs"] = affected_runs(db_path, record)
    record["staging"] = affected_staging(db_path, record)
    affected_sources = set(sources)
    affected_sources.update(row[0] for seg in segments for row in db.execute("SELECT source_id FROM segments WHERE id=?", (seg,)))
    record["transcription_runs"] = [row[0] for source in sorted(affected_sources) for row in
                                    db.execute("SELECT id FROM transcription_runs WHERE source_id=?", (source,))]
    return record


def delete_refs(db, table, column, ids):
    db.executemany(f"DELETE FROM {table} WHERE {column}=?", [(ident,) for ident in ids])


def erase_sql(db, record):
    sources, segments, exchanges = record["sources"], record["segments"], record["exchanges"]
    transcription_ids = record.get("transcription_runs", [])
    if transcription_ids:
        high = max(transcription_ids)
        updated = db.execute("UPDATE sqlite_sequence SET seq=MAX(seq,?) WHERE name='transcription_runs'", (high,))
        if not updated.rowcount:
            db.execute("INSERT INTO sqlite_sequence(name,seq) VALUES('transcription_runs',?)", (high,))
    for table, refs in (("sources", sources), ("segments", segments), ("exchanges", exchanges)):
        if refs:
            advance_recording_id(db, table, max(refs))
    for ident in segments:
        db.execute("""UPDATE principles SET review_state='unreviewed' WHERE id IN
            (SELECT principle_id FROM principle_evidence WHERE segment_id=?)""", (ident,))
        db.execute("UPDATE segments SET duplicate_of=NULL WHERE duplicate_of=?", (ident,))
    for ident in sources:
        db.execute("""UPDATE principles SET review_state='unreviewed' WHERE id IN
            (SELECT principle_id FROM principle_evidence WHERE source_id=?)""", (ident,))
        db.execute("""UPDATE documents SET duplicate_of=NULL WHERE duplicate_of IN
            (SELECT id FROM documents WHERE source_id=?)""", (ident,))
        for field in ("doc_a", "doc_b"):
            db.execute(f"DELETE FROM possible_duplicates WHERE {field} IN (SELECT id FROM documents WHERE source_id=?)",
                       (ident,))
    delete_refs(db, "transcription_runs", "id", record.get("transcription_runs", []))
    delete_refs(db, "principle_evidence", "segment_id", segments)
    delete_refs(db, "principle_evidence", "source_id", sources)
    delete_refs(db, "exchange_tags", "exchange_id", exchanges)
    delete_refs(db, "exchanges", "id", exchanges)
    delete_refs(db, "segments", "id", segments)
    for table in ("documents", "speakers", "rights_events", "source_tags", "source_metadata", "source_urls"):
        delete_refs(db, table, "source_id", sources)
    delete_refs(db, "sources", "id", sources)
    if record["kind"] in {"revoke", "person"}:
        for sha in record["media_sha256"]:
            db.execute("UPDATE media_assets SET state='redacted' WHERE sha256=?", (sha,))
        insert(db, "consent_events", subject_id=record["subject_id"], person_key=record["key"],
               scope=record["scope"] or "retention", action="revoke", method="in_app",
               recorded_by=record["actor"], at=record["at"], note=record["reason"])
        if record["kind"] == "person":
            db.execute("DELETE FROM persons WHERE subject_id=? AND person_key=?",
                       (record["subject_id"], record["key"]))
            db.execute("DELETE FROM viewers WHERE viewer_key=?", (record["key"],))


def redact_access_log(db, record):
    sid = record["subject_id"]
    if not sid:
        return
    marker = f'tombstone:{record["seq"]}'
    private_commands = {"search", "ask", "sources", "source clip", "quarantine list",
                        "quarantine resolve", "exchange show", "evidence list"}
    refs = set(record["segments"]) | set(record["exchanges"])
    db.create_function("dpe_log_redact", 0, lambda: 1)
    try:
        for row in db.execute("SELECT id,command,refs FROM access_log WHERE subject_id=?", (sid,)).fetchall():
            original = json.loads(row["refs"])
            deleted = refs if row["command"] in private_commands else {record["key"]}
            if row["command"].startswith(("recording transcribe", "recording assign-speakers", "recording staging", "asr bench", "asr score")):
                deleted = set(deleted) | set(record.get("affected_source_keys", []))
                deleted.update(Path(rel).name for rel in record.get("staging", []))
            updated = [marker if ref in deleted else ref for ref in original]
            if updated != original:
                db.execute("UPDATE access_log SET refs=? WHERE id=?", (canonical(updated), row["id"]))
    finally:
        db.create_function("dpe_log_redact", 0, lambda: 0)


def apply_database(db, record):
    if db.execute("SELECT 1 FROM deletion_ledger WHERE seq=?", (record["seq"],)).fetchone():
        return
    with transaction(db):
        erase_sql(db, record)
        redact_access_log(db, record)
        head = hash_record(record)
        insert(db, "deletion_ledger", seq=record["seq"], sha256=head, record=canonical(record))
        db.execute("UPDATE vault SET ledger_seq=?,ledger_sha256=?", (record["seq"], head))
        insert(db, "access_log", at=record["at"], viewer_key=record["actor"], role=record["role"],
               trust=record["trust"], command="delete " + record["kind"], subject_id=record["subject_id"],
               refs=canonical([f'tombstone:{record["seq"]}']))


def redact_sessions(db_path, record):
    root = Path(db_path).resolve().parent
    replacement = f'[redacted: {record["seq"]}]'
    # An older backup can contain sessions that were later renamed or removed.
    restored = sessions_to_update(db_path, record["sources"], record["segments"], record["exchanges"])
    for rel in sorted(set(record["sessions"]) | set(restored)):
        path = inside(root, rel)
        if not path.exists():
            continue
        rows = session_records(path)
        for row in rows[1:]:
            if matches(row, record["sources"], record["segments"], record["exchanges"]):
                row.update(question=replacement, answer=replacement, evidence=[], checks={}, redacted=record["seq"])
                for field in ("quotes", "failures", "evidence_ids", "evidence_refs"):
                    row.pop(field, None)
        atomic_text(path, "\n".join(canonical(row) for row in rows) + "\n")


def finish(db, db_path, media, ledger, record):
    apply_database(db, record)
    for rel in record["media_paths"]:
        if not db.execute("SELECT 1 FROM media_assets WHERE rel_path=? AND state='present'", (rel,)).fetchone():
            inside(media, rel).unlink(missing_ok=True)
    redact_sessions(db_path, record)
    for rel in set(record.get("staging", [])) | set(affected_staging(db_path, record)):
        directory = staged_path(db_path, record, rel)
        if directory.exists():
            shutil.rmtree(directory)
    for rel in set(record.get("eval_runs", [])) | set(affected_runs(db_path, record)):
        run = eval_run_path(db_path, record["subject_id"], rel)
        if run.exists():
            shutil.rmtree(run)
    append(ledger, completed_record(record))


def erase(db, db_path, kind, sid, key, reason, access, scope=None):
    require_access(db, access, admin=True)
    media, ledger = paths(db, db_path)
    with locked(ledger.parent):
        rows, completed = read_ledger(ledger)
        verify_head(db, rows, completed)
        record = plan(db, db_path, kind, sid, key, reason, access, scope)
        record.update(state="pending", seq=len(rows) + 1, prev_sha256=hash_record(rows[-1]) if rows else None)
        append(ledger, record)
        finish(db, db_path, media, ledger, record)

    return {"tombstone": record["seq"]}


def repair(db, db_path, access):
    require_access(db, access, admin=True)
    media, ledger = paths(db, db_path)
    repaired = []
    with locked(ledger.parent):
        rows, completed = read_ledger(ledger)
        pending = verify_head(db, rows, completed, allow_pending=True)
        for record in rows:
            if record["seq"] in pending:
                finish(db, db_path, media, ledger, record)
                repaired.append(record["seq"])
        if repaired:
            audit(db, access, "vault repair", refs=repaired)
    return {"repaired": repaired}


def check_ledger(db, db_path):
    media, ledger = paths(db, db_path)
    rows, completed = read_ledger(ledger)
    verify_head(db, rows, completed)
    for record in rows:
        if record["kind"] == "recording" and source_ids(db, record["subject_id"], record["key"]):
            raise IntegrityFailure("deletion ledger: deleted recording is present")
        for rel in record.get("staging", []):
            if staged_path(db_path, record, rel).exists():
                raise IntegrityFailure("deletion ledger: deleted staged package is present")
        for rel in record.get("eval_runs", []):
            if eval_run_path(db_path, record["subject_id"], rel).exists():
                raise IntegrityFailure("deletion ledger: deleted evaluation run is present")
        for ident in record.get("transcription_runs", []):
            if db.execute("SELECT 1 FROM transcription_runs WHERE id=?", (ident,)).fetchone():
                raise IntegrityFailure("deletion ledger: deleted transcription provenance is present")
        for ident in record["segments"]:
            if db.execute("SELECT 1 FROM segment_words WHERE segment_id=?", (ident,)).fetchone():
                raise IntegrityFailure("deletion ledger: deleted segment words are present")
            row = db.execute("SELECT content_hash FROM segments WHERE id=?", (ident,)).fetchone()
            if row and row[0] in record["content_sha256"]:
                raise IntegrityFailure("deletion ledger: deleted segment is present")
        for rel in record["media_paths"]:
            present = db.execute("SELECT 1 FROM media_assets WHERE rel_path=? AND state='present'", (rel,)).fetchone()
            if inside(media, rel).exists() and (not present or record["kind"] in {"revoke", "person"}):
                raise IntegrityFailure("deletion ledger: deleted or redacted audio file is present")
    return rows


def backup_database(db, target):
    import sqlite3

    private_path(target, create=True)
    with closing(sqlite3.connect(target)) as destination:
        db.backup(destination)
