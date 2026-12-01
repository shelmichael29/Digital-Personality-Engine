"""Deterministic, hash-bound sidecar adapter for synthetic tests."""

import hashlib
import json
from pathlib import Path
from time import perf_counter

from dpe.errors import DPEError

from .interface import EngineInfo, TranscriptResult


class MockTranscriber:
    name = "mock"
    external = False

    def __init__(self):
        self.last_timings = dict.fromkeys(("lock_ms", "load_ms", "diarize_ms", "asr_ms", "align_ms", "assign_ms"), 0.0)

    def close(self):
        pass

    def describe(self):
        return EngineInfo("mock", "1", "fixture", None, None, {}, None, "cpu", "fixture")

    def transcribe(self, audio_path, *, language, min_speakers, max_speakers):
        started = perf_counter()
        path = Path(audio_path)
        try:
            data = json.loads(path.with_name(path.name + ".mock_asr.json").read_text(encoding="utf8"))
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            if data.pop("audio_sha256") != digest:
                raise DPEError("mock ASR: audio sha256 mismatch")
            result = TranscriptResult.from_dict(data)
            self.last_timings["total_ms"] = (perf_counter() - started) * 1000
            return result
        except (OSError, ValueError, TypeError, KeyError):
            raise DPEError("mock ASR: invalid or missing sidecar") from None
