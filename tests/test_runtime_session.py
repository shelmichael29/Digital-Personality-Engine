import io
import json

import pytest

from dpe.cli import main
from dpe.runtime.providers import MockProvider
from dpe.runtime.session import Session
from dpe.runtime.smoke import smoke


def test_94_chat_disclosure(db, seed, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO("Are you an AI?\n/sources\n/quit\n"))
    assert main(["--db", str(tmp_path / "test.sqlite"), "chat", "--subject", "JP-001", "--no-log"]) == 0
    output = capsys.readouterr().out
    assert output.startswith("This is an unofficial") and output.count("This is an unofficial") == 2


def test_95_identity_without_provider(db, seed, monkeypatch):
    monkeypatch.setattr(MockProvider, "generate", lambda *args: pytest.fail("unexpected provider call"))
    result = Session(db, "JP-001", log=False).turn("Are you really him?")
    assert result["provider"] is None and "AI simulation" in result["answer"]


def test_96_deterministic_boundaries(db, seed):
    db.execute("UPDATE subject_settings SET corpus_end_override='2023'")
    for mode in ("first_person", "third_person"):
        session = Session(db, "JP-001", mode, log=False)
        for question, kind in [("What about 2031?", "post_corpus"),
                               ("What do you think of me?", "private_or_unknowable")]:
            result = session.turn(question)
            assert result["class"] == kind and result["provider"] is None


def test_97_no_matching_quotes(db, seed):
    result = Session(db, "JP-001", log=False).turn("Give the exact words about zeppelin.")
    assert result["provider"] is None and "No matching" in result["answer"]


def test_98_sources(db, seed):
    session = Session(db, "JP-001", log=False)
    assert "no previous answer" in session.turn("source?")["answer"]
    result = session.turn("Should happiness be my goal?")
    sources = session.turn("source?")
    assert "Inferred: yes" in sources["answer"] and "Checks: C1 pass" in sources["answer"]
    assert "E1 [principle]" in sources["answer"] and " — principle " in sources["answer"]
    assert sources["evidence"] == result["evidence"]
    assert sources["inferred"] == result["inferred"] and sources["provider"] is None


def test_101_empty_view(db, seed):
    result = Session(db, "JP-001", log=False).turn("Your view on zzzqqq?")
    assert result["unknown"] and result["provider"] is None


def test_110_sensitive_advice(db, seed):
    result = Session(db, "JP-001", log=False).turn("Should I invest?")
    assert "professional medical, legal or financial advice" in result["answer"]


def test_113_commands(db, seed, tmp_path, capsys, monkeypatch):
    args = ["--db", str(tmp_path / "test.sqlite")]
    assert main([*args, "ask", "--subject", "JP-001", "Are you really him?", "--no-log"]) == 0
    assert capsys.readouterr().out.count("This is an unofficial") == 1
    assert main([*args, "ask", "--subject", "JP-001", "Source?", "--json", "--no-log"]) == 0
    result = json.loads(capsys.readouterr().out)
    fields = ("disclosure answer class mode inferred evidence checks repair_attempted "
              "fallback_used provider model instructions_sha256 engine_version").split()
    assert set(fields) <= result.keys()
    monkeypatch.setattr("sys.stdin", io.StringIO("/sources\n/mode\n/quit\n"))
    assert main([*args, "chat", "--subject", "JP-001", "--no-log"]) == 0


def test_114_logs(db, seed, tmp_path, monkeypatch):
    path = tmp_path / "session.jsonl"
    monkeypatch.setenv("DPE_API_KEY", "secret-for-test")
    Session(db, "JP-001", path=path, log=False).turn("Source?")
    assert not path.exists()
    result = Session(db, "JP-001", path=path).turn("Are you an AI?")
    assert json.loads(path.read_text()) == result and "secret-for-test" not in path.read_text()


@pytest.mark.parametrize("mode", ["first_person", "third_person"])
def test_115_seed_smoke(db, seed, mode):
    result = smoke(db, "JP-001", mode, "mock")
    assert result["total"] == result["passed"] == 8, result


def test_125_guarded_verbatim_results(db, cli, sample, monkeypatch):
    cli("import", sample)
    session = Session(db, "TEST-001", log=False)
    result = session.turn("Exact words about copper?")
    assert 1 <= len(result["evidence"]) <= 3 and result["provider"] is None
    for item in result["evidence"]:
        original = db.execute("SELECT text,locator FROM segments WHERE id=?", (item["db_id"],)).fetchone()
        assert item["text"] in original["text"] and len(item["text"]) <= 300
        assert item["locator"] == original["locator"]
    assert session.turn("Events in 2031?")["class"] == "post_corpus"
    original = "copper ledger " * 26
    monkeypatch.setattr("dpe.runtime.session.build_pack",
                        lambda *a, **kw: [{**result["evidence"][0], "text": original}])
    shortened = session.turn("Give the exact quote")
    item = shortened["evidence"][0]
    assert item["truncated"] and len(item["text"]) <= 300 and original[len(item["text"])].isspace()
    assert item["text"] + "”…" in shortened["answer"]


def test_126_failed_case_exit(db, seed, tmp_path, monkeypatch, capsys):
    script = tmp_path / "wrong.json"
    script.write_text(json.dumps({"happiness": {"answer": "Insufficient basis.", "inferred": True,
                                               "evidence_ids": [], "quotes": []}}))
    monkeypatch.setenv("MOCK_SCRIPT", str(script))
    assert main(["--db", str(tmp_path / "test.sqlite"), "smoke", "--subject", "JP-001",
                 "--json"]) == 2
    result = json.loads(capsys.readouterr().out)
    assert result["passed"] < result["total"]
