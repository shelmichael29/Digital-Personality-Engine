from dpe.recording.readers import caption_segments
import json
from dpe.warnings import warn
from pathlib import Path

from dpe.db.connection import import_run, insert, now, subject
from dpe.errors import DPEError
from dpe.db.anchors import count_document
from dpe.intake_policy import apply_tags, change_rights, holdout_signal, source_urls
from .exchanges import build_exchanges
from .fingerprint import AUTO_DUPLICATE, POSSIBLE_DUPLICATE, scores, signature, signature3, similar
from .manifest import normalized_date, validate
from .normalize import decode, digest, normalize, read_bytes
from .readers import spans


def source_values(manifest):
    values = dict(manifest["source"])
    values.pop("alt_urls", None)
    values.pop("topics", None)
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


def local_import(db, path, dry=False, update=False, limit=1200, *, rights=None, catalog=None, expected_subject=None):
    path = Path(path)
    with import_run(db, "local_import", path, dry) as (run, result):
        raw = read_bytes(path)
        result["input_sha256"] = digest(raw)
        try:
            m = validate(raw, path, rights=rights)
            if expected_subject is not None and m["subject_id"] != expected_subject:
                raise DPEError("subject_id: differs from requested subject")
            if limit < 1:
                raise DPEError("max-chars: must be positive")
            subject(db, m["subject_id"])
            values = source_values(m)
            key = values["source_key"]
            urls = source_urls(m["source"])
            if catalog:
                catalog_identity = {"url": catalog["url"], "alt_urls": [
                    value.strip() for value in catalog["alt_urls"].split(";") if value.strip()
                ]}
                for url, kind in source_urls(catalog_identity).items():
                    if not urls or kind == "canonical" and "canonical" not in urls.values():
                        urls.setdefault(url, kind)
                    else:
                        urls.setdefault(url, "alt")
            reserved = list(db.execute("SELECT * FROM holdouts WHERE subject_id=?", (m["subject_id"],)))
            def guard(hashes=(), fingerprint=None, three=None, count=None):
                signal = holdout_signal(reserved, key, urls, hashes, fingerprint, three, count, db=db)
                if signal:
                    raise DPEError(f"{key}: holdout refused by {signal}")
            guard()
            basis = values.get("speaker_basis")
            if m["manifest_version"] == 1:
                if any(f["format"] == "transcript" for f in m["files"]):
                    basis = values["speaker_basis"] = "labeled"
                values["authored_by_subject"] = values["source_type"] in (
                    "book","book_excerpt","article","biography","research_paper")
            if basis == "unlabeled":
                warn(key, "unlabeled speakers; every turn has low confidence")
            values["canonical_url"] = next((u for u,k in urls.items() if k == "canonical"), None)
            for url in urls:
                conflict = db.execute("""SELECT s.source_key FROM source_urls u JOIN sources s ON s.id=u.source_id
                    WHERE u.subject_id=? AND u.url=? AND s.source_key<>?""", (m["subject_id"],url,key)).fetchone()
                if conflict:
                    raise DPEError(f"url {url} already belongs to source {conflict[0]}")
            old = db.execute("SELECT * FROM sources WHERE subject_id=? AND source_key=?",
                             (m["subject_id"], values["source_key"])).fetchone()
            sid = old["id"] if old else insert(db, "sources", **values)
            for url, kind in urls.items():
                db.execute("INSERT OR IGNORE INTO source_urls(subject_id,source_id,url,kind) VALUES(?,?,?,?)",
                           (m["subject_id"],sid,url,kind))
            if not old or any(old[k] != values[k] for k in ("rights_status","rights_note","redistributable")):
                change_rights(db,sid,old,values["rights_status"],values["rights_note"],values["redistributable"],
                              "rights_file" if rights else "manifest")
            apply_tags(db, m["subject_id"], sid, m["source"].get("topics", []), "manifest")
            if catalog:
                apply_tags(db, m["subject_id"], sid, filter(None, catalog["topics"].split(";")), "catalog")
                fields = "duration_min word_count asr_tool obtained_on obtained_from rights_terms_seen completeness".split()
                metadata = {k: catalog[k] or None for k in fields}
                db.execute("INSERT OR REPLACE INTO source_metadata(source_id,catalog_row_json," +
                           ",".join(fields) + ") VALUES(?,?,?,?,?,?,?,?,?)",
                           (sid,json.dumps(catalog,sort_keys=True),*metadata.values()))
            counts = result["counts"] = dict(sources=int(old is None), documents=0, segments=0)
            for file in m["files"]:
                p = path.parent / file["path"]
                data = read_bytes(p)
                text = normalize(decode(data, p.name))
                sha = digest(text)
                fingerprint = signature(text)
                three, count = signature3(text)
                raw_sha = digest(data)
                guard((sha,raw_sha), fingerprint, three, count)
                if db.execute("SELECT 1 FROM documents WHERE source_id=? AND sha256=?",
                              (sid, sha)).fetchone():
                    continue
                if old and not update:
                    raise DPEError(f"source_key {values['source_key']}: new document requires --update-source")
                labels = speaker_ids(db, sid, m.get("speakers", {}))
                doc = insert(db, "documents", source_id=sid, original_filename=p.name,
                             media_format=file["format"], language=file.get("language", "en"),
                             sha256=sha, byte_size=len(data), transcript_method=file["transcript_method"],
                             import_run_id=run, minhash=fingerprint, minhash3=three, shingles3=count, raw_sha256=raw_sha)
                count_document(db,m["subject_id"],three)
                counts["documents"] += 1
                segment_text = text
                if file.get("caption_format"):
                    segment_text, segments = caption_segments(text, file["caption_format"], labels,
                                                              file["transcript_method"], limit,
                                                              unlabeled=basis == "unlabeled")
                else:
                    segments = spans(text, file, labels, limit, p.name, unlabeled=basis == "unlabeled")
                for ordinal, span in enumerate(segments, 1):
                    body = segment_text[span.start:span.end]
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
                           locator=span.locator, attribution_confidence='low' if basis == 'unlabeled' else span.confidence,
                           content_hash=h, duplicate_of=dup[0] if dup else None,
                           word_count=len(body.split()))
                    counts["segments"] += 1
                for other in db.execute("""SELECT d.id,d.minhash3,d.shingles3 FROM documents d
                        JOIN sources s ON s.id=d.source_id WHERE s.subject_id=? AND d.id<?""", (m["subject_id"],doc)):
                    j, c1, c2 = scores(three,count,other["minhash3"],other["shingles3"])
                    if POSSIBLE_DUPLICATE <= j < AUTO_DUPLICATE:
                        insert(db,"possible_duplicates",doc_a=other["id"],doc_b=doc,jaccard3=j,containment=max(c1,c2))
                mark_duplicate(db, doc, m["subject_id"], fingerprint, key)
                if basis == "labeled" and file["format"] == "transcript":
                    build_exchanges(db, sid, doc)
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


def mark_duplicate(db, doc, subject_id, fingerprint, key):
    candidates = db.execute("""SELECT d.id,d.minhash,s.source_key FROM documents d JOIN sources s
        ON s.id=d.source_id WHERE s.subject_id=? AND d.id<>? AND d.duplicate_of IS NULL ORDER BY d.id""",
        (subject_id,doc))
    for other in candidates:
        if not similar(fingerprint, other["minhash"]):
            continue
        def timed(document):
            return db.execute("SELECT 1 FROM segments WHERE document_id=? AND start_ms IS NOT NULL LIMIT 1",
                              (document,)).fetchone() is not None
        kept, duplicate = other["id"], doc
        if timed(doc) and not timed(kept):
            kept, duplicate = doc, kept
            db.execute("UPDATE documents SET duplicate_of=? WHERE duplicate_of=?", (kept,duplicate))
            db.execute("""UPDATE segments SET duplicate_of=NULL WHERE document_id=? AND duplicate_of IN
                          (SELECT id FROM segments WHERE document_id=?)""", (kept,duplicate))
        db.execute("UPDATE documents SET duplicate_of=? WHERE id=?", (kept,duplicate))
        warn(key, f"near-duplicate of {other['source_key']}; keeping document {kept}")
        break
