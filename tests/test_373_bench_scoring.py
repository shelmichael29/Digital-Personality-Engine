"""Synthetic cases for offline transcription scoring and file provenance."""

import builtins
import hashlib
import json
import sqlite3
import subprocess

import pytest

from dpe.asr import commands
from dpe.asr.metrics import normalized_words, recording_scores, wer
from dpe.errors import DPEError
from dpe.recording.package import load_package
from dpe.vault.ledger import affected_runs
from test_302_vaults import family  # noqa: F401
from test_305_recording_packages import builder, packages  # noqa: F401
from test_342_asr_packages import audio_only_mock, v2_package


def test_373_normalization_and_compounds():
    assert normalized_words("Real-world — real–world -- To‑Night 42") == [
        "real", "world", "real", "world", "to", "night", "42",
    ]
    assert wer("real-world", "real world")["wer"] == 0
    assert wer("to-night", "tonight") == dict(
        wer=0, substitutions=0, deletions=0, insertions=0, reference_words=2, compound_matches=1,
    )
    assert wer("may be", "maybe")["wer"] == wer("maybe", "may be")["wer"] == 0
    assert wer("he is", "he's") == dict(
        wer=1, substitutions=1, deletions=1, insertions=0, reference_words=2, compound_matches=0,
    )
    assert wer("real-world to-night maybe he is red gold", "real world tonight may be he's blue gold extra") == dict(
        wer=4/9, substitutions=2, deletions=1, insertions=1, reference_words=9, compound_matches=2,
    )
    # Aligning the identical 'ab' first costs four edits. A post-pass on a
    # standard optimal alignment can also miss the two crossing token boundaries.
    assert wer("a b ab", "ab a b") == dict(
        wer=0, substitutions=0, deletions=0, insertions=0, reference_words=3, compound_matches=2,
    )


def test_374_human_annotations_validate_and_do_not_enter_segments(packages):  # noqa: F811
    path, invoke, root = packages
    package, manifest, data = v2_package(root)
    transcript = package / "transcript.json"
    first = data["segments"][0]
    first.update(text="The fictional bell bell rang.", words=[dict(w="bell", start_ms=100, end_ms=300)])

    def write():
        transcript.write_text(json.dumps(data))

    def check_error(pattern):
        write()
        with pytest.raises(DPEError, match=pattern):
            load_package(package)

    first["unscorable"] = 1
    check_error(r"segments\[1\]\.unscorable: expected boolean")
    first["unscorable"] = True
    for clean, bad_token in (("The red bell rang", "red"), ("The fictional ball rang", "ball"),
                             ("bell The rang", "the")):
        first["clean_text"] = clean
        check_error(rf"segments\[1\]\.clean_text: token '{bad_token}'")
    first["clean_text"] = "The fictional bell rang."
    write()
    assert "bell bell" in load_package(package)[3]

    builder.edit(package, lambda m: m["transcript"].update(method="asr", engine=dict(name="mock", version="0")))
    check_error(r"segments\[1\]\.clean_text: allowed only for human")
    clean = first.pop("clean_text")
    check_error(r"segments\[1\]\.unscorable: allowed only for human")
    first["clean_text"] = clean
    (package / "recording.json").write_text(json.dumps(manifest))
    write()

    # Import twice with distinct keys to compare the rows independently.
    command = ("recording", "import", package, "--subject", builder.SUBJECT, "--viewer", "OWNER")
    invoke(*command)
    first.pop("clean_text")
    first.pop("unscorable")
    builder.edit(package, lambda m: m.update(recording_key="A0099"))
    write()
    invoke(*command)
    with sqlite3.connect(path) as db:
        def rows(key, select, join=""):
            return db.execute(f"""SELECT {select} FROM segments g
                JOIN sources s ON s.id=g.source_id {join} WHERE s.source_key=? ORDER BY g.ordinal""", (key,)).fetchall()
        segment_fields = "g.text,g.start_ms,g.end_ms,g.asr_confidence"
        assert rows("R0001", segment_fields) == rows("A0099", segment_fields)
        assert "bell bell" in rows("R0001", segment_fields)[0][0]
        word_fields = "w.ordinal,w.text,w.start_ms,w.end_ms,w.probability"
        join = "JOIN segment_words w ON w.segment_id=g.id"
        assert rows("R0001", word_fields, join) == rows("A0099", word_fields, join) == [(1, "bell", 100, 300, None)]


def cue(start, end, text, **extras):
    return dict(start_ms=start, end_ms=end, text=text, speaker="FINCH", **extras)


