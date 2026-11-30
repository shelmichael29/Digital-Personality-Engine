"""Adapter registry with consent enforcement outside adapter implementations."""

import json

from dpe.consent.state import active, subject_person
from dpe.errors import DPEError
from dpe.vault.access import audit, require_access

from .mock import MockTranscriber
from .offline import offline

REGISTRY = {"mock": MockTranscriber}


def get_transcriber(name, **options):
    if name == "whisperx":
        from .whisperx_adapter import WhisperXTranscriber
        return WhisperXTranscriber(**options)
    try:
        return REGISTRY[name](**options)
    except KeyError:
        raise DPEError("ASR engine: unknown adapter") from None


def preflight(adapter, db, access, manifest):
    require_access(db, access, admin=True)
    from dpe.recording.importer import check_people
    from dpe.recording.package import participants

    sid = manifest["subject_id"]
    declared = manifest.get("declared_participants", manifest["participants"])
    check_people(db, sid, participants(declared))
    if not adapter.external:
        return
    allowed = db.execute("SELECT external_asr_allowed FROM vault").fetchone()[0]
    if adapter.name not in json.loads(allowed or "[]"):
        raise DPEError("external transcription engine is not allow-listed")
    for person in declared:
        if person["role"] == "unknown" or person["person_key"] is None:
            raise DPEError("unknown speakers can't be sent to an external transcriber")
    keys = {person["person_key"] for person in declared} | {subject_person(db, sid)["person_key"]}
    for key in sorted(keys):
        if any(not active(db, sid, key, scope) for scope in ("capture", "retention", "transfer")):
            raise DPEError(f"transfer consent required for external transcription: {key}")


def transcribe(adapter, path, *, language, min_speakers, max_speakers, db=None, access=None, manifest=None):
    if manifest is not None:
        preflight(adapter, db, access, manifest)
    elif adapter.external:
        raise DPEError("external transcription requires a family vault access context")
    # Local adapters, including test adapters, execute under the same socket guard.
    if adapter.external:
        result = adapter.transcribe(path, language=language, min_speakers=min_speakers, max_speakers=max_speakers)
    else:
        with offline():
            result = adapter.transcribe(path, language=language, min_speakers=min_speakers, max_speakers=max_speakers)
    observed = set(result.speakers) | {word.speaker for segment in result.segments for word in segment.words
                                     if word.speaker is not None}
    if adapter.external and len(observed) > len(manifest["participants"]):
        audit(db, access, "asr_speaker_count_incident", manifest["subject_id"], [manifest["recording_key"]], external=True)
        raise DPEError("external result has undeclared speakers; rerun with a local engine")
    return result
