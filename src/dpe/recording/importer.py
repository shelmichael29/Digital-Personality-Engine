"""Import one validated recording at a time under the vault write lock."""

import hashlib
import json
import os
import shutil
import tempfile
from collections import Counter

from dpe.consent.state import current, subject_person
from dpe.db.anchors import count_document
from dpe.db.connection import insert, now, recording_id, subject
from dpe.errors import DPEError
from dpe.eval.storage import locked
from dpe.ingest.exchanges import build_exchanges
from dpe.ingest.fingerprint import signature, signature3
from dpe.ingest.importer import mark_duplicate
from dpe.ingest.normalize import digest
from dpe.ingest.readers import segment_turns
from dpe.intake_policy import holdout_signal, transaction
from dpe.vault.access import audit, require_access
from dpe.vault.ledger import erase, read_ledger, verify_head
from dpe.vault.storage import configured_paths, private_path

from .package import FORMATS, ROLES, load_package, package_directories


def check_audience(db, audience):
    for kind, field in (("groups", "group_key"), ("viewers", "viewer_key")):
        for key in audience[kind]:
            if not db.execute(f"SELECT 1 FROM {kind} WHERE {field}=?", (key,)).fetchone():
                raise DPEError(f"audience.{kind}: unknown key")


def set_audience(db, source, audience):
    check_audience(db, audience)
    db.execute("DELETE FROM source_audience WHERE source_id=?", (source,))
    for kind, field in (("groups", "group_key"), ("viewers", "viewer_key")):
        for key in audience[kind]:
            insert(db, "source_audience", source_id=source, **{field: key})


def check_people(db, sid, labels):
    person = subject_person(db, sid)
    linked, warnings, consent = {}, [], {}
    for label, participant in labels.items():
        key = participant["person_key"]
        if key is None:
            continue
        row = db.execute("SELECT id,is_subject,display_name FROM persons WHERE subject_id=? AND person_key=?",
                         (sid, key)).fetchone()
        if not row or bool(row["is_subject"]) != (participant["role"] == "subject"):
            raise DPEError(f"participants.person_key: {key} does not match the participant role")
        linked[label] = row
        scopes = ("capture", "retention", "persona_use") if row["id"] == person["id"] else ("capture", "retention")
        consent[key] = {}
        for scope in scopes:
            event = current(db, sid, key, scope)
            if not event or event["action"] != "grant":
                if scope == "persona_use":
                    warnings.append(f"{key}: persona_use is inactive")
                    continue
                raise DPEError(f"participants consent: {key} lacks active {scope}")
            consent[key][scope] = event["id"]
    return linked, consent, warnings


def reasons_for(body, turn, turns, threshold):
    reasons = []
    if turn.confidence == "low":
        reasons.append("uncertain_label")
    if turn.asr_confidence is not None and turn.asr_confidence < threshold:
        reasons.append("low_asr_confidence")
    for mark in ("crosstalk", "overlap", "inaudible"):
        if f"[{mark}]" in body.casefold():
            reasons.append(mark)
    if turn.start_ms is not None and turn.end_ms is not None and any(
        other.label != turn.label and other.start_ms is not None and other.end_ms is not None
        and min(turn.end_ms, other.end_ms) - max(turn.start_ms, other.start_ms) > 250 for other in turns
    ):
        reasons.append("overlapping_speech")
    return reasons


