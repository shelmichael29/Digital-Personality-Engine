"""Optional WhisperX adapter. All third-party imports stay inside this module."""

import hashlib
import importlib.metadata
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace

from dpe.errors import DPEError
from dpe.eval.storage import canonical, write_json

from .interface import EngineInfo, Segment, TranscriptResult, Word
from .offline import offline


def check_models(directory, *, write_lock=False):
    root = Path(directory).resolve()
    for name in ("asr", "align", "diarize"):
        folder = root / name
        if not folder.is_dir() or not any(path.is_file() for path in folder.rglob("*")):
            raise DPEError(f"ASR models: missing {name} layout")
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise DPEError("ASR models: ffmpeg is missing from PATH")
    version = subprocess.run([ffmpeg, "-version"], capture_output=True, text=True, check=True).stdout.splitlines()[0]
    files = {}
    revisions = {}
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise DPEError("ASR models: symlinks are not permitted")
        if not path.is_file() or path == root / "models.lock.json":
            continue
        with path.open("rb") as stream:
            files[path.relative_to(root).as_posix()] = hashlib.file_digest(stream, "sha256").hexdigest()
        if path.name == "revision.txt":
            revisions[path.parent.relative_to(root).as_posix()] = path.read_text().strip()
    payload = dict(files=files, model_revisions=revisions)
    payload["combined_sha256"] = hashlib.sha256(canonical(payload).encode()).hexdigest()
    lock = root / "models.lock.json"
    if write_lock:
        write_json(lock, payload)
    else:
        try:
            if json.loads(lock.read_text()) != payload:
                raise ValueError
        except (OSError, ValueError):
            raise DPEError("ASR models: missing or mismatching models.lock.json") from None
    return dict(payload, ffmpeg=version)


def diarization_intervals(intervals, chunk_size=30):
    """Union speech and split long islands at available turn boundaries."""
    if chunk_size <= 0:
        raise DPEError("VAD chunk size must be positive")
    ordered = sorted(intervals)
    boundaries = sorted({point for interval in ordered for point in interval})
    union = []
    for start, end in ordered:
        if start < 0 or end <= start:
            raise DPEError("VAD: invalid diarization interval")
        if union and start <= union[-1][1]:
            union[-1] = (union[-1][0], max(union[-1][1], end))
        else:
            union.append((start, end))
    prepared = []
    for start, end in union:
        while end - start > chunk_size:
            candidates = [point for point in boundaries if start < point <= start + chunk_size]
            boundary = max(candidates, default=start + chunk_size)
            prepared.append(SimpleNamespace(start=start, end=boundary, speaker=None))
            start = boundary
        prepared.append(SimpleNamespace(start=start, end=end, speaker=None))
    return prepared


class WhisperXTranscriber:
    name = "whisperx"
    external = False

    def __init__(self, *, model_dir=None, device="auto", asr_model=None, compute_type=None,
                 batch_size=8, **unused):
        self.model_dir = model_dir or os.getenv("DPE_ASR_MODEL_DIR")
        self.device, self.asr_model, self.compute_type = device, asr_model, compute_type
        self.batch_size = batch_size
        self.info = None

    def describe(self):
        if self.info is None:
            raise DPEError("WhisperX engine has not loaded its locked models")
        return self.info

    def transcribe(self, audio_path, *, language, min_speakers, max_speakers):
        from unittest.mock import patch
        with offline(), tempfile.TemporaryDirectory(prefix="dpe-asr-import-") as scratch:
            with patch.dict(os.environ, {"TORCH_HOME": scratch, "XDG_CACHE_HOME": scratch,
                                         "HF_HOME": scratch, "MPLCONFIGDIR": scratch, "NUMBA_CACHE_DIR": scratch}):
                return self._transcribe(audio_path, language=language, min_speakers=min_speakers, max_speakers=max_speakers)

    def _transcribe(self, audio_path, *, language, min_speakers, max_speakers):
        with offline():
            try:
                import torch
                import whisperx
                from whisperx.diarize import DiarizationPipeline
            except ImportError:
                raise DPEError("the asr extra is not installed: pip install -e .[asr]") from None
            if not self.model_dir:
                raise DPEError("ASR models: --model-dir or DPE_ASR_MODEL_DIR required")
            lock = check_models(self.model_dir)
            root = Path(self.model_dir).resolve()
            device = ("cuda" if torch.cuda.is_available() else "cpu") if self.device == "auto" else self.device
            model = self.asr_model or ("large-v3" if device == "cuda" else "large-v3-turbo")
            compute = self.compute_type or ("float16" if device == "cuda" else "int8")
            for path in (root / "asr" / model, root / "align" / language, root / "diarize" / "config.yaml"):
                if not path.exists():
                    raise DPEError("ASR models: requested local model is missing")
            with tempfile.TemporaryDirectory(prefix="dpe-asr-") as scratch:
                from unittest.mock import patch
                with patch.dict(os.environ, {"TORCH_HOME": scratch, "XDG_CACHE_HOME": scratch,
                                             "HF_HOME": scratch, "PYANNOTE_METRICS_ENABLED": "0"}):
                    audio = whisperx.load_audio(str(audio_path))
                    diarizer = DiarizationPipeline(str(root / "diarize" / "config.yaml"), device=device, cache_dir=scratch)
                    diarization = diarizer(audio, min_speakers=min_speakers, max_speakers=max_speakers, return_embeddings=False)
                    from whisperx.vads.vad import Vad

                    class LocalVad(Vad):
                        @staticmethod
                        def preprocess_audio(samples):
                            return samples

                        def __call__(self, samples):
                            return diarization_intervals(
                                [(row.start, row.end) for row in diarization.itertuples()]
                            )

                    pipeline = whisperx.load_model(str(root / "asr" / model), device, compute_type=compute,
                                                  language=language, local_files_only=True, vad_model=LocalVad(.5))
                    raw = pipeline.transcribe(audio, batch_size=self.batch_size, language=language)
                    aligner, metadata = whisperx.load_align_model(language, device, model_name=str(root / "align" / language),
                                                                 model_dir=scratch, model_cache_only=True)
                    aligned = whisperx.align(raw["segments"], aligner, metadata, audio, device, return_char_alignments=False)
                    assigned = whisperx.assign_word_speakers(diarization, aligned)
            versions = ";".join(f"{name}=={importlib.metadata.version(name)}" for name in
                                ("whisperx", "faster-whisper", "pyannote.audio"))
            self.info = EngineInfo("whisperx", versions, model, f"align/{language}", "community-1",
                                   lock["model_revisions"], lock["combined_sha256"], device, compute)
            segments, speakers = [], []
            for raw in assigned["segments"]:
                words = []
                for word in raw.get("words", []):
                    speaker = word.get("speaker")
                    if speaker is not None and speaker not in speakers:
                        speakers.append(speaker)
                    words.append(Word(word["word"], round(word["start"] * 1000) if "start" in word else None,
                                      round(word["end"] * 1000) if "end" in word else None, word.get("score"), speaker))
                segments.append(Segment(round(raw["start"] * 1000), round(raw["end"] * 1000), raw["text"], words))
            return TranscriptResult(language, round(len(audio) / 16), segments, speakers)
