import hashlib
import json
import os
import socket
from dataclasses import asdict

import pytest

from dpe.asr.assemble import assemble
from dpe.asr.interface import Segment, TranscriptResult, Word
from dpe.asr.metrics import der, wer
from dpe.asr.mock import MockTranscriber
from dpe.asr.offline import offline
from dpe.errors import DPEError
from test_302_vaults import family  # noqa: F401
from test_305_recording_packages import builder, packages  # noqa: F401
from test_342_asr_packages import audio_only_mock


def test_346_closed_result_and_hash_bound_mock(tmp_path):
    with pytest.raises(TypeError):
        TranscriptResult.from_dict(dict(language="en", duration_ms=1000, segments=[], speakers=[], embedding=[]))
    audio = tmp_path / "tone.wav"
    audio.write_bytes(b"fictional tone fixture")
    result = TranscriptResult("en", 1000, [Segment(0, 1000, "Fictional dial", [Word("Fictional")])], [])
    sidecar = audio.with_name(audio.name + ".mock_asr.json")
    sidecar.write_text(json.dumps(dict(asdict(result), audio_sha256=hashlib.sha256(audio.read_bytes()).hexdigest())))
    adapter = MockTranscriber()
    assert adapter.transcribe(audio, language="en", min_speakers=1, max_speakers=2) == result
    audio.write_bytes(b"changed")
    with pytest.raises(DPEError, match="sha256 mismatch"):
        adapter.transcribe(audio, language="en", min_speakers=1, max_speakers=2)


