"""Validate a recording package without persisting its contents."""

import hashlib
import re
import wave
from datetime import datetime
from pathlib import Path

from dpe.errors import DPEError
from dpe.ingest.manifest import contained_path, json_data, keys, string
from dpe.ingest.normalize import decode, normalize

from .readers import LABEL, integer, json_cues, read_turns

FORMATS = {"wav_pcm16": "wav", "m4a": "m4a", "mp3": "mp3", "flac": "flac", "ogg": "ogg", "opus": "opus"}
ROLES = {"subject": "subject", "interviewer": "host", "participant": "guest", "unknown": "unknown"}


def choice(value, field, options):
    if not isinstance(value, str) or value not in options:
        raise DPEError(f"{field}: invalid value")


def array(value, field):
    if not isinstance(value, list):
        raise DPEError(f"{field}: expected array")
    return value


def regions(asset, field, default_boot, uncertainty):
    previous_end = 0
    clocks = {}
    result = []
    ordered = []
    for number, region in enumerate(array(asset["regions"], field), 1):
        label = f"{field}[{number}]"
        keys(region, label, "start_ms end_ms", "boot_id mono_start_sample mono_clock_hz")
        start = integer(region["start_ms"], label + ".start_ms")
        end = integer(region["end_ms"], label + ".end_ms")
        if not start < end <= asset["duration_ms"]:
            raise DPEError(f"{label}: interval outside audio file")
        boot = region.get("boot_id") if region.get("boot_id") is not None else default_boot
        sample = region.get("mono_start_sample")
        hz = region.get("mono_clock_hz")
        if boot is not None:
            string(boot, label + ".boot_id")
        if sample is not None:
            integer(sample, label + ".mono_start_sample")
            if boot is None:
                raise DPEError(f"{label}.boot_id: required with sample position")
        if sample is not None or hz is not None:
            integer(hz, label + ".mono_clock_hz", 1)
        ordered.append((start, end, number, boot, sample, hz, label))
    for start, end, number, boot, sample, hz, label in sorted(ordered):
        if start < previous_end:
            raise DPEError(f"{label}: overlapping audio regions")
        previous_end = end
        if sample is not None and boot in clocks:
            prior_start, prior_sample, prior_hz = clocks[boot]
            if sample <= prior_sample:
                raise DPEError(f"{label}.mono_start_sample: sample positions must increase within a boot")
            if hz != prior_hz or abs((sample - prior_sample) * 1000 - (start - prior_start) * hz) > max(
                    uncertainty, 50) * hz:
                raise DPEError(f"{label}.mono_start_sample: sample gap disagrees with the audio timeline")
        if sample is not None:
            clocks[boot] = start, sample, hz
        result.append(dict(ordinal=number, start_ms=start, end_ms=end, boot_id=boot,
                           mono_start_sample=sample, mono_clock_hz=hz))
    return sorted(result, key=lambda region: region["ordinal"])


def asset_data(directory, asset, field, boot, uncertainty, original=None, *, read_audio=True):
    keys(asset, field, "path sha256 format sample_rate channels offset_ms duration_ms regions")
    path = Path(original) if original is not None else contained_path(directory, asset["path"], field + ".path")
    if original is None and (not path.resolve().is_relative_to((directory / "audio").resolve()) or Path(asset["path"]).parts[0] != "audio"):
        raise DPEError(f"{field}.path: expected a file under audio/")
    kind = asset["format"]
    choice(kind, field + ".format", FORMATS)
    for name in ("sample_rate", "channels", "duration_ms"):
        integer(asset[name], field + "." + name, 1)
    integer(asset["offset_ms"], field + ".offset_ms")
    playable = kind == "wav_pcm16"
    if read_audio:
        try:
            with path.open("rb") as stream:
                sha = hashlib.file_digest(stream, "sha256").hexdigest()
            if sha != asset["sha256"]:
                raise DPEError(f"{field}.sha256: file hash mismatch")
            if playable:
                with wave.open(str(path), "rb") as wav:
                    if (wav.getframerate() != asset["sample_rate"] or wav.getnchannels() != asset["channels"]
                            or wav.getsampwidth() != 2 or wav.getcomptype() != "NONE"
                            or abs(wav.getnframes() * 1000 - asset["duration_ms"] * wav.getframerate())
                            > 50 * wav.getframerate()):
                        raise DPEError(f"{field}: WAV metadata does not match")
        except (OSError, EOFError, wave.Error):
            raise DPEError(f"{field}.path: unreadable audio file") from None
    return dict(asset, path=path, playable=playable, regions=regions(asset, field + ".regions", boot, uncertainty))


