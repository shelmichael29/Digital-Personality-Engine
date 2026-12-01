"""Private, replaceable transcription artifacts inside a family vault."""

import shutil
import tempfile
from dataclasses import asdict
from pathlib import Path
from time import perf_counter

from dpe.db.connection import subject
from dpe.errors import DPEError
from dpe.eval.storage import canonical, identifier, inside, read_json, write_json
from dpe.recording.importer import check_audience
from dpe.recording.package import _load_package, load_package, timeline_asset
from dpe.vault.access import audit, require_access
from dpe.vault.storage import private_path

from .assemble import assemble
from .registry import preflight, transcribe


def root(db_path, sid):
    directory = inside(Path(db_path).resolve().parent, "staging", identifier(sid))
    private_path(directory.parent, directory=True, create=True)
    private_path(directory, directory=True, create=True)
    return directory


def replace_stage(directory, manifest, transcript, metadata):
    private_path(directory, directory=True)
    with tempfile.TemporaryDirectory(dir=directory.parent) as scratch:
        temporary = Path(scratch) / directory.name
        temporary.mkdir(mode=0o700)
        for name, content in (("recording.json", manifest), ("transcript.json", transcript), ("staging.json", metadata)):
            write_json(temporary / name, content)
        previous = Path(scratch) / "previous"
        if directory.exists():
            directory.rename(previous)
        try:
            temporary.rename(directory)
        except BaseException:
            if previous.exists():
                previous.rename(directory)
            raise


def transcribe_package(db, db_path, args, access, package, adapter):
    require_access(db, access, admin=True)
    if subject(db, args.subject).get("subject_kind") != "personal":
        raise DPEError("transcription requires a personal subject")
    manifest = _load_package(package, verify_audio=False)
    if manifest["subject_id"] != args.subject:
        raise DPEError("subject_id: package differs from requested subject")
    relative = f'staging/{args.subject}/{manifest["recording_key"]}'
    if db.execute("""SELECT 1 FROM deletion_ledger l LEFT JOIN json_each(l.record,'$.staging') r
                      WHERE r.value=? OR (json_extract(l.record,'$.kind')='recording'
                      AND json_extract(l.record,'$.subject_id')=? AND json_extract(l.record,'$.key')=?) LIMIT 1""",
                  (relative, args.subject, manifest["recording_key"])).fetchone():
        raise DPEError("recording: staging key reserved by a deletion tombstone")
    preflight(adapter, db, access, manifest)
    check_audience(db, manifest["audience"])
    data, assets, _, _, _, _ = load_package(package)
    if data["transcript"] is not None:
        raise DPEError("transcript: transcribe requires an audio-only package")
    declared = data["participants"]
    hint = None if any(p["role"] == "unknown" for p in declared) else len(declared)
    rows, labels, reasons = [], [], []
    stages = dict.fromkeys(("lock_ms", "load_ms", "diarize_ms", "asr_ms", "align_ms", "assign_ms"), 0.0)
    started = perf_counter()
    for index, asset in enumerate(assets):
        result = transcribe(adapter, asset["path"], language=args.language or data["language"],
                            min_speakers=1 if hint else None, max_speakers=hint, db=db, access=access, manifest=data)
        for key in stages:
            stages[key] += getattr(adapter, "last_timings", {}).get(key, 0)
        output, names, findings = assemble(result, offset_ms=asset["offset_ms"], asset=index, first_label=len(labels) + 1)
        rows.extend(output["segments"])
        labels.extend(names)
        reasons.extend(findings)
    if not rows:
        raise DPEError("ASR returned no usable speech")
    from dpe.recording.readers import json_cues
    for cue in json_cues(canonical({"segments": rows})):
        timeline_asset(assets, cue.start, cue.end)
    elapsed = round((perf_counter() - started) * 1000)
    audio_ms = sum(asset["duration_ms"] for asset in assets)
    data.update(package_version=2, declared_participants=declared,
                participants=[dict(label=label, role="unknown", person_key=None) for label in labels],
                transcript=dict(path="transcript.json", format="dpe_json", method="asr",
                                engine=dict(name=adapter.name, version=adapter.describe().version)))
    metadata = dict(engine=asdict(adapter.describe()), originals=[str(a["path"].resolve()) for a in assets],
                    audio_ms=audio_ms, wall_ms=elapsed, rtf=elapsed / audio_ms, rtf_total=elapsed / audio_ms,
                    rtf_inference=sum(stages[k] for k in ("diarize_ms", "asr_ms", "align_ms", "assign_ms")) / audio_ms,
                    stages_ms=stages, threads=args.threads, reasons=reasons, mappings=[])
    destination = inside(root(db_path, args.subject), identifier(data["recording_key"]))
    replace_stage(destination, data, {"segments": rows}, metadata)
    audit(db, access, "recording transcribe", args.subject, [data["recording_key"]], external=adapter.external)
    result = dict(recording=data["recording_key"], staged=str(destination), segments=len(rows), labels=labels)
    if args.show_text:
        result["transcript"] = {"segments": rows}
    return result


