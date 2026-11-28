import json
from pathlib import Path

from dpe.db.connection import import_run, insert, now, subject
from dpe.errors import DPEError
from .manifest import normalized_date, validate
from .normalize import decode, digest, normalize, read_bytes
from .readers import spans


def source_values(manifest):
    values = dict(manifest["source"])
    value = values.get("date_value")
    values.update(date_precision=normalized_date(value) if value else "unknown",
                  subject_id=manifest["subject_id"], is_holdout=manifest.get("is_holdout", False),
                  acquisition_method="local_import")
    if "identifiers" in values:
        values["identifiers_json"] = json.dumps(values.pop("identifiers"), sort_keys=True)
    return values


def speaker_ids(db, source_id, speakers):
    ids = {}
    for label, info in speakers.items():
        row = db.execute("SELECT * FROM speakers WHERE source_id=? AND label=?",
                         (source_id, label)).fetchone()
        if row and any(row[key] != value for key, value in info.items()):
            raise DPEError(f"speakers.{label}: conflicts with existing attribution")
        ids[label] = row["id"] if row else insert(db, "speakers", source_id=source_id, label=label,
                                                  is_subject=info["role"] == "subject", **info)
    return ids


def local_import(db, path, dry=False, update=False, limit=1200):
    path = Path(path)
    with import_run(db, "local_import", path, dry) as (run, result):
        raw = read_bytes(path)
        result["input_sha256"] = digest(raw)
        try:
            m = validate(raw, path)
            if limit < 1:
                raise DPEError("max-chars: must be positive")
            subject(db, m["subject_id"])
            values = source_values(m)
            old = db.execute("SELECT * FROM sources WHERE subject_id=? AND source_key=?",
                             (m["subject_id"], values["source_key"])).fetchone()
            sid = old["id"] if old else insert(db, "sources", **values)
            counts = result["counts"] = dict(sources=int(old is None), documents=0, segments=0)
            for file in m["files"]:
                p = path.parent / file["path"]
                data = read_bytes(p)
                text = normalize(decode(data, p.name))
                sha = digest(text)
                if db.execute("SELECT 1 FROM documents WHERE source_id=? AND sha256=?",
                              (sid, sha)).fetchone():
                    continue
                if old and not update:
                    raise DPEError(f"source_key {values['source_key']}: new document requires --update-source")
                labels = speaker_ids(db, sid, m.get("speakers", {}))
                doc = insert(db, "documents", source_id=sid, original_filename=p.name,
                             media_format=file["format"], language=file.get("language", "en"),
                             sha256=sha, byte_size=len(data), transcript_method=file["transcript_method"],
                             import_run_id=run)
                counts["documents"] += 1
                for ordinal, span in enumerate(spans(text, file, labels, limit, p.name), 1):
                    body = text[span.start:span.end]
                    h = digest(" ".join(body.lower().split()))
                    speaker_class = None if span.label is None else m["speakers"][span.label]["role"] == "subject"
                    dup = db.execute("""SELECT g.id FROM segments g JOIN sources s ON s.id=g.source_id
                                     LEFT JOIN speakers v ON v.id=g.speaker_id
                                     WHERE s.subject_id=? AND g.content_hash=? AND v.is_subject IS ?
                                     ORDER BY g.id LIMIT 1""",
                                     (m["subject_id"], h, speaker_class)).fetchone()
                    insert(db, "segments", document_id=doc, source_id=sid, ordinal=ordinal,
                           speaker_id=labels.get(span.label), text=body, char_start=span.start,
                           char_end=span.end, start_ms=span.start_ms, end_ms=span.end_ms,
                           page_start=span.page, page_end=span.page, section=span.section,
                           locator=span.locator, attribution_confidence=span.confidence,
                           content_hash=h, duplicate_of=dup[0] if dup else None,
                           word_count=len(body.split()))
                    counts["segments"] += 1
            if old and update and (counts["documents"] or any(old[k] != v for k, v in values.items())):
                assignments = ", ".join(k+"=?" for k in values)
                db.execute(f"UPDATE sources SET {assignments},updated_at=? WHERE id=?",
                           (*values.values(), now(), sid))
            elif not counts["documents"]:
                if old and any(old[k] != v for k, v in values.items()):
                    raise DPEError("source: metadata changes require --update-source")
                result["status"] = "unchanged"
        except DPEError as exc:
            raise DPEError(f"{path.name}: {exc}") from exc
    result["dry_run"] = dry
    return result
