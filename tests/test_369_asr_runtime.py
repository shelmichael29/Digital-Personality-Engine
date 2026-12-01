"""Exercise adapter lifetime and locked tokenizer isolation using fake libraries."""

import os
import sys
from types import ModuleType, SimpleNamespace

import pytest

from dpe.asr.whisperx_adapter import WhisperXTranscriber, check_models
from dpe.errors import DPEError
from test_302_vaults import family  # noqa: F401
from test_305_recording_packages import builder, packages  # noqa: F401


def test_369_load_once_and_restore(monkeypatch, tmp_path):
    import dpe.asr.whisperx_adapter as module
    counts = []
    for rel in ("asr/large-v3-turbo", "align/en", "diarize", "nltk/tokenizers/punkt_tab/english"):
        (tmp_path / rel).mkdir(parents=True)
    (tmp_path / "diarize/config.yaml").write_text("fixture")
    monkeypatch.setattr(module, "check_models", lambda root: counts.append("lock") or
                        dict(model_revisions={}, combined_sha256="fixture"))
    monkeypatch.setattr(module.importlib.metadata, "version", lambda name: "fixture")
    torch = ModuleType("torch")
    state = {"threads": 2}
    torch.get_num_threads = lambda: state["threads"]
    torch.set_num_threads = lambda n: state.update(threads=n)
    torch.cuda = SimpleNamespace(is_available=lambda: False, empty_cache=lambda: None)
    nltk = ModuleType("nltk")
    nltk.data = SimpleNamespace(path=["before"])
    nltk.download = lambda *args, **kwargs: None
    w = ModuleType("whisperx")
    vad = ModuleType("whisperx.vads.vad")
    class Vad:
        def __init__(self, value):
            pass
    vad.Vad = Vad
    diarize = ModuleType("whisperx.diarize")
    class Diarizer:
        def __init__(self, *args, **kwargs):
            counts.append("diarizer")
        def __call__(self, audio, **kwargs):
            return SimpleNamespace(itertuples=lambda: [SimpleNamespace(start=audio[0], end=audio[0] + 1)])
    diarize.DiarizationPipeline = Diarizer
    def load_model(*args, **kwargs):
        counts.append("asr")
        assert kwargs["threads"] == 4
        class Pipeline:
            def transcribe(self, audio, **kw):
                assert kwargs["vad_model"].intervals == [(audio[0], audio[0] + 1)]
                return {"segments": []}
        return Pipeline()
    w.load_model = load_model
    w.load_align_model = lambda *a, **k: (counts.append("aligner") or object(), {})
    w.load_audio = lambda path: [int(path)] * 16000
    def align(*a, **k):
        assert nltk.data.path == [str(tmp_path / "nltk")]
        assert os.environ["NLTK_DATA"] == str(tmp_path / "nltk")
        with pytest.raises(DPEError, match="NLTK data missing"):
            nltk.download("punkt_tab")
        return {"segments": []}
    w.align = align
    w.assign_word_speakers = lambda diarization, result: result
    for name, obj in (("torch", torch), ("nltk", nltk), ("whisperx", w),
                      ("whisperx.diarize", diarize), ("whisperx.vads.vad", vad)):
        monkeypatch.setitem(sys.modules, name, obj)
    original_download = nltk.download
    adapter = WhisperXTranscriber(model_dir=tmp_path, threads=4)
    try:
        for value in ("0", "2"):
            adapter.transcribe(value, language="en", min_speakers=1, max_speakers=2)
        assert counts == ["lock", "diarizer", "asr", "aligner"]
        assert state["threads"] == 4
        assert adapter.last_timings["lock_ms"] == adapter.last_timings["load_ms"] == 0
        assert nltk.data.path == ["before"] and nltk.download is original_download
        def fail_alignment(*args, **kwargs):
            assert nltk.data.path == [str(tmp_path / "nltk")]
            raise RuntimeError("synthetic alignment failure")
        w.align = fail_alignment
        with pytest.raises(RuntimeError, match="synthetic alignment failure"):
            adapter.transcribe("3", language="en", min_speakers=1, max_speakers=2)
        assert nltk.data.path == ["before"] and nltk.download is original_download
    finally:
        adapter.close()
    assert state["threads"] == 2 and adapter.scratch is None


def test_370_missing_nltk_layout(monkeypatch, tmp_path):
    import dpe.asr.whisperx_adapter as module
    for path in ("asr", "align", "diarize"):
        (tmp_path / path).mkdir()
        (tmp_path / path / "fake").write_text("fixture")
    monkeypatch.setattr(module.shutil, "which", lambda name: "/fixture/ffmpeg")
    with pytest.raises(DPEError, match="ASR models: missing nltk layout"):
        check_models(tmp_path)


