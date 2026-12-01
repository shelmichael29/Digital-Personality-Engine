"""Optional WhisperX adapter. All third-party imports stay inside this module."""

import gc
import hashlib
import importlib.metadata
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace
from time import perf_counter
from unittest.mock import patch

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
    nltk_dir = root / "nltk/tokenizers/punkt_tab/english"
    required = ("collocations.tab", "sent_starters.txt", "abbrev_types.txt", "ortho_context.tab")
    if not nltk_dir.is_dir() or any(not (nltk_dir / name).is_file() for name in required):
        raise DPEError("ASR models: missing nltk layout")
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
                 batch_size=8, threads=None, **unused):
        self.model_dir = model_dir or os.getenv("DPE_ASR_MODEL_DIR")
        self.device, self.asr_model, self.compute_type = device, asr_model, compute_type
        self.batch_size = batch_size
        self.threads = threads if threads is not None else (os.cpu_count() or 1)
        if self.threads < 1:
            raise DPEError("threads: expected a positive integer")
        self.info = None
        self.last_timings = {}
        self.scratch = None
        self.torch = None
        self.previous_threads = None
        self.pipeline = self.aligner = self.diarizer = self.metadata = None

    def describe(self):
        if self.info is None:
            raise DPEError("WhisperX engine has not loaded its locked models")
        return self.info

    def close(self):
        self.pipeline = self.aligner = self.diarizer = self.metadata = None
        if self.torch is not None:
            if self.previous_threads is not None:
                self.torch.set_num_threads(self.previous_threads)
                self.previous_threads = None
        self.vad = None
        self.info = None
        gc.collect()
        if self.torch is not None and self.torch.cuda.is_available():
            self.torch.cuda.empty_cache()
        self.torch = None
        if self.scratch is not None:
            self.scratch.cleanup()
            self.scratch = None

    def transcribe(self, audio_path, *, language, min_speakers, max_speakers):
        timings = dict.fromkeys(("lock_ms", "load_ms", "diarize_ms", "asr_ms", "align_ms", "assign_ms"), 0.0)
        self.last_timings = timings
        if self.scratch is None:
            self.scratch = tempfile.TemporaryDirectory(prefix="dpe-asr-")
        scratch = self.scratch.name
        root = Path(self.model_dir).resolve() if self.model_dir else None
        with offline(), patch.dict(os.environ, {"TORCH_HOME": scratch, "XDG_CACHE_HOME": scratch,
                "HF_HOME": scratch, "MPLCONFIGDIR": scratch, "NUMBA_CACHE_DIR": scratch,
                "NLTK_DATA": str(root / "nltk") if root else ""}):
            try:
                import torch
                import whisperx
                import nltk
                from whisperx.diarize import DiarizationPipeline
                from whisperx.vads.vad import Vad
            except ImportError:
                raise DPEError("the asr extra is not installed: pip install -e .[asr]") from None
            if root is None:
                raise DPEError("ASR models: --model-dir or DPE_ASR_MODEL_DIR required")
            def no_download(package, *args, **kwargs):
                raise DPEError(f"ASR models: NLTK data missing from model dir: {package}")
            with patch.object(nltk.data, "path", [str(root / "nltk")]), patch.object(nltk, "download", no_download):
                if self.info is None:
                    started = perf_counter()
                    lock = check_models(root)
                    timings["lock_ms"] = (perf_counter() - started) * 1000
                    started = perf_counter()
                    self.torch = torch
                    self.previous_threads = torch.get_num_threads()
                    torch.set_num_threads(self.threads)
                    device = ("cuda" if torch.cuda.is_available() else "cpu") if self.device == "auto" else self.device
                    model = self.asr_model or ("large-v3" if device == "cuda" else "large-v3-turbo")
                    compute = self.compute_type or ("float16" if device == "cuda" else "int8")
                    for path in (root / "asr" / model, root / "align" / language, root / "diarize" / "config.yaml"):
                        if not path.exists():
                            raise DPEError("ASR models: requested local model is missing")

                    class LocalVad(Vad):
                        @staticmethod
                        def preprocess_audio(samples):
                            return samples

                        def __call__(self, samples):
                            return diarization_intervals(self.intervals)

                    self.vad = LocalVad(.5)
                    self.diarizer = DiarizationPipeline(str(root / "diarize" / "config.yaml"), device=device, cache_dir=scratch)
                    self.pipeline = whisperx.load_model(str(root / "asr" / model), device, compute_type=compute,
                        language=language, local_files_only=True, vad_model=self.vad, threads=self.threads)
                    self.aligner, self.metadata = whisperx.load_align_model(language, device,
                        model_name=str(root / "align" / language), model_dir=scratch, model_cache_only=True)
                    versions = ";".join(f"{name}=={importlib.metadata.version(name)}" for name in
                                        ("whisperx", "faster-whisper", "pyannote.audio"))
                    self.info = EngineInfo("whisperx", versions, model, f"align/{language}", "community-1",
                                           lock["model_revisions"], lock["combined_sha256"], device, compute)
                    self.language = language
                    timings["load_ms"] = (perf_counter() - started) * 1000
                if language != self.language:
                    raise DPEError("ASR: one adapter supports one alignment language per command")
                audio = whisperx.load_audio(str(audio_path))
                started = perf_counter()
                diarization = self.diarizer(audio, min_speakers=min_speakers, max_speakers=max_speakers, return_embeddings=False)
                timings["diarize_ms"] = (perf_counter() - started) * 1000
                self.vad.intervals = [(row.start, row.end) for row in diarization.itertuples()]
                started = perf_counter()
                raw = self.pipeline.transcribe(audio, batch_size=self.batch_size, language=language)
                timings["asr_ms"] = (perf_counter() - started) * 1000
                started = perf_counter()
                aligned = whisperx.align(raw["segments"], self.aligner, self.metadata, audio, self.info.device, return_char_alignments=False)
                timings["align_ms"] = (perf_counter() - started) * 1000
                started = perf_counter()
                assigned = whisperx.assign_word_speakers(diarization, aligned)
                timings["assign_ms"] = (perf_counter() - started) * 1000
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