def assign(db, db_path, args, access):
    require_access(db, access, admin=True)
    directory = inside(root(db_path, args.subject), identifier(args.key))
    data, transcript, metadata = [read_json(inside(directory, name)) for name in
                                  ("recording.json", "transcript.json", "staging.json")]
    declared = {person["label"]: person for person in data["declared_participants"]}
    available = {p["label"] for p in data["participants"] if p["role"] == "unknown"}
    mappings = {}
    if args.single_speaker:
        if len(data["participants"]) != 1 or len(available) != 1 or len(declared) != 1:
            raise DPEError("single-speaker requires exactly one engine label and declared participant")
        mappings[next(iter(available))] = next(iter(declared))
    for entry in args.map:
        parts = entry.split("=")
        if len(parts) != 2 or parts[0] not in available or parts[1] not in declared or parts[0] in mappings:
            raise DPEError("speaker mapping: invalid engine label or undeclared participant")
        mappings[parts[0]] = parts[1]
    existing_targets = {p["label"] for p in data["participants"] if p["role"] != "unknown"}
    if not args.merge and (len(set(mappings.values())) != len(mappings)
                           or any(target in existing_targets for target in mappings.values())):
        raise DPEError("speaker mapping: merging labels requires --merge")
    participants = {}
    for person in data["participants"]:
        target = declared[mappings[person["label"]]] if person["label"] in mappings else person
        participants[target["label"]] = target
    for segment in transcript["segments"]:
        label = segment["speaker"]
        segment["speaker"] = mappings.get(label.removesuffix("?"), label.removesuffix("?")) + ("?" if label.endswith("?") else "")
        for word in segment.get("words", []):
            word["speaker"] = mappings.get(word.get("speaker"), word.get("speaker"))
    for finding in metadata["reasons"]:
        finding["label"] = mappings.get(finding["label"], finding["label"])
    from dpe.db.connection import now
    metadata["mappings"].append(dict(viewer=access.viewer_key, at=now(), mapping=mappings))
    data["participants"] = list(participants.values())
    replace_stage(directory, data, transcript, metadata)
    audit(db, access, "recording assign-speakers", args.subject, [args.key, *mappings, *mappings.values()])
    return dict(recording=args.key, mapping=mappings)


def staging_command(db, db_path, args, access):
    require_access(db, access, admin=True)
    directory = root(db_path, args.subject)
    selected = [inside(directory, identifier(args.key))] if args.operation != "list" else sorted(directory.iterdir())
    result = []
    for path in selected:
        if args.operation == "list" and not (path / "recording.json").is_file():
            continue
        if not path.is_dir():
            raise DPEError("staged recording unavailable")
        manifest = read_json(inside(path, "recording.json"))
        transcript = read_json(inside(path, "transcript.json"))
        if args.operation == "discard":
            shutil.rmtree(path)
        result.append(dict(recording=path.name, labels=[p["label"] for p in manifest["participants"]],
                           segments=len(transcript["segments"])))
    audit(db, access, "recording staging " + args.operation, args.subject, [r["recording"] for r in result])
    return {"staged": result}