def test_371_bench_hypotheses_and_deletion(tmp_path, monkeypatch):
    import json
    from test_302_vaults import family as fixture  # noqa: F401
    from test_305_recording_packages import builder
    from dpe.asr.commands import bench
    from dpe.asr.mock import MockTranscriber
    from dpe.recording.package import load_package
    del fixture
    folder = tmp_path / "packages"
    builder.build_asr(folder)
    references = tmp_path / "refs"
    references.mkdir()
    import shutil
    for key in ("A0003", "A0004"):
        shutil.copytree(folder / key, references / key)
    builder.edit(references / "A0004", lambda m: m.update(recording_key="A0004"))
    data = json.loads((references / "A0004/transcript.json").read_text())
    data["segments"][1].update(start_ms=6100, end_ms=7100)
    (references / "A0004/transcript.json").write_text(json.dumps(data))
    for key in ("A0003", "A0004"):
        assert load_package(references / key)[0]["recording_key"] == key
    from dpe.asr import commands
    monkeypatch.setattr(commands, "adapter_for", lambda args: MockTranscriber())
    class PublicDB:
        def execute(self, *args):
            return SimpleNamespace(fetchone=lambda: (1,))
    args = SimpleNamespace(ref=references, hyp_out=tmp_path / "output", engine="mock", language="en", collar_ms=250, threads=2)
    result = bench(args, db=PublicDB())
    assert result["combined"]["method"] == "micro-average"
    combined = result["combined"]
    assert combined["wer_errors"] == sum(sum(r["wer"][k] for k in ("substitutions", "deletions", "insertions"))
                                          for r in result["recordings"])
    assert combined["wer"] == combined["wer_errors"] / combined["wer_reference_words"]
    assert combined["der"] == combined["der_error_ms"] / combined["der_reference_speaker_ms"]
    assert set(result["machine"]) == {"cpu_model", "logical_cpus", "ram_bytes", "threads", "peak_rss_bytes"}
    assert len(result["recordings"]) == 2
    for row in result["recordings"]:
        hypothesis = json.loads((args.hyp_out / (row["recording_key"] + ".hyp.json")).read_text())
        assert hypothesis["segments"] and "der_mapping" in hypothesis
        assert row["rtf"] == row["rtf_total"] and "confusion_rate" in row["der"]
    assert "Reference words" in (args.hyp_out / "report.md").read_text()


def test_372_mock_adapter_keeps_closed_result(tmp_path):
    from dpe.asr.interface import TranscriptResult
    with pytest.raises(TypeError):
        TranscriptResult(language="en", duration_ms=1, segments=[], speakers=[], timings={})


def test_371_staging_and_bench_deletion(packages):  # noqa: F811
    import json
    from test_342_asr_packages import audio_only_mock
    path, invoke, root = packages
    package = audio_only_mock(root)
    result = invoke("recording", "transcribe", package, "--subject", "FAM-T001", "--viewer", "OWNER", "--engine", "mock", "--threads", 2)
    stage = __import__("pathlib").Path(result["packages"][0]["staged"])
    metadata = json.loads((stage / "staging.json").read_text())
    assert metadata["threads"] == 2 and metadata["rtf"] == metadata["rtf_total"]
    assert set(metadata["stages_ms"]) == {"lock_ms", "load_ms", "diarize_ms", "asr_ms", "align_ms", "assign_ms"}
    builder.edit(package, lambda m: m.update(transcript=dict(path="reference.json", format="dpe_json", method="human")))
    (package / "reference.json").write_text(json.dumps({"segments": [dict(start_ms=0, end_ms=2000, speaker="FINCH", text="The fictional dial turned.")]}))
    output = path.parent / "eval/asr/fixture"
    invoke("asr", "bench", "--engine", "mock", "--ref", package, "--viewer", "OWNER", "--hyp-out", output)
    assert (output / "R0001.hyp.json").exists()
    invoke("consent", "revoke", "--subject", "FAM-T001", "--person", "FINCH", "--scope", "retention", "--viewer", "OWNER")
    assert not output.exists() and not stage.exists()


def test_369_command_closes_on_second_package_failure(packages, monkeypatch):  # noqa: F811
    from dpe.asr.mock import MockTranscriber
    from dpe.asr.registry import REGISTRY
    path, invoke, folder = packages
    del path
    fixture_root = folder / "asr"
    builder.build_asr(fixture_root)
    calls = []
    class RecordingMock(MockTranscriber):
        def transcribe(self, *args, **kwargs):
            calls.append("call")
            if calls.count("call") == 2:
                raise DPEError("fixture failure")
            return super().transcribe(*args, **kwargs)
        def close(self):
            calls.append("close")
    monkeypatch.setitem(REGISTRY, "mock", RecordingMock)
    error = invoke("recording", "transcribe", fixture_root, "--subject", "FAM-T001", "--viewer", "OWNER",
                   "--engine", "mock", code=2)
    assert "fixture failure" in error
    assert calls == ["call", "call", "close"]


def test_372_mock_output_matches_m51(tmp_path):
    import io
    import json
    import subprocess
    import tarfile
    from dpe.asr.assemble import assemble
    from dpe.asr.interface import Segment, TranscriptResult, Word
    archive = subprocess.check_output(["git", "archive", "d2c9915", "src/dpe"])
    with tarfile.open(fileobj=io.BytesIO(archive)) as tree:
        for member in tree:
            if member.isfile():
                destination = tmp_path / member.name
                destination.parent.mkdir(parents=True, exist_ok=True)
                with tree.extractfile(member) as stream:
                    destination.write_bytes(stream.read())
    script = '''import json
from dpe.asr.assemble import assemble
from dpe.asr.interface import Segment, TranscriptResult, Word
result=TranscriptResult("en",2000,[Segment(0,2000,"fictional dial",[Word("fictional",0,1000,.8,"A"),Word("dial",1000,2000,.9,"A")])],["A"])
print(json.dumps(assemble(result,offset_ms=4000,asset=1),sort_keys=True))'''
    old = subprocess.check_output([sys.executable, "-c", script], cwd=tmp_path,
                                  env={**os.environ, "PYTHONPATH": str(tmp_path / "src")}, text=True)
    result = TranscriptResult("en", 2000, [Segment(0, 2000, "fictional dial", [
        Word("fictional", 0, 1000, .8, "A"), Word("dial", 1000, 2000, .9, "A")])], ["A"])
    assert json.loads(old) == json.loads(json.dumps(assemble(result, offset_ms=4000, asset=1)))
