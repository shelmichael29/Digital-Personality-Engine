import json
import re
from datetime import date
from pathlib import Path, PureWindowsPath

from dpe.errors import DPEError
from dpe.ingest.normalize import decode
from dpe.models import AUTHORIZED_RIGHTS, Coverage, DateBasis, Media, Method, Rights, Role, SourceType, SpeakerBasis


def json_data(raw, name):
    def unique(pairs):
        out = {}
        for key, value in pairs:
            if key in out:
                raise DPEError(f"{name}: repeated key {key}")
            out[key] = value
        return out
    try:
        return json.loads(decode(raw, name), object_pairs_hook=unique)
    except ValueError as exc:
        raise DPEError(f"{name}: invalid JSON ({exc})") from exc


def keys(value, field, required, optional=""):
    if not isinstance(value, dict):
        raise DPEError(f"{field}: expected object")
    missing = set(required.split()) - value.keys()
    extra = value.keys() - set((required+" "+optional).split())
    if missing or extra:
        raise DPEError(f"{field}: {'missing' if missing else 'unknown'} key {min(missing or extra)}")


def string(value, field):
    if not isinstance(value, str) or not value.strip():
        raise DPEError(f"{field}: expected nonempty string")
    return value


def enum(value, choices, field):
    if value not in [x.value for x in choices]:
        raise DPEError(f"{field}: invalid {choices.__name__} value {value!r}")


def normalized_date(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}(?:-\d{2}(?:-\d{2})?)?", value):
        raise DPEError("source.date_value: expected YYYY, YYYY-MM or YYYY-MM-DD")
    try:
        date.fromisoformat((value + "-01-01")[:10])
    except ValueError as exc:
        raise DPEError(f"source.date_value: invalid date {value}") from exc
    return ["year", "month", "day"][value.count("-")]


def contained_path(directory, value, field):
    name = string(value, field)
    path = Path(name)
    win = PureWindowsPath(name)
    if path.is_absolute() or win.drive or win.root or ".." in win.parts or not (
            directory / path).resolve().is_relative_to(directory.resolve()):
        raise DPEError(f"{field}: must stay inside manifest directory")
    return directory / path


def validate(raw, path, *, rights=None, assess_rights=True):
    m = json_data(raw, path.name)
    keys(m, "manifest", "manifest_version subject_id source files", "speakers is_holdout")
    if type(m["manifest_version"]) is not int or m["manifest_version"] not in (1, 2):
        raise DPEError("manifest_version: expected integer 1 or 2")
    string(m["subject_id"], "subject_id")
    s = m["source"]
    v2 = m["manifest_version"] == 2
    extra = " recording_date date_basis alt_urls topics speaker_basis authored_by_subject" if v2 else ""
    keys(s, "source", "source_key title source_type coverage rights_status rights_note redistributable",
         "date_raw date_value url publisher edition identifiers coverage_note locator_note notes" + extra)
    if rights is not None:
        s.update({field: rights[field] for field in ("rights_status", "rights_note", "redistributable")})
    for field in s.keys() - {"redistributable", "identifiers", "date_value", "recording_date",
                             "alt_urls", "topics", "authored_by_subject"}:
        string(s[field], "source." + field)
    if not v2 and not {"date_raw", "date_value"} & s.keys():
        raise DPEError("source.date_raw/date_value: missing date")
    if s.get("date_value") is not None:
        normalized_date(s["date_value"])
    if "identifiers" in s and (not isinstance(s["identifiers"], dict) or
            not all(isinstance(v, str) for v in s["identifiers"].values())):
        raise DPEError("source.identifiers: expected string mapping")
    for field, choices in [("source_type", SourceType), ("coverage", Coverage), ("rights_status", Rights)]:
        enum(s[field], choices, "source."+field)
    if assess_rights and s["rights_status"] not in AUTHORIZED_RIGHTS:
        raise DPEError("source.rights_status: content import requires assessed content rights; add the source to the rights file")
    for field, value in [("redistributable", s["redistributable"]), ("is_holdout", m.get("is_holdout", False))]:
        if type(value) is not bool:
            raise DPEError(f"{field}: expected boolean")
    if m.get("is_holdout"):
        raise DPEError("holdouts are never imported; reserve them with dpe holdout reserve")
    if not isinstance(m["files"], list) or not m["files"]:
        raise DPEError("files: expected nonempty array")
    speakers = m.get("speakers", {})
    if not isinstance(speakers, dict):
        raise DPEError("speakers: expected label mapping")
    for label, speaker in speakers.items():
        string(label, "speakers.label")
        keys(speaker, label, "display_name role")
        string(speaker["display_name"], label+".display_name")
        enum(speaker["role"], Role, label+".role")
    for f in m["files"]:
        keys(f, "files", "path format transcript_method", "language")
        contained_path(path.parent, f["path"], "files.path")
        if f["format"] in ("webvtt", "srt"):
            f["caption_format"] = f["format"]
            f["format"] = "transcript"
        enum(f["format"], Media, "files.format")
        enum(f["transcript_method"], Method, "files.transcript_method")
        if f["format"] != "transcript" and s["source_type"] in (
                "interview_transcript", "podcast_episode", "lecture", "video"):
            raise DPEError(f"files.format: spoken source_type {s['source_type']} requires format transcript")
        if f["format"] == "transcript":
            if sum(info["role"] == "subject" for info in speakers.values()) != 1:
                raise DPEError("speakers: transcript requires exactly one subject")
            for label in speakers:
                if not re.fullmatch(r"[A-Z][A-Z0-9_]{0,31}", label):
                    raise DPEError(f"speakers.label {label}: expected uppercase transcript label")
        if (f["format"] == "transcript") == (f["transcript_method"] == "not_applicable"):
            raise DPEError("files.transcript_method: inconsistent with format")
        string(f.get("language", "en"), "files.language")
    if v2:
        validate_v2(s, m["files"], speakers)
    return m


def validate_v2(source, files, speakers):
    formats = {f["format"] for f in files}
    if "transcript" in formats and "speaker_basis" not in source:
        raise DPEError("source.speaker_basis: required for transcripts")
    if "speaker_basis" in source:
        enum(source["speaker_basis"], SpeakerBasis, "source.speaker_basis")
    if source.get("speaker_basis") == "single_speaker_verified":
        kind = source["source_type"]
        if kind not in ("lecture", "video"):
            raise DPEError(f"single_speaker_verified not allowed for {kind}; use labeled or unlabeled")
        if len(speakers) != 1 or next(iter(speakers.values()))["role"] != "subject":
            raise DPEError("source.speaker_basis: verified solo requires one subject speaker")
    if formats - {"transcript"} or "authored_by_subject" in source:
        if type(source.get("authored_by_subject")) is not bool:
            raise DPEError("source.authored_by_subject: expected explicit boolean")
    for field in ("topics", "alt_urls"):
        values = source.get(field, [])
        if not isinstance(values, list):
            raise DPEError(f"source.{field}: expected array")
        for value in values:
            string(value, "source." + field)
    if source.get("recording_date") is not None:
        try:
            normalized_date(source["recording_date"])
        except DPEError as exc:
            raise DPEError(f"source.recording_date: {exc}") from exc
        if source.setdefault("date_basis", "recorded") != "recorded":
            raise DPEError("source.recording_date: date_basis must be recorded")
    elif source.get("date_value") and "date_basis" not in source:
        raise DPEError("source.date_basis: required with date_value")
    enum(source.get("date_basis", "unknown"), DateBasis, "source.date_basis")