def participants(data):
    labels = {}
    for participant in array(data, "participants"):
        keys(participant, "participants", "label person_key role")
        label = string(participant["label"], "participants.label")
        role = participant["role"]
        key = participant["person_key"]
        choice(role, "participants.role", ROLES)
        if not LABEL.fullmatch(label) or label in labels:
            raise DPEError("participants.label: invalid or repeated label")
        if role == "unknown":
            if key is not None or not re.fullmatch(r"UNKNOWN_[1-9][0-9]*", label):
                raise DPEError("participants.person_key: unknown speaker requires a local UNKNOWN_n label and null key")
        elif not isinstance(key, str) or not re.fullmatch(r"[A-Z][A-Z0-9-]{1,31}", key):
            raise DPEError("participants.person_key: invalid or missing person key")
        labels[label] = participant
    if sum(p["role"] == "subject" for p in labels.values()) > 1:
        raise DPEError("participants.role: multiple subject participants")
    return labels


def load_package(directory, *, originals=None, read_audio=True):
    directory = Path(directory)
    try:
        return _load_package(directory, originals=originals, read_audio=read_audio)
    except DPEError as exc:
        raise DPEError(f"{directory.name}: {exc}") from None
    except (OSError, UnicodeError):
        raise DPEError(f"{directory.name}: package file unreadable") from None


