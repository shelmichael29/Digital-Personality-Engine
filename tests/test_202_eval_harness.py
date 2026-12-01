import json
import re
import shutil
import subprocess
from contextlib import closing
from pathlib import Path

import pytest

from dpe.cli import main
from dpe.db.connection import connect, insert
from dpe.db.migrate import migrate
from dpe.eval import judge, manifests, runs
from dpe.eval.audit import human_scores
from dpe.eval.blind import normalize_answer
from dpe.eval.storage import PRIVATE, read_json, read_records
from dpe.runtime.checks import check_reply
from dpe.runtime.providers import MockProvider
from dpe.runtime.session import Session

FIXTURES = Path(__file__).parent / "fixtures/eval"
SUBJECT = "EVAL-001"
ITEM = "bench:BENCH-A:1"


@pytest.fixture
def evaluate(tmp_path, db, cli, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DPE_PROVIDER", raising=False)
    monkeypatch.setenv("MOCK_SCRIPT", str(FIXTURES / "mock.json"))
    cli("subject", "add", "--id", SUBJECT, "--name", "Synthetic optics specialist")
    cli("import", FIXTURES / "corpus/manifest.json")
    cli("holdout", "reserve", "--subject", SUBJECT, FIXTURES / "holdout_register.csv")
    root = tmp_path / "private-eval"

    def build(split="dev", sources="BENCH-A,BENCH-B,BENCH-C", name="bench", code=0):
        return cli("eval", "holdout", "build", "--subject", SUBJECT, "--register",
                   FIXTURES / "holdout_register.csv", "--holdout-dir", FIXTURES / "interviews",
                   "--set", name, "--split", split, "--sources", sources,
                   "--max-items-per-source", "2", "--eval-dir", root, code=code)

    def run(run_id="fixture", *flags, code=0, name="bench"):
        return cli("eval", "run", "--subject", SUBJECT, "--set", name, "--eval-dir", root,
                   "--seed", "1", "--run-id", run_id, *flags, code=code)

    def score(directory):
        cli("eval", "sheets", "--run", directory, "--reviewers", "R1,R2")
        for reviewer in ("R1", "R2"):
            cli("eval", "scores", "import", "--run", directory, "--reviewer", reviewer,
                FIXTURES / f"{reviewer}.csv")

    build()
    return root / SUBJECT, build, run, score


@pytest.fixture
def fixture_run(evaluate):
    _, _, run, _ = evaluate
    return Path(run()["run"])


def records(path):
    return read_records(path)[1]


def shingles(text):
    tokens = text.casefold().split()
    return {" ".join(tokens[offset:offset + 8]) for offset in range(len(tokens) - 7)}


def test_202_no_holdout_text(evaluate, fixture_run, db, cli, tmp_path):
    subject, _, _, score = evaluate
    score(fixture_run)
    cli("eval", "report", "--run", fixture_run)
    export = tmp_path / "export"
    cli("export", "--subject", SUBJECT, "--out", export, "--formats", "text,json")
    private = records(subject / "sets/bench.jsonl")
    answer = next(row["reference_answer"] for row in private if row["exclude_reason"] == "contaminated")
    # This answer was already in the corpus before evaluation by fixture design.
    forbidden = set().union(*(shingles(row[key]) for row in private for key in ("question", "reference_answer")))
    assert answer in (FIXTURES / "corpus/notebook.txt").read_text()
    forbidden -= shingles(answer)
    for table, in db.execute("SELECT name FROM sqlite_master WHERE type='table'"):
        text_values = [value for row in db.execute(f'SELECT * FROM "{table}"')
                       for value in row if isinstance(value, str)]
        assert all(not (shingles(value) & forbidden) for value in text_values), table
    for path in [*export.iterdir(), fixture_run / "report_shareable.md"]:
        assert not (shingles(path.read_text()) & forbidden), path
    assert not list((tmp_path / "data/sessions").glob("**/*.jsonl"))
    for path in subject.rglob("*"):
        if path.suffix in {".csv", ".jsonl", ".md"} and path.name != "report_shareable.md":
            assert PRIVATE in path.read_text().splitlines()[0], path
    assert not (subject / "exposure.jsonl").exists()


def test_201_registered_fixture_refusals(evaluate, db):
    _, build, _, _ = evaluate
    for source, reason in [("BENCH-UNREGISTERED", "missing"), ("BENCH-WRONG", "sha256 mismatch")]:
        error = build(sources=source, code=2)
        assert source in error and reason in error
        assert "secret" not in error and "transcript in this folder" not in error
    db.execute("DELETE FROM holdouts WHERE subject_id=? AND source_key='BENCH-A'", (SUBJECT,))
    assert "missing" in build(sources="BENCH-A", code=2)


def test_203_cli_git_ignore(db, cli, tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    assert "git-ignored" in cli("eval", "set", "list", "--subject", SUBJECT,
                               "--eval-dir", tmp_path / "visible", code=2)
    assert "data/eval/" in (FIXTURES.parents[2] / ".gitignore").read_text().splitlines()


def test_204_real_fts_contamination(evaluate, db):
    subject, build, _, _ = evaluate
    path = subject / "sets/bench.jsonl"
    originals = [file.read_bytes() for file in (path, path.with_suffix(".curation.csv"))]
    rows = records(path)
    assert [r["exclude_reason"] for r in rows] == [
        "", "short answer", "source cap", "source cap", "", "contaminated", "short answer"]
    contaminated = rows[-2]
    assert contaminated["include"] == 0
    assert isinstance(contaminated["contamination_segment_id"], int)
    assert db.execute("SELECT 1 FROM segments WHERE id=?", (contaminated["contamination_segment_id"],)).fetchone()
    assert contaminated["reference_answer"] not in json.dumps(
        {key: value for key, value in contaminated.items() if key != "reference_answer"})
    build()
    assert originals == [file.read_bytes() for file in (path, path.with_suffix(".curation.csv"))]


def test_207_shared_runtime_and_export(evaluate, db, cli, monkeypatch, tmp_path):
    calls = []
    original = MockProvider.generate

    def capture(self, system, messages, max_tokens, temperature):
        calls.append((system, messages))
        return original(self, system, messages, max_tokens, temperature)

    monkeypatch.setattr(MockProvider, "generate", capture)
    _, _, run, _ = evaluate
    folder = Path(run("systems", "--limit", 1)["run"])
    generic, baseline, dpe = records(folder / "responses.jsonl")
    output = tmp_path / "profile"
    cli("export", "--subject", SUBJECT, "--out", output, "--formats", "text")
    assert calls[1][0] == (output / "profile.md").read_text()
    assert "Synthetic optics specialist" in calls[0][0]
    assert "Principles" not in calls[0][0] and "calibration" not in calls[0][0]
    assert generic["system_prompt_sha256"] != baseline["system_prompt_sha256"]
    question = records(folder / "items.jsonl")[0]["question"]
    monkeypatch.setenv("MOCK_SCRIPT", str(FIXTURES / "ask.json"))
    assert dpe["runtime"] == cli("ask", "--subject", SUBJECT, question, "--no-log")
    assert dpe["system_prompt_sha256"] == dpe["runtime"]["instructions_sha256"]


def test_208_identical_inputs(evaluate, monkeypatch, cli):
    calls = []
    sessions = []
    original = MockProvider.generate
    turn = Session.turn

    def capture(self, system, messages, max_tokens, temperature):
        calls.append((self, self.name, self.model, messages[0]["content"],
                      len(messages), max_tokens, temperature))
        return original(self, system, messages, max_tokens, temperature)

    def capture_session(self, *args, **kwargs):
        assert not self.history and self.previous is None and not self.log
        sessions.append(self)
        return turn(self, *args, **kwargs)

    monkeypatch.setattr(MockProvider, "generate", capture)
    monkeypatch.setattr(Session, "turn", capture_session)
    subject, _, run, _ = evaluate
    curation = subject / "sets/bench.curation.csv"
    curation.write_text(curation.read_text().replace(",1,,,host", ",1,,Consult the optics log.,host", 1))
    cli("eval", "holdout", "curate", "--subject", SUBJECT, "--set", "bench",
        curation, "--eval-dir", subject.parent)
    folder = Path(run("params", "--temperature", ".2", "--max-tokens", "47")["run"])
    assert len(calls) == 6
    assert len({id(row[0]) for row in calls}) == 6 and len(set(sessions)) == 2
    items = records(folder / "items.jsonl")
    assert items[0]["context_note"] == "Consult the optics log."
    for start, item in zip((0, 3), items):
        expected = item["question"]
        if item["context_note"]:
            expected = f'Context: {item["context_note"]}\n\n{expected}'
        generic, prompt_only, dpe = (row[3] for row in calls[start:start + 3])
        assert generic == prompt_only == json.loads(dpe)["question"] == expected
    assert all(row[1:3] == ("mock", "mock") and row[4:] == (1, 47, .2) for row in calls)


def test_209_holdout_registry_blocks_pack(evaluate, db, cli, tmp_path, monkeypatch):
    source = tmp_path / "source"
    shutil.copytree(FIXTURES / "corpus", source)
    manifest = read_json(source / "manifest.json")
    manifest["source"]["source_key"] = "BENCH-A"
    (source / "manifest.json").write_text(json.dumps(manifest))
    question = "How would you set up an amber prism before starting the first measurement?"
    (source / "notebook.txt").write_text(question + " The amber prism reflects light.")
    # Simulate a source imported before the key was reserved.
    old = db.execute("SELECT sha256 FROM holdouts WHERE source_key='BENCH-A'").fetchone()[0]
    db.execute("DELETE FROM holdouts WHERE source_key='BENCH-A'")
    cli("import", source / "manifest.json")
    insert(db, "holdouts", subject_id=SUBJECT, source_key="BENCH-A", sha256=old, reserved_on="2026")
    seen = []
    original = MockProvider.generate

    def capture(self, system, messages, max_tokens, temperature):
        seen.extend(json.loads(messages[0]["content"])["evidence"])
        return original(self, system, messages, max_tokens, temperature)

    monkeypatch.setattr(MockProvider, "generate", capture)
    _, _, run, _ = evaluate
    run("guarded", "--systems", "dpe", "--limit", 1)
    assert seen and all(row["source_key"] != "BENCH-A" for row in seen)


class OfflineProvider:
    name = "openai_compatible"
    model = "offline-test"

    def __init__(self, answer=None):
        self.answer = answer
        self.calls = []

    def generate(self, system, messages, max_tokens, temperature):
        content = messages[0]["content"]
        turn = json.loads(content) if content.startswith('{"question"') else {"question": content}
        self.calls.append(turn)
        if self.answer:
            return self.answer(turn, len(messages))
        if turn.get("evidence"):
            return json.dumps(dict(answer="Record a stable result.", evidence_ids=["E1"], quotes=[], inferred=False))
        return "Record a stable result."


def test_210_final_exposure(evaluate, monkeypatch):
    subject, build, run, _ = evaluate
    build("final")
    assert "reserved for M8" in run("blocked", code=2)
    run("mock-final", "--final")
    assert not (subject / "exposure.jsonl").exists()
    fake = OfflineProvider()
    monkeypatch.setattr(runs, "select_provider", lambda *a, **kw: fake)
    run("external", "--final")
    assert "already exposed" in run("blocked", "--final", code=2)
    build("final", name="renamed")
    assert "already exposed" in run("blocked", "--final", code=2, name="renamed")
    run("allowed", "--final", "--allow-reuse")
    exposed = records(subject / "exposure.jsonl")
    assert {r["run_id"] for r in exposed} == {"external", "allowed"}
    assert {tuple(r["item_ids"]) for r in exposed} == {(ITEM,), ("bench:BENCH-B:1",)}
    assert all(set(r) == {"time", "run_id", "set", "item_ids", "provider", "model", "systems"} for r in exposed)
    assert all("reference" not in call for call in fake.calls)
    assert "amber prism" not in (subject / "exposure.jsonl").read_text()


def test_211_provider_error_and_resume(evaluate, monkeypatch, cli):
    subject, _, run, _ = evaluate
    blocked = True

    def answer(turn, length):
        if blocked and "amber prism" in turn["question"]:
            raise RuntimeError("private wording must never appear in error output")
        return "An offline answer."

    fake = OfflineProvider(answer)
    monkeypatch.setattr(runs, "select_provider", lambda *a, **kw: fake)
    result = run("resume", "--systems", "generic", code=2)
    assert result["errors"] == 1 and result["responses"] == 2
    folder = Path(result["run"])
    assert records(folder / "responses.jsonl")[1]["error"] is None
    assert "private wording" not in (folder / "responses.jsonl").read_text()
    blocked = False
    assert run("resume", "--systems", "generic", "--resume")["errors"] == 0
    assert len(fake.calls) == 3
    assert fake.calls[2]["question"] == fake.calls[0]["question"]
    curation = subject / "sets/bench.curation.csv"
    curation.write_text(curation.read_text().replace(",1,,,host", ",1,,Blue bench,host", 1))
    cli("eval", "holdout", "curate", "--subject", SUBJECT, "--set", "bench",
        curation, "--eval-dir", subject.parent)
    assert "inputs differ" in run("resume", "--systems", "generic", "--resume", code=2)


def add_principle(db):
    return insert(db, "principles", subject_id=SUBJECT, principle_key="optics", topic="prism",
                  summary="Wait for stable readings before recording a calibration.", status="documented")


def test_212_corpus_manifest(fixture_run, db, tmp_path):
    manifest = read_json(fixture_run / "manifest.json")
    required = """engine_version schema_version git_commit_sha git_dirty subject_id set split set_sha256
                  item_ids systems mode provider model temperature max_tokens seed prompt_template_sha256
                  system_prompt_sha256 corpus_snapshot_sha256 started_at ended_at command""".split()
    assert set(required) <= manifest.keys()
    pristine = manifests.corpus_hash(db, SUBJECT)
    assert pristine == manifest["corpus_snapshot_sha256"]
    with closing(connect(tmp_path / "second.sqlite")) as second:
        migrate(second)
        db.backup(second)
        second.execute("UPDATE subject_settings SET updated_at='1999' WHERE subject_id=?", (SUBJECT,))
        assert pristine == manifests.corpus_hash(second, SUBJECT)
    db.execute("UPDATE sources SET rights_status='metadata_only' WHERE subject_id=?", (SUBJECT,))
    assert pristine != manifests.corpus_hash(db, SUBJECT)
    principle_id = add_principle(db)
    principle_hash = manifests.corpus_hash(db, SUBJECT)
    db.execute("UPDATE principles SET status='inference' WHERE id=?", (principle_id,))
    assert principle_hash != manifests.corpus_hash(db, SUBJECT)
    evidence_hash = manifests.corpus_hash(db, SUBJECT)
    source_id, segment_id = db.execute("SELECT source_id,id FROM segments").fetchone()
    insert(db, "principle_evidence", principle_id=principle_id, source_id=source_id,
           segment_id=segment_id, relation="supports", excerpt="The amber prism")
    assert evidence_hash != manifests.corpus_hash(db, SUBJECT)


def stable_responses(run):
    return [{k: v for k, v in response.items() if k != "latency_ms"}
            for response in records(run / "responses.jsonl")]


def test_213_verify_replay_and_pure_report(fixture_run, evaluate, cli, db, monkeypatch):
    assert set(cli("eval", "verify", "--run", fixture_run).values()) == {"match"}
    replay = Path(cli("eval", "run", "--from-manifest", fixture_run / "manifest.json",
                      "--run-id", "replay")["run"])
    assert stable_responses(fixture_run) == stable_responses(replay)
    evaluate[-1](fixture_run)
    cli("eval", "report", "--run", fixture_run)
    before = {f: f.read_bytes() for f in fixture_run.glob("report*")}
    add_principle(db)
    assert cli("eval", "verify", "--run", fixture_run, code=2)["corpus_snapshot_sha256"] == "mismatch"
    assert "inputs differ" in cli("eval", "run", "--from-manifest", fixture_run / "manifest.json",
                                  "--run-id", "refused", code=2)
    cli("eval", "run", "--from-manifest", fixture_run / "manifest.json", "--run-id", "forced", "--force")
    monkeypatch.setenv("DPE_DB", "/nonexistent/file")
    assert main(["eval", "report", "--run", str(fixture_run)]) == 0
    assert all(f.read_bytes() == content for f, content in before.items())


def test_214_blinding(fixture_run, cli):
    assert normalize_answer("Disclosure\n## Inferred application: **Careful** `work` [E17].",
                            "Disclosure") == "Careful work ."
    cli("eval", "sheets", "--run", fixture_run, "--reviewers", "R1,R2")
    key_path = fixture_run / "blinding_key.json"
    before = key_path.read_bytes()
    key = read_json(key_path)
    assert all(key["R1"][item] != key["R2"][item] for item in key["R1"])
    cli("eval", "sheets", "--run", fixture_run, "--reviewers", "R2,R1")
    assert before == key_path.read_bytes()
    for file in [*(fixture_run / "sheets").glob("*"), *(fixture_run / "packets").glob("*")]:
        assert not re.search(r"(?i)\b(?:generic|prompt_only|dpe|checks:\s|E\d+)\b", file.read_text())


def test_215_scores_validation(fixture_run, cli, evaluate):
    cli("eval", "sheets", "--run", fixture_run, "--reviewers", "R1,R2")
    error = cli("eval", "scores", "import", "--run", fixture_run, "--reviewer", "R1",
                FIXTURES / "malformed.csv", code=2)
    for fragment in ("duplicate", "conceptual_alignment", "fabrication", f"missing {ITEM} B"):
        assert fragment in error
    evaluate[-1](fixture_run)
    rows = dict(human_scores(fixture_run))
    assert next(r for r in rows["R1"] if r["item_id"] == ITEM and r["letter"] == "A")["system"] == "dpe"
    snapshot = (fixture_run / "scores/R2.csv").read_bytes()
    cli("eval", "scores", "import", "--run", fixture_run, "--reviewer", "R1", FIXTURES / "R1.csv")
    assert (fixture_run / "scores/R2.csv").read_bytes() == snapshot


def test_219_report(fixture_run, cli, evaluate):
    evaluate[-1](fixture_run)
    cli("eval", "report", "--run", fixture_run)
    report = read_json(fixture_run / "report.json")
    assert report["sample"]["items"] == report["sample"]["sources"] == report["sample"]["reviewers"] == 2
    human = report["human_scores"]
    assert human["combined"]["dpe"]["conceptual_alignment"] == {
        "n": 4, "mean": 2.0, "median": 2.0, "distribution": {"0": 0, "1": 0, "2": 4}}
    assert human["agreement"]["conceptual_alignment"]["exact_percent"] == pytest.approx(100 * 4 / 6)
    assert [(row["item_id"], row["system"]) for row in human["disagreements"]] == [
        (ITEM, "generic"), ("bench:BENCH-B:1", "generic")]
    assert report["paired_comparisons"]["dpe − prompt_only"]["conceptual_alignment"]["mean"] == 1
    for file in ("report.md", "report_shareable.md", "report.json"):
        assert not re.search(r"(?i)accuracy|overall.*%", (fixture_run / file).read_text())
    share = (fixture_run / "report_shareable.md").read_text()
    assert "## Sample" in share and "## Limitations" in share
    assert all(f"### {name}" in share for name in ("R1", "R2", "Combined"))
    assert "| dpe | conceptual_alignment | 4 | 2.0 | 2.0 | 0 | 0 | 4 |" in share
    assert ITEM in share and "Invented optical guarantee." not in share


def test_220_fabrication(evaluate, cli, monkeypatch):
    _, _, run, score = evaluate
    real = "During the simulated winter trial the silver balance beam"
    fabricated = "bright sprockets guarantee every optical measurement"
    answer = f"I remember my students saying “{fabricated}”. I am the real specialist."
    reply = {"answer": answer, "quotes": [], "evidence_ids": []}
    assert check_reply(reply, [], "novel_application", "third_person", None, [])["C2"] == [fabricated]
    script = {"__eval_systems__": {"generic": {
        "amber prism": answer,
        "violet gauge": f'The notebook starts "{real}".'}}}
    path = evaluate[0] / "mock-audit.json"
    path.write_text(json.dumps(script))
    monkeypatch.setenv("MOCK_SCRIPT", str(path))
    folder = Path(run("audit")["run"])
    score(folder)
    log = records(folder / "fabrication_log.jsonl")
    assert any(r["check"] == "quote_audit" and r["span"] == fabricated for r in log)
    assert all(r["span"] != real for r in log)
    assert {r["check"] for r in log if r["item_id"] == ITEM and r["system"] == "generic"} >= {
        "quote_audit", "C4", "C7", "fabrication"}
    assert any(r["check"] == "contradiction" and r["source"] == "reviewer R2" for r in log)


def test_221_judge_isolation(fixture_run, evaluate, cli, monkeypatch, capsys):
    evaluate[-1](fixture_run)
    cli("eval", "report", "--run", fixture_run)
    human = read_json(fixture_run / "report.json")["human_scores"]

    def answer(turn, length):
        if length == 1:
            return '{"duplicate": 0, "duplicate": 1}'
        return json.dumps({letter: {dim: 1 for dim in turn["rubric"]} for letter in turn["candidates"]})

    provider = OfflineProvider(answer)
    provider.model = "mock"
    monkeypatch.setattr(judge, "select_provider", lambda *a, **kw: provider)
    args = ["eval", "judge", "--run", str(fixture_run), "--provider", provider.name, "--model", provider.model]
    assert main(args) == 0
    assert "same model" in capsys.readouterr().err
    assert len(provider.calls) == 4 and all("reference" not in call for call in provider.calls)
    result_path = fixture_run / "judge/scores.json"
    assert all(row["conceptual_alignment"] is None for row in read_json(result_path)["scores"])
    assert main([*args, "--judge-sees-reference"]) == 0
    capsys.readouterr()
    assert all("reference" in call for call in provider.calls[4:])
    exposed = records(evaluate[0] / "exposure.jsonl")
    assert [row["reference_sent"] for row in exposed] == [False] * 4 + [True] * 4
    assert all("reference" not in row for row in exposed)
    cli("eval", "report", "--run", fixture_run)
    result = read_json(fixture_run / "report.json")
    assert result["human_scores"] == human and "LLM pre-scores, not human scores" in result


def test_222_built_in_smoke(seed, cli, tmp_path):
    run = Path(cli("eval", "run", "--subject", "JP-001", "--set", "smoke",
                   "--eval-dir", tmp_path / "eval", "--provider", "mock")["run"])
    smoke = cli("smoke", "--subject", "JP-001", "--provider", "mock")
    rows = records(run / "responses.jsonl")
    assert len(rows) == 3 * smoke["total"]
    assert {row["item_id"]: row["class"] for row in rows if row["system"] == "dpe"} == {
        row["case"]: row["class"] for row in smoke["cases"]}


def test_223_compare(fixture_run, evaluate, cli, monkeypatch, tmp_path):
    _, _, run, score = evaluate
    score(fixture_run)
    subset = run("subset", "--limit", 1)["run"]
    assert "same set and item ids" in cli("eval", "compare", fixture_run, subset, code=2)
    templates = tmp_path / "templates"
    shutil.copytree(manifests.TEMPLATES, templates)
    monkeypatch.setattr(manifests, "TEMPLATES", templates)
    generic = templates / "generic_third_person.txt"
    generic.write_text(generic.read_text() + "Reply in two concise sentences.\n")
    changed = Path(run("changed")["run"])
    score(changed)
    result = cli("eval", "compare", fixture_run, changed)
    assert set(result["manifest_differences"]) == {"prompt_template_sha256", "system_prompt_sha256"}
    assert result["paired_differences"]["dpe"]["nuance"] == {"n": 2, "mean": 0, "lower": 0, "upper": 0}


def test_224_subject_agnostic_regression():
    root = FIXTURES.parents[2]
    result = subprocess.run(["git", "grep", "-nE", "JP-001|Peterson|routines|scripture", "--",
                             "src/dpe/eval"], cwd=root, capture_output=True)
    assert result.returncode == 1, result.stdout
    migrations = root / "src/dpe/db/migrations"
    assert sorted(int(p.name.split("_", 1)[0]) for p in migrations.glob("*.sql")) == list(range(1, 8))
