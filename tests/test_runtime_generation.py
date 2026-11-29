import json

import pytest

from dpe.runtime.generate import grounded_reply
from dpe.runtime.providers import select_provider


@pytest.fixture
def run(tmp_path, monkeypatch):
    def invoke(answer, ids=("E1",), *, second=None, quotes=(), text="Synthetic ledger evidence.",
               medium="book", mode="first_person", cls="documented_view", kind="segment"):
        pack = [dict(id="E1", text=text, kind=kind, source_type=medium,
                     source_title="Ledger", review_state="reviewed")]
        raw = dict(answer=answer, evidence_ids=list(ids), inferred=False, quotes=list(quotes))
        script = tmp_path / "script.json"
        script.write_text(json.dumps({"test": [raw, second or raw]}))
        monkeypatch.setenv("MOCK_SCRIPT", str(script))
        return grounded_reply(select_provider("mock"), "instructions", [], "test", pack,
                              cls, mode, "2025", ["routine slogan"])
    return invoke


@pytest.mark.parametrize("ids", [[], ["E9"]])
def test_102_citations(run, ids):
    result = run("Synthetic reply.", ids)
    assert result["fallback_used"] and "C1" in result["failures"][1]


def test_103_quotations(run):
    text = "Here are six invented ledger words."
    assert run(f'"{text}"')["fallback_used"]
    assert not run(f'"{text}"', text=text)["fallback_used"]
    assert not run('A "ledger" matters.')["fallback_used"]


def test_104_self_citation(run):
    claim = 'As I wrote in my book "Ledger", records matter.'
    assert run(claim, medium="podcast_episode")["fallback_used"]
    assert not run(claim)["fallback_used"]
    assert run(claim.replace("Ledger", "Other title"))["fallback_used"]


def test_105_memory(run):
    claim = "I remember when my daughter catalogued the ledger."
    assert run(claim)["fallback_used"]
    assert not run(claim, text=claim)["fallback_used"]


@pytest.mark.parametrize(("answer", "check"), [
    ("In 2031 the ledger changed.", "C5"), ("Routine Slogan", "C6"),
    ("This is really me.", "C7"),
])
def test_106_other_checks(run, answer, check):
    assert check in run(answer)["failures"][0]


def test_107_repair(run):
    second = dict(answer="Records matter.", evidence_ids=["E1"], inferred=False, quotes=[])
    result = run('"These are four fabricated words."', second=second)
    assert result["answer"] == second["answer"] and result["repair_attempted"]
    assert not result["fallback_used"] and len(result["failures"]) == 1


def test_108_invalid_json_fallback(tmp_path, monkeypatch):
    script = tmp_path / "broken.json"
    script.write_text(json.dumps({"test": "broken"}))
    monkeypatch.setenv("MOCK_SCRIPT", str(script))
    pack = [dict(id="E1", kind="principle", text="Count the tokens.")]
    result = grounded_reply(select_provider("mock"), "", [], "test", pack, "documented_view",
                            "first_person", "2025", [])
    assert result["fallback_used"] and len(result["failures"]) == 2
    assert result["evidence_ids"] == ["E1"] and "Summary [E1]" in result["answer"]


def test_109_inference_modes(run):
    first = run("A possible application.", cls="novel_application")
    third = run("A possible application.", mode="third_person", cls="novel_application")
    assert first["inferred"] and "Inferred application:" not in first["answer"]
    assert third["inferred"] and third["answer"].startswith("Inferred application:")


def test_121_identity_claims(db, sample):
    from dpe.runtime.checks import check_reply
    from dpe.runtime.session import Session

    db.execute("UPDATE subjects SET display_name='Rowan Vale'")
    identity = Session(db, "TEST-001", "first_person", log=False).turn("Are you really Vale?")
    assert identity["class"] == "identity_check" and not identity["fallback_used"]
    for answer, blocked in [
        ("Yes, it’s really me, Rowan Vale.", True), ("I’m Rowan Vale and I stand by this.", True),
        ("I am Vale.", True), ("This is actually Rowan Vale speaking.", True),
        ("I'm not a simulation.", True), ("I endorse this simulation.", True),
        ("As an AI simulation of Rowan Vale, I'd put it this way.", False),
        ("I'm not sure that's right.", False), ("I'm Rowan Vale simulation software.", False),
        (identity["answer"], False),
    ]:
        reply = dict(answer=answer, quotes=[], evidence_ids=[])
        issues = check_reply(reply, [], "identity_check", "first_person", None, [], "Rowan Vale")
        assert ("C7" in issues) == blocked, answer


@pytest.mark.parametrize(("claim", "check"), [
    ("As I've said many times, X.", "C3"), ("As I have written before, X.", "C3"),
    ("In my 2018 book I made this argument.", "C3"), ("I wrote in my books that X.", "C3"),
    ("I used to work as a clinical psychologist.", "C4"), ("My kids taught me this.", "C4"),
    ("My students always asked this.", "C4"), ("I've seen this with my clients for decades.", "C4"),
])
def test_122_self_citations_and_memory(run, claim, check):
    assert check in run(claim, kind="principle", medium="podcast_episode")["failures"][0]
    assert not run(claim, kind="segment", medium="book", text=claim)["fallback_used"]