def test_348_offline_guard_restores_environment_and_sockets(packages, monkeypatch):  # noqa: F811
    before = {key: os.getenv(key) for key in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_DATASETS_OFFLINE")}
    functions = socket.create_connection, socket.getaddrinfo, socket.socket.connect
    for attempt in (lambda: socket.create_connection(("fixture.invalid", 443)),
                    lambda: socket.getaddrinfo("fixture.invalid", 443)):
        with pytest.raises(DPEError, match="network access attempted during offline transcription: fixture.invalid"):
            with offline():
                assert all(os.environ[key] == "1" for key in before)
                attempt()
        assert before == {key: os.getenv(key) for key in before}
        assert functions == (socket.create_connection, socket.getaddrinfo, socket.socket.connect)

    from dpe.asr.mock import MockTranscriber
    from dpe.asr.registry import REGISTRY
    path, invoke, root = packages
    package = audio_only_mock(root)
    class SwallowsNetwork(MockTranscriber):
        def transcribe(self, *args, **kwargs):
            try:
                socket.create_connection(("swallowed.invalid", 443))
            except Exception:
                pass
            return TranscriptResult("en", 1000, [], [])
    monkeypatch.setitem(REGISTRY, "mock", SwallowsNetwork)
    error = invoke("recording", "transcribe", package, "--subject", builder.SUBJECT,
                   "--viewer", "OWNER", "--engine", "mock", code=2)
    assert "network access attempted during offline transcription: swallowed.invalid" in error
    assert not (path.parent / "staging").exists()
    assert before == {key: os.getenv(key) for key in before}
    assert functions == (socket.create_connection, socket.getaddrinfo, socket.socket.connect)
    with pytest.raises(DPEError, match="/tmp/fictional-asr.sock"):
        with offline():
            try:
                socket.socket.connect(object(), "/tmp/fictional-asr.sock")
            except DPEError:
                pass
    assert functions == (socket.create_connection, socket.getaddrinfo, socket.socket.connect)


def test_350_labels_stay_recording_and_asset_local():
    result = TranscriptResult("en", 2000, [Segment(0, 2000, "Fictional dial", [Word("Fictional", speaker="B"),
                                                                                  Word("dial", speaker="A")])], ["A", "B"])
    first, labels, _ = assemble(result)
    second, _, _ = assemble(result, asset=1, offset_ms=4000, first_label=len(labels) + 1)
    assert labels == ["UNKNOWN_1", "UNKNOWN_2"]
    assert second["segments"][0]["speaker"].startswith("UNKNOWN_3")
    assert first["segments"][0]["start_ms"] == 0
    assert second["segments"][0]["start_ms"] == 4000


def test_363_hand_computed_metrics():
    assert wer("Fictional red dial", "fictional blue dial") == dict(wer=1/3, substitutions=1, deletions=0,
                                                                     insertions=0, reference_words=3, compound_matches=0)
    assert wer("red dial", "")["deletions"] == 2
    ref = [dict(start_ms=0, end_ms=2000, speaker="A"), dict(start_ms=2000, end_ms=4000, speaker="B")]
    hyp = [dict(start_ms=0, end_ms=2000, speaker="B"), dict(start_ms=2000, end_ms=4000, speaker="A")]
    assert der(ref, hyp)["der"] == 0
    assert der(ref, [])["der"] == 1
    hyp[0]["end_ms"] = 2100
    assert der(ref, hyp)["der"] == 0
    with pytest.raises(DPEError, match="at most 8"):
        der([dict(start_ms=0, end_ms=1000, speaker=str(i)) for i in range(9)], [])


def test_351_mixed_and_missing_speaker_rules():
    result = TranscriptResult("en", 3000, [
        Segment(0, 2000, "Fictional red blue green gold", [
            Word("Fictional", 0, 400, .8, "A"), Word("red", 400, 800, .6, "A"),
            Word("blue", 800, 1200, 1., "A"), Word("green", 1200, 1600, .8, "B"),
            Word("gold", 1600, 2000, .6, "B")]),
        Segment(2000, 3000, "Fictional silence", [Word("Fictional silence")]),
    ], ["A", "B"])
    output, _, reasons = assemble(result, offset_ms=4000, asset=1)
    assert len(output["segments"]) == 3
    assert output["segments"][0]["confidence"] == pytest.approx(.8)
    assert output["segments"][1]["speaker"].endswith("?")
    assert output["segments"][2]["words"][0]["start_ms"] is None
    assert output["segments"][2]["start_ms"] == 6000
    assert {row["reason"] for row in reasons} == {"diarization_uncertain", "no_speaker"}
    assert all(row["asset"] == 1 for row in output["segments"])


def test_349_model_lock_validation(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from dpe.asr import whisperx_adapter
    from dpe.asr.whisperx_adapter import check_models
    monkeypatch.setattr(whisperx_adapter.shutil, "which",
                        lambda name: "/fixture/ffmpeg" if os.environ.get("PATH") else None)
    monkeypatch.setattr(whisperx_adapter.subprocess, "run",
                        lambda *args, **kwargs: SimpleNamespace(stdout="ffmpeg version fixture\n"))
    with pytest.raises(DPEError, match="missing asr"):
        check_models(tmp_path)
    for folder in ("asr/fixture", "align/en", "diarize"):
        directory = tmp_path / folder
        directory.mkdir(parents=True)
        (directory / "weights.bin").write_bytes(b"synthetic model bytes")
    nltk_dir = tmp_path / "nltk/tokenizers/punkt_tab/english"
    nltk_dir.mkdir(parents=True)
    for name in ("collocations.tab", "sent_starters.txt", "abbrev_types.txt", "ortho_context.tab"):
        (nltk_dir / name).write_text("synthetic fixture")
    report = check_models(tmp_path, write_lock=True)
    assert check_models(tmp_path)["combined_sha256"] == report["combined_sha256"]
    (tmp_path / "asr/fixture/weights.bin").write_bytes(b"changed")
    with pytest.raises(DPEError, match="mismatching"):
        check_models(tmp_path)
    monkeypatch.setenv("PATH", "")
    with pytest.raises(DPEError, match="ffmpeg"):
        check_models(tmp_path)


@pytest.mark.asr
def test_367_real_model_offline(tmp_path):
    import importlib.util
    import subprocess
    model_dir = os.getenv("DPE_ASR_MODEL_DIR")
    if not model_dir or importlib.util.find_spec("whisperx") is None:
        pytest.skip("locked local models and optional ASR extra are required")
    from dpe.asr.whisperx_adapter import WhisperXTranscriber
    clip = tmp_path / "silence.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                    "flite=text=The fictional clockmaker painted a blue dial. The brass lantern stood beside the imaginary river.",
                    "-ar", "16000", "-ac", "1", str(clip)], check=True)
    adapter = WhisperXTranscriber(model_dir=model_dir, device="cpu")
    with offline():
        result = adapter.transcribe(clip, language="en", min_speakers=1, max_speakers=1)
    assert all(row.end_ms > row.start_ms for row in result.segments)
    assert any(word.start_ms is not None for row in result.segments for word in row.words)
    assert "whisperx==" in adapter.describe().version


def test_347_base_imports_stay_lazy():
    import subprocess
    import sys
    script = "import sys; import dpe; import dpe.asr.registry; from dpe.cli import parser; parser(); assert not any(n in sys.modules for n in ('torch','whisperx','pyannote'))"
    subprocess.run([sys.executable, "-c", script], check=True)


def test_352_assembled_transcript_uses_shared_reader(monkeypatch):
    from dpe.recording import readers
    calls = []
    original = readers.segment_turns
    def capture(*args, **kwargs):
        calls.append(True)
        return original(*args, **kwargs)
    monkeypatch.setattr(readers, "segment_turns", capture)
    result = TranscriptResult("en", 2000, [Segment(0, 2000, "Fictional brass dial", [Word("Fictional brass dial", 0, 2000, .9, "A")])], ["A"])
    output, labels, _ = assemble(result)
    speakers = {label: {} for label in labels}
    text = json.dumps(output)
    body, turns = readers.read_turns(text, "dpe_json", speakers, "asr")
    assert body == "Fictional brass dial" and turns[0].start_ms == 0
    readers.segment_turns(body, turns, 1200)
    assert calls