def _load_package(directory, *, verify_audio=True, originals=None, read_audio=True):
    raw = contained_path(directory, "recording.json", "manifest").read_bytes()
    data = json_data(raw, "manifest")
    keys(data, "manifest", "package_version recording_key subject_id captured_by device capture_start_utc "
         "clock_source language audio transcript participants audience", "utc_uncertainty_ms notes declared_participants")
    if type(data["package_version"]) is not int or data["package_version"] not in (1, 2):
        raise DPEError("package_version: expected 1 or 2")
    if not re.fullmatch(r"[A-Z][A-Z0-9-]{2,47}", string(data["recording_key"], "recording_key")):
        raise DPEError("recording_key: malformed key")
    string(data["subject_id"], "subject_id")
    string(data["language"], "language")
    if "notes" in data and data["notes"] is not None:
        string(data["notes"], "notes")
    choice(data["captured_by"], "captured_by", {"phone", "wearable", "other"})
    choice(data["clock_source"], "clock_source",
           {"phone_network", "device_rtc_synced", "device_rtc_unsynced", "manual", "unknown"})
    device = data["device"]
    keys(device, "device", "model app", "boot_id")
    for key in ("model", "app", "boot_id"):
        if device.get(key) is not None or key != "boot_id":
            string(device[key], "device." + key)
    captured = data["capture_start_utc"]
    uncertainty = data.get("utc_uncertainty_ms")
    if captured is not None:
        try:
            if not isinstance(captured, str) or "T" not in captured or not captured.endswith("Z"):
                raise ValueError
            datetime.fromisoformat(captured)
        except ValueError:
            raise DPEError("capture_start_utc: expected an ISO-8601 UTC timestamp") from None
    if captured is not None or uncertainty is not None:
        integer(uncertainty, "utc_uncertainty_ms")
    labels = participants(data["participants"])
    if "declared_participants" in data:
        if data["package_version"] != 2:
            raise DPEError("declared_participants: requires package v2")
        participants(data["declared_participants"])
    keys(data["audience"], "audience", "groups viewers")
    for key, values in data["audience"].items():
        for value in array(values, "audience." + key):
            string(value, "audience." + key)
        if len(values) != len(set(values)):
            raise DPEError(f"audience.{key}: repeated key")
    audio = array(data["audio"], "audio")
    if data["package_version"] == 1 and len(audio) > 1:
        raise DPEError("audio: multiple audio files per package are not supported until the wearable package format")
    if data["package_version"] == 2 and not audio:
        raise DPEError("audio: package v2 requires at least one asset")
    if not verify_audio:
        return data
    assets = [asset_data(directory, asset, f"audio[{i}]", device.get("boot_id"), uncertainty or 0,
                         originals[i - 1] if originals is not None else None, read_audio=read_audio)
              for i, asset in enumerate(audio, 1)]
    if data["package_version"] == 2:
        intervals = sorted((a["offset_ms"], a["offset_ms"] + a["duration_ms"], i) for i, a in enumerate(assets))
        for left, right in zip(intervals, intervals[1:]):
            if right[0] < left[1]:
                raise DPEError(f"audio: assets {left[2]} [{left[0]},{left[1]}) and {right[2]} [{right[0]},{right[1]}) overlap")
    transcript = data["transcript"]
    if transcript is None:
        if not assets:
            raise DPEError("audio: audio-only package requires audio")
        return data, assets, labels, "", [], hashlib.sha256(raw).hexdigest()
    keys(transcript, "transcript", "path format method", "engine sha256")
    choice(transcript["format"], "transcript.format", {"bracket", "webvtt", "srt", "dpe_json"})
    choice(transcript["method"], "transcript.method", {"human", "asr", "publisher", "unknown"})
    if transcript["method"] == "asr" or "engine" in transcript:
        engine = transcript.get("engine")
        keys(engine, "transcript.engine", "name version")
        for key, value in engine.items():
            string(value, "transcript.engine." + key)
    path = contained_path(directory, transcript["path"], "transcript.path")
    try:
        content = path.read_bytes()
    except OSError:
        raise DPEError("transcript.path: unreadable file") from None
    if "sha256" in transcript and hashlib.sha256(content).hexdigest() != transcript["sha256"]:
        raise DPEError("transcript.sha256: file hash mismatch")
    parsed_text = normalize(decode(content, "transcript"))
    if data["package_version"] == 2 and transcript["format"] == "dpe_json":
        from dpe.eval.storage import canonical
        list(json_cues(parsed_text, transcript["method"]))
        parsed = json_data(content, "transcript")
        for segment in parsed["segments"]:
            index = timeline_asset(assets, segment["start_ms"], segment["end_ms"])
            if "asset" in segment and (type(segment["asset"]) is not int or segment["asset"] != index):
                raise DPEError(f"transcript.asset: index disagrees with containing asset {index}")
            segment["asset"] = index
        parsed_text = canonical(parsed)
    body, turns = read_turns(parsed_text, transcript["format"], labels,
                             transcript["method"], end_ms=max((a["duration_ms"] + (a["offset_ms"] if data["package_version"] == 2 else 0)
                                                               for a in assets), default=None),
                             asset_for=(lambda start, end: timeline_asset(assets, start, end)) if data["package_version"] == 2 else None)
    if not turns:
        raise DPEError("transcript: expected at least one turn")
    if assets and any(turn.start_ms is None or turn.end_ms is None for turn in turns):
        raise DPEError("transcript timing: every turn needs start and end times when audio is present")
    if data["package_version"] == 2:
        for turn in turns:
            timeline_asset(assets, turn.start_ms, turn.end_ms)
    return data, assets, labels, body, turns, hashlib.sha256(raw + b"\0" + content).hexdigest()


def package_directories(path):
    if (path / "recording.json").is_file():
        return [path]
    try:
        paths = sorted(p for p in path.iterdir() if p.is_dir() and (p / "recording.json").is_file())
    except OSError:
        raise DPEError("recording directory: unreadable") from None
    if not paths:
        raise DPEError("recording directory: no packages found")
    return paths


def timeline_asset(assets, start, end):
    candidates = [i for i, asset in enumerate(assets)
                  if asset["offset_ms"] <= start < end <= asset["offset_ms"] + asset["duration_ms"]]
    if len(candidates) != 1:
        intervals = [(i, a["offset_ms"], a["offset_ms"] + a["duration_ms"]) for i, a in enumerate(assets)]
        raise DPEError(f"transcript timing: ambiguous asset mapping for [{start},{end}), candidate assets {intervals}")
    return candidates[0]