def test_375_verbatim_scorable_clean_and_der():
    ref = [cue(0, 1000, "turn turn dial", clean_text="turn dial"),
           cue(1000, 2000, "quiet murmur", unscorable=True),
           cue(2000, 3000, "then check check light", clean_text="then check light")]
    hyp = [cue(0, 3000, "turn dial stray then check light", words=[
        dict(w="turn", start_ms=100, end_ms=200), dict(w="dial", start_ms=300, end_ms=400),
        dict(w="stray"), dict(w="then", start_ms=2010, end_ms=2100), dict(w="check", start_ms=2100, end_ms=2300), dict(w="light", start_ms=2400, end_ms=2800),
    ])]
    blocks = recording_scores(ref, hyp, 0)
    assert blocks["wer"]["wer"] == 4 / 9
    assert blocks["wer_scorable"] == dict(
        wer=2/7, substitutions=0, deletions=2, insertions=0, reference_words=7, compound_matches=0,
        excluded_segments=1, excluded_reference_words=2, excluded_insertions=1,
    )
    assert blocks["wer_clean"] == dict(
        wer=0, substitutions=0, deletions=0, insertions=0, reference_words=5, compound_matches=0,
        excluded_segments=1, excluded_reference_words=2, excluded_insertions=1, annotated_segments=2,
    )
    plain = [{k: v for k, v in row.items() if k not in ("clean_text", "unscorable")} for row in ref]
    assert blocks["der"] == recording_scores(plain, hyp, 0)["der"]
    assert blocks["der"]["reference_speaker_ms"] == 3000
    outside = [dict(hyp[0], words=[dict(word, start_ms=2001, end_ms=2001) for word in hyp[0]["words"]])]
    assert recording_scores(ref, outside, 0)["wer_clean"]["insertions"] == 1
    # A word matching by text counts even if its midpoint falls inside an excluded span.
    inside_match = [cue(1000, 2000, "turn dial then check light")]
    assert recording_scores(ref, inside_match, 0)["wer_clean"]["excluded_insertions"] == 0
    extra = recording_scores([cue(0, 1000, "brass latch", unscorable=False)], [cue(0, 1000, "brass hinge")], 0)
    assert extra["wer_scorable"] == dict(
        extra["wer"], excluded_segments=0, excluded_reference_words=0, excluded_insertions=0,
    )
    assert extra["wer_clean"] == dict(extra["wer_scorable"], annotated_segments=0)
    report = commands.report_data([dict(blocks, recording_key="R01"), dict(extra, recording_key="R02")], 0)
    assert tuple(report["combined"][key] for key in commands.WER_VARIANTS) == (5/11, 3/9, 1/7)
    markdown = commands.report_markdown(report, "Test")
    assert "| Verbatim WER | Scorable WER | Clean WER |" in markdown
    assert "| Combined | 45.45% (5/11) | 33.33% (3/9) | 14.29% (1/7) |" in markdown
    assert "scorable = buried speech excluded" in markdown


def reference_fixture(root):
    package = audio_only_mock(root)
    builder.edit(package, lambda m: m.update(transcript=dict(path="reference.json", format="dpe_json", method="human")))
    (package / "reference.json").write_text(json.dumps(dict(segments=[cue(0, 2000, "The fictional dial turned.")])))
    return package


def test_376_score_parity_and_vault_paths(packages, tmp_path, monkeypatch):  # noqa: F811
    path, invoke, root = packages
    package = reference_fixture(root)
    bench_dir = path.parent / "eval/asr/bench"
    score_dir = path.parent / "eval/asr/rescore"
    invoke("asr", "bench", "--ref", package, "--viewer", "OWNER", "--engine", "mock", "--hyp-out", bench_dir)
    bench_report = json.loads((bench_dir / "report.json").read_text())
    hypothesis = bench_dir / "R0001.hyp.json"
    content = json.loads(hypothesis.read_text())
    content["der_mapping"] = {"UNKNOWN_1": "INTENTIONALLY_WRONG"}
    hypothesis.write_text(json.dumps(content))
    (bench_dir / "EXTRA.hyp.json").write_text("{}")
    ref_root = tmp_path / "ref"
    ref_root.mkdir()
    import shutil
    for key in ("R0001", "MISSING"):
        shutil.copytree(package, ref_root / key)
        builder.edit(ref_root / key, lambda m: m.update(recording_key=key))

    original_import = builtins.__import__

    def restricted_import(name, *args, **kwargs):
        assert name.split(".")[0] not in {"whisperx", "torch", "pyannote", "nltk", "faster_whisper"}
        return original_import(name, *args, **kwargs)

    with monkeypatch.context() as patch:
        from pathlib import Path
        original_open = Path.open

        def no_audio(file, *args, **kwargs):
            assert file.suffix != ".wav", "score opened reference audio"
            return original_open(file, *args, **kwargs)

        patch.setattr(Path, "open", no_audio)
        patch.setattr(builtins, "__import__", restricted_import)
        patch.setattr(commands, "adapter_for", lambda _: pytest.fail("score built an ASR adapter"))
        report = invoke("asr", "score", "--ref", ref_root, "--hyp", bench_dir, "--out", score_dir, "--viewer", "OWNER")
    assert report["missing"] == ["MISSING"] and report["unmatched"] == ["EXTRA.hyp.json"]
    assert report["hyp_source"] == dict(path=str(bench_dir), sha256={
        hypothesis.name: hashlib.sha256(hypothesis.read_bytes()).hexdigest(),
    })
    assert all(json.dumps(report["recordings"][0][key], sort_keys=True) == json.dumps(bench_report["recordings"][0][key], sort_keys=True)
               for key in (*commands.WER_VARIANTS, "der"))
    assert (score_dir / "score.md").is_file()
    assert "inside the vault" in invoke("asr", "score", "--ref", package, "--hyp", bench_dir,
                                        "--out", tmp_path / "outside", "--viewer", "OWNER", code=2)
    assert "owner or executor required" in invoke("asr", "score", "--ref", package, "--hyp", bench_dir,
                                                  "--out", score_dir, "--viewer", "MEMBER", code=2)

    git_dir = tmp_path / "git"
    subprocess.run(["git", "init", "-q", str(git_dir)], check=True)
    assert "ASR hypothesis: directory must be git-ignored" in invoke(
        "asr", "score", "--ref", package, "--hyp", git_dir, "--out", score_dir, "--viewer", "OWNER", code=2)
    public = tmp_path / "public.sqlite"
    invoke("db", "migrate", "--db", public)
    invoke("subject", "add", "--id", builder.SUBJECT, "--name", "Synthetic", "--db", public)
    assert "ASR score output: directory must be git-ignored" in invoke(
        "asr", "score", "--ref", package, "--hyp", bench_dir, "--out", git_dir / "out", "--db", public, code=2)

    invoke("consent", "revoke", "--subject", builder.SUBJECT, "--person", "FINCH", "--scope", "retention",
           "--viewer", "OWNER")
    assert not bench_dir.exists() and not score_dir.exists()
    invoke("db", "check")


