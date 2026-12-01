"""Closed, recording-local transcription results without biometric representations."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True, slots=True)
class EngineInfo:
    name: str
    version: str
    asr_model: str
    align_model: str | None
    diarize_pipeline: str | None
    model_revisions: dict[str, str]
    model_lock_sha256: str | None
    device: str
    compute_type: str


@dataclass(frozen=True, slots=True)
class Word:
    text: str
    start_ms: int | None = None
    end_ms: int | None = None
    p: float | None = None
    speaker: str | None = None


@dataclass(frozen=True, slots=True)
class Segment:
    start_ms: int
    end_ms: int
    text: str
    words: list[Word] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class TranscriptResult:
    language: str
    duration_ms: int
    segments: list[Segment]
    speakers: list[str]

    @classmethod
    def from_dict(cls, value):
        value = dict(value)
        segments = []
        for raw in value.pop("segments"):
            raw = dict(raw)
            words = [Word(**word) for word in raw.pop("words")]
            segments.append(Segment(**raw, words=words))
        return cls(**value, segments=segments)


class Transcriber(Protocol):
    name: str
    external: bool

    def describe(self) -> EngineInfo: ...

    def close(self) -> None: ...

    def transcribe(self, audio_path: Path, *, language: str, min_speakers: int | None,
                   max_speakers: int | None) -> TranscriptResult: ...