def copy_asset(asset, target, created):
    if target.exists():
        private_path(target)
        with target.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != asset["sha256"]:
                raise DPEError("audio: stored asset hash differs")
        return
    private_path(target.parent, directory=True, create=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as stream:
        tmp = target.with_name(os.path.basename(stream.name))
        try:
            with asset["path"].open("rb") as original:
                shutil.copyfileobj(original, stream)
            stream.flush()
            os.fsync(stream.fileno())
            with tmp.open("rb") as saved:
                if hashlib.file_digest(saved, "sha256").hexdigest() != asset["sha256"]:
                    raise DPEError("audio: file changed during import")
            stream.close()
            tmp.replace(target)
            created.append(target)
        finally:
            tmp.unlink(missing_ok=True)


def record_one(db, package, sid, root, access, threshold, *, dry=False):
    require_access(db, access, admin=True)
    if subject(db, sid).get("subject_kind") != "personal":
        raise DPEError("recording import requires a personal subject")
    data, assets, labels, body, turns, fingerprint = load_package(package)
    if data["subject_id"] != sid:
        raise DPEError("subject_id: package differs from requested subject")
    created = []
    try:
        db.execute("BEGIN IMMEDIATE")
        summary = persist_package(db, data, assets, labels, body, turns, fingerprint, root, package, access,
                                  threshold, created, dry=dry)
        if dry:
            db.rollback()
        else:
            db.commit()
    except BaseException:
        for path in created:
            path.unlink(missing_ok=True)
        db.rollback()
        raise
    return summary


def persist_package(db, data, assets, labels, body, turns, fingerprint, root, package, access,
                    threshold, created, *, dry):
    sid, key = data["subject_id"], data["recording_key"]
    if not db.execute("SELECT 1 FROM viewers WHERE role='owner'").fetchone():
        raise DPEError("recording import requires an owner viewer")
    if db.execute("""SELECT 1 FROM deletion_ledger WHERE json_extract(record,'$.kind')='recording'
                     AND json_extract(record,'$.subject_id')=? AND json_extract(record,'$.key')=?""",
                  (sid, key)).fetchone():
        raise DPEError(f"{key}: recording was deleted")
    linked, consent, warnings = check_people(db, sid, labels)
    check_audience(db, data["audience"])
    existing = db.execute("SELECT id,recording_sha256 FROM sources WHERE subject_id=? AND source_key=?",
                          (sid, key)).fetchone()
    if existing:
        if existing["recording_sha256"] != fingerprint:
            raise DPEError(f"{key}: recording key already has different content")
        if not dry:
            audit(db, access, "recording import unchanged", sid, [key])
        return dict(recording=key, status="unchanged")
    body_hash, minhash = digest(body), signature(body)
    three, ngrams = signature3(body)
    reserved = list(db.execute("SELECT * FROM holdouts WHERE subject_id=?", (sid,)))
    if holdout_signal(reserved, key, hashes=(body_hash, fingerprint), minhash=minhash, three=three, count=ngrams, db=db):
        raise DPEError(f"{key}: holdout refused")
    if any(db.execute("SELECT 1 FROM media_assets WHERE sha256=? AND state='redacted'", (a["sha256"],)).fetchone()
           for a in assets):
        raise DPEError("audio: previously redacted asset")
    captured = data["capture_start_utc"]
    source = insert(db, "sources", id=recording_id(db, "sources"), subject_id=sid, source_key=key, title=key,
                    source_type="personal_recording", rights_status="consented_personal",
                    rights_note=json.dumps(consent, sort_keys=True), speaker_basis=(
                        "single_speaker_verified" if len(labels) == 1 and next(iter(labels.values()))["role"] == "subject"
                        else "labeled"), date_precision="day" if captured else "unknown",
                    recording_date=captured[:10] if captured else None, date_basis="recorded" if captured else "unknown",
                    capture_start_utc=captured, captured_by=data["captured_by"],
                    recording_device_json=json.dumps(data["device"], sort_keys=True),
                    utc_uncertainty_ms=data.get("utc_uncertainty_ms"), device_boot_id=data["device"].get("boot_id"),
                    clock_source=data["clock_source"], coverage="full_text", acquisition_method="local_import",
                    recording_sha256=fingerprint)
    run = insert(db, "import_runs", kind="recording", input_name=key, input_sha256=fingerprint, status="success")
    doc = insert(db, "documents", source_id=source, original_filename=package.joinpath(data["transcript"]["path"]).name,
                 media_format="transcript", language=data["language"], sha256=body_hash,
                 byte_size=len(body.encode()), transcript_method=data["transcript"]["method"], import_run_id=run,
                 minhash=minhash, minhash3=three, shingles3=ngrams)
    set_audience(db, source, data["audience"])
    speakers = {}
    for label, participant in labels.items():
        person = linked.get(label)
        speakers[label] = insert(db, "speakers", source_id=source, label=label,
                                 display_name=person["display_name"] if person else label,
                                 person_id=person["id"] if person else None, role=ROLES[participant["role"]],
                                 is_subject=int(participant["role"] == "subject"))
    media = []
    for asset in assets:
        sha = asset["sha256"]
        filename = f'{sha[:2]}/{sha}.{FORMATS[asset["format"]]}'
        if not dry:
            copy_asset(asset, root / filename, created)
        asset_id = insert(db, "media_assets", subject_id=sid, source_id=source, rel_path=filename,
                          **{field: asset[field] for field in
                             ("sha256", "format", "sample_rate", "channels", "duration_ms", "offset_ms", "playable")})
        for region in asset["regions"]:
            insert(db, "media_regions", asset_id=asset_id, **region)
        media.append((asset_id, asset))
    counts = add_segments(db, sid, source, doc, speakers, labels, body, turns, media, threshold)
    counts.update(media_assets=len(media), recording=key, status="success", warnings=warnings)
    count_document(db, sid, three)
    mark_duplicate(db, doc, sid, minhash, key)
    build_exchanges(db, source, doc, recording=True)
    db.execute("UPDATE import_runs SET counts_json=?,finished_at=? WHERE id=?", (json.dumps(counts), now(), run))
    audit(db, access, "recording import", sid, [key])
    return counts


def add_segments(db, sid, source, doc, speakers, labels, body, turns, media, threshold):
    counts, quarantined = Counter(segments=0, subject_segments=0), Counter()
    for turn in turns:
        reasons = reasons_for(body[turn.start:turn.end], turn, turns, threshold)
        asset_id, offset = None, 0
        if media:
            match = next(((asset_id, asset) for asset_id, asset in media if turn.end_ms <= asset["duration_ms"]), None)
            if not match:
                raise DPEError("transcript timing: turn outside audio duration")
            asset_id, asset = match
            offset = asset["offset_ms"]
        for span in segment_turns(body, [turn], 1200):
            text = body[span.start:span.end]
            is_subject = labels[span.label]["role"] == "subject"
            content_hash = digest(" ".join(text.lower().split()))
            duplicate = db.execute("""SELECT g.id FROM segments g JOIN sources s ON s.id=g.source_id
                JOIN speakers v ON v.id=g.speaker_id WHERE s.subject_id=? AND g.content_hash=?
                AND v.is_subject=? AND v.person_id=(SELECT person_id FROM speakers WHERE id=?)
                ORDER BY g.id LIMIT 1""", (sid, content_hash, int(is_subject), speakers[span.label])).fetchone()
            counts["segments"] += 1
            ident = insert(db, "segments", id=recording_id(db, "segments"), document_id=doc, source_id=source, ordinal=counts["segments"],
                           speaker_id=speakers[span.label], text=text, char_start=span.start, char_end=span.end,
                           start_ms=span.start_ms + offset if span.start_ms is not None else None,
                           end_ms=span.end_ms + offset if span.end_ms is not None else None, locator=span.locator,
                           attribution_confidence="low" if reasons else span.confidence, content_hash=content_hash,
                           word_count=len(text.split()), media_asset_id=asset_id, asr_confidence=span.asr_confidence,
                           duplicate_of=duplicate[0] if duplicate else None)
            if reasons:
                insert(db, "quarantine", segment_id=ident, reasons=json.dumps(reasons))
                quarantined.update(reasons)
            elif is_subject:
                counts["subject_segments"] += 1
    return dict(counts, quarantined=dict(quarantined))


def execute(db, args, path, access, vault):
    if args.action == "delete":
        return erase(db, path, "recording", args.subject, args.key, args.reason, access)
    if args.action == "audience":
        require_access(db, access, admin=True)
        with transaction(db):
            row = db.execute("SELECT id FROM sources WHERE source_key=? AND subject_id=?",
                             (args.key, args.subject)).fetchone()
            if not row:
                raise DPEError("recording unavailable")
            set_audience(db, row[0], {kind: list(filter(None, getattr(args, kind).split(",")))
                                      for kind in ("groups", "viewers")})
            audit(db, access, "recording audience", args.subject, [args.key])
        return {"recording": args.key}
    root, ledger = configured_paths(path, vault)
    private_path(root, directory=True)
    if not 0 <= args.min_asr_confidence <= 1:
        raise DPEError("min-asr-confidence: expected a probability")
    results, errors = [], []
    with locked(path.resolve().parent):
        rows, complete = read_ledger(ledger)
        verify_head(db, rows, complete)
        return import_packages(db, args, root, access, results, errors)


def import_packages(db, args, root, access, results, errors):
    for package in package_directories(args.path):
        try:
            results.append(record_one(db, package, args.subject, root, access, args.min_asr_confidence,
                                      dry=args.dry_run))
        except DPEError as exc:
            if not args.continue_on_error:
                raise DPEError(f"{package.name}: {exc}") from None
            errors.append({"package": package.name, "error": str(exc)})
    return {"packages": results, "errors": errors}