def test_376_bench_writes_deletion_metadata_first(packages, monkeypatch):  # noqa: F811
    path, invoke, root = packages
    package = reference_fixture(root)
    output = path.parent / "eval/asr/interrupted"
    write_json = commands.write_json

    def fail_on_hypothesis(file, value):
        if file.name.endswith(".hyp.json"):
            raise DPEError("synthetic interruption")
        write_json(file, value)

    monkeypatch.setattr(commands, "write_json", fail_on_hypothesis)
    assert "synthetic interruption" in invoke("asr", "bench", "--ref", package, "--viewer", "OWNER", "--engine",
                                               "mock", "--hyp-out", output, code=2)
    assert (output / "report.json").is_file() and not list(output.glob("*.hyp.json"))
    orphan = output.with_name("orphan")
    orphan.mkdir()
    (orphan / "R0999.hyp.json").write_text("{}")
    record = dict(subject_id=builder.SUBJECT, kind="recording", key="R0001",
                  sources=[], segments=[], exchanges=[], content_sha256=[])
    assert set(affected_runs(path, record)) == {"eval/asr/interrupted", "eval/asr/orphan"}


def test_377_transcription_and_der_match_052(tmp_path):
    import dpe
    from dpe.asr.assemble import assemble
    from dpe.asr.interface import Segment, TranscriptResult, Word
    from dpe.eval.storage import canonical

    old = tmp_path / "old"
    old.mkdir()
    archive = subprocess.run(["git", "archive", "0e67a87", "src/dpe"], check=True, capture_output=True).stdout
    import io
    import os
    import sys
    import tarfile
    with tarfile.open(fileobj=io.BytesIO(archive)) as tree:
        tree.extractall(old, filter="data")

    script = """
import json
from dpe.asr.assemble import assemble
from dpe.asr.interface import Segment, TranscriptResult, Word
from dpe.asr.metrics import der
result = TranscriptResult("en", 1000, [Segment(0, 1000, "turn blue dial", [
    Word("turn", 0, 300, .8, "A"), Word("blue", 300, 600, .8, "A"), Word("dial", 600, 1000, .9, "A")])], ["A"])
hyp, _, _ = assemble(result)
ref = [dict(start_ms=0, end_ms=1200, speaker="FINCH", text="turn blue dial")]
print(json.dumps([hyp, der(ref, hyp["segments"], 0)], sort_keys=True, separators=(",", ":")))
"""
    result = TranscriptResult("en", 1000, [Segment(0, 1000, "turn blue dial", [
        Word("turn", 0, 300, .8, "A"), Word("blue", 300, 600, .8, "A"), Word("dial", 600, 1000, .9, "A"),
    ])], ["A"])
    reference = [cue(0, 1200, "turn blue dial")]
    hypothesis, _, _ = assemble(result)
    current = canonical([hypothesis, {k: v for k, v in recording_scores(reference, hypothesis["segments"], 0)["der"].items()
                                      if k != "confusion_rate"}])
    previous = subprocess.check_output([sys.executable, "-c", script], cwd=old,
                                       env={**os.environ, "PYTHONPATH": str(old / "src")}, text=True)
    assert current + "\n" == previous
    assert dpe.__version__ == "0.5.3"
