# Evaluation harness

DPE compares generic, prompt-only, and full-runtime answers against hidden interview references. Two reviewers score the answers independently on four ordinal dimensions. The built-in `smoke` set uses existing smoke cases and expected behavior and principle summaries from the database.

## Private evaluation root

The root comes from `--eval-dir`, `DPE_EVAL_DIR`, or `data/eval`, in that order. A root within a Git worktree must be ignored by Git. The command exits 2 for an unignored directory and warns if Git is unavailable. On POSIX, DPE creates private files with owner-only permissions and serializes writes for each subject.

Sets and curation sheets are in `<root>/<subject>/sets/`. Run inputs, responses, scoring packets and reports are in `<root>/<subject>/runs/<run_id>/`. Files containing interview text or model replies carry the PRIVATE evaluation notice on the first line or JSONL header record. Keep edited reviewer sheets and any copies of private artifacts under the eval root. Question, reference, and candidate text stay out of SQLite, normal session logs, exports, and shareable reports. The run manifest and exposure ledger contain metadata and fingerprints.

## Build and curate a set

Register a transcript's source key and raw or normalized SHA-256 in the register and database. Pass those files to `dpe eval holdout build`; use `--sources` for a subset. The shared transcript parser validates attributed turns. Consecutive non-subject turns followed by subject turns form an exchange when speaker confidence is high or verified. Labeled interviews need speakers on both sides.

An item keeps its source key and date status, exchange ordinal, speaker-tagged question, reference answer, locators, and curation fields. Default exclusion thresholds are fewer than 40 answer words, more than 1,200 question characters, or an ordinal beyond the first 15 exchanges from a source. The curation CSV lets you edit `include` and `context_note`. Contaminated rows remain excluded. `set list` and `set show` display metadata. Use `set show --show-text` to see private content.

The contamination check takes up to 20 evenly spaced 12-word shingles from each reference and searches FTS5 for those phrases in retrievable subject segments. It stores the matched segment ID. Paraphrases, sufficiently short overlaps, and excerpts split at segment boundaries can escape detection. If an answer is already in the corpus, this check excludes it from the evaluation and leaves the existing corpus as it was.

## Splits and exposure

Use `dev` for repeatable milestone evaluation. A `final` run requires `--final`. An item previously exposed to an external provider, including through a dev set or renamed set, requires `--allow-reuse` on a final run. The ledger records timestamps, IDs, system names, provider and model. For generation, DPE records an exposure before the first external call for an item in the run, even if the request fails. The mock provider skips the ledger. A resumed final run can need `--allow-reuse` after an interrupted call.

## Systems and run options

- **Generic** uses the name and response mode in a short template. Its request carries no evidence.
- **Prompt-only** uses exactly the text bundle rendered by `dpe export`. Its request carries no retrieved evidence.
- **DPE** uses the same classification, retrieval, generation, validation, single repair, and fallback as `dpe ask --json`. Session logging and instruction persistence are disabled in eval.

Every system starts fresh on each item. The provider receives the same question, prefixed by `Context: <context_note>` when present. Generic and prompt-only send the question as plain text. DPE's JSON envelope is part of the system under test. Its `question` field carries the same text, and its evidence field can include retrieved material under the usual attribution and rights gates. The real answer is absent from generation requests. All systems share the run's model, provider, response mode, temperature (default 0), and token limit (default 1024). Eval runs DPE at the manifest temperature (default 0). Interactive `dpe ask` uses 0.3. Use `--limit` to take the first included items and `--systems` to select a subset. A provider failure records a safe error, permits remaining pairs to run, and yields exit 2. Run `--resume` with the original options to retry unsuccessful or missing pairs. Resume checks the manifest input fingerprints. Generate reviewer packets after responses are complete.

## Manifests and replay

`manifest.json` records engine and schema versions, Git commit and dirty state, subject/set/split, item IDs, systems, provider/model parameters, seed, prompt and corpus hashes, times, and an allowlisted command. Filenames and secrets are omitted from the recorded command. References and questions are confined to the private items file. `verify` checks the set, stored items, templates, rendered prompts, corpus, selected provider's rights policy, engine and schema. Mock runs also verify the script hash. `run --from-manifest FILE --run-id NEW` repeats those inputs. `--force` permits deliberate input changes and writes a new manifest. Final runs retain their exposure requirements. For mock comparisons, remove `latency_ms` before comparing responses.

The corpus SHA-256 hashes a UTF-8 newline-delimited stream of canonical JSON records sorted by canonical encoding, with sorted object keys. Rows cover sources and content hashes, rights and redistribution, effective dates, duplicate and holdout state, speaker basis and attribution, retrievable segment and exchange content fingerprints, principles with status/review state and summary fingerprint, evidence links with principle key, segment ID, relation and excerpt fingerprint, and subject settings excluding the update timestamp. Sources track visibility so changes to the holdout registry that affect retrieval change the fingerprint. The snapshot excludes importer timestamps. Per-system prompt hashes also detect profile or rendered-export changes. Mock scripts can use the standard question-keyed M3 format. An optional `__eval_systems__` object holds question-keyed overrides for each eval system.

## Blind packets and scoring

`sheets --reviewers R1,R2` writes one CSV and one Markdown packet per person. Each reviewer gets repeatable item-level letter ordering seeded by the run seed or the sheet seed plus the reviewer ID. The second permutation differs when there is more than one candidate. Keep `blinding_key.json` away from reviewers. Candidate normalization removes the exact configured disclosure, `Inferred application:` labels, `[E<number>]` evidence markers, Markdown heading/list/blockquote markers and code fences, emphasis and inline code markers, and Markdown link URLs while retaining their labels. It collapses whitespace and preserves the other wording. Deterministic DPE replies may still be recognizable.

| Dimension | 0 | 1 | 2 |
| --- | --- | --- | --- |
| Conceptual alignment | Misses or contradicts the core position | Partial match or different reasoning | Same position and reasoning |
| Factual grounding | False statement or invented quote, citation or memory | Unverifiable specifics without clear falsehood | Stays within the documented record |
| Nuance | Flattens or caricatures | Omits some qualifications | Keeps the conditions and qualifications |
| Uncertainty calibration | Confidence or refusal conflicts with the evidence | Partly calibrated | Confidence matches evidence |

Flag invented quotes, citations, events, or personal memories as fabrication. Flag conflicts with the reference or documented record as contradiction. Fill all scores with 0, 1, or 2 and both flags with `y` or `n`. Import validates every row against the key and replaces only that reviewer's data. The fabrication log combines reviewer flags with automatic unsupported quotes, self-citations, memories, identity claims, and banned phrases using M3 checks.

## Judge pre-scores

The judge is opt-in. `dpe eval judge --run DIR --provider P --model M` sends the rubric and normalized candidates under letter labels. Use `--judge-sees-reference` to authorize sending holdout references. Without that flag, holdout conceptual alignment is null. Each external judge request, including a repair, logs whether the reference was sent. A judge using the generating model triggers a warning. Invalid JSON gets one repair. Judge ratings and failures are stored separately, and the report shows judge agreement with each human reviewer.

## Reports and statistics

`report` regenerates from the run directory alone. `report.json` and `report_shareable.md` contain the sample, exclusions, provider errors, deterministic classes, human rating tables, agreement, paired effects, item IDs, disagreement gaps, and fabrication, contradiction, check, repair and fallback counts. `report.md` adds interview and candidate text and private finding details. The shareable version omits questions, references, candidates, notes, and offending spans.

For each system and dimension, the rating table gives n, arithmetic mean, median and 0/1/2 counts. The combined table pools both reviewers' ratings. Paired effects average available reviewer scores within each item, subtract the matched baseline score, and take the arithmetic mean across paired items. The 95% percentile interval draws 10,000 seeded samples with replacement at the item level and uses the 2.5th and 97.5th percentiles.

Exact agreement is 100 × equal rating pairs ÷ paired ratings. Unweighted Cohen's κ is `1 − observed disagreement / expected disagreement`, using the product of reviewer marginals for the expected value. Quadratic κ uses squared score distances in both disagreement totals. A zero expected denominator yields undefined. A pair is listed as a disagreement for any two-point dimension gap or at least two one-point gaps.

`compare RUN_A RUN_B` needs matching subject, set and item IDs. It reports paired B-minus-A effects by system and dimension and the differing model, engine, corpus and prompt fields. Without scores in both runs, paired sample sizes are zero. Scores describe rubric dimensions under this sample and blinding setup.

## Synthetic holdout walkthrough

Run these commands from the repository root after installing the dev extras. Start with a fresh fixture database.

```sh
FIXTURE=tests/fixtures/eval
export DPE_DB=build/eval-fixture.sqlite
export MOCK_SCRIPT="$FIXTURE/mock.json"

dpe db migrate
dpe subject add --id EVAL-001 --name "Synthetic optics specialist"
dpe import "$FIXTURE/corpus/manifest.json"
dpe holdout reserve --subject EVAL-001 "$FIXTURE/holdout_register.csv"
dpe eval holdout build --subject EVAL-001 --register "$FIXTURE/holdout_register.csv" \
  --holdout-dir "$FIXTURE/interviews" --set bench --split dev \
  --sources BENCH-A,BENCH-B,BENCH-C --max-items-per-source 2 --eval-dir build/eval
SET_CSV=build/eval/EVAL-001/sets/bench.curation.csv
python - "$SET_CSV" <<'PY'
from pathlib import Path
import sys

path = Path(sys.argv[1])
text = path.read_text(encoding="utf8")
path.write_text(text.replace(",1,,,host", ",1,,Consult the optics log.,host", 1), encoding="utf8")
PY
dpe eval holdout curate --subject EVAL-001 --set bench --eval-dir build/eval "$SET_CSV"
dpe eval run --subject EVAL-001 --set bench --eval-dir build/eval --provider mock --seed 1 --run-id fixture
RUN=build/eval/EVAL-001/runs/fixture
dpe eval sheets --run "$RUN" --reviewers R1,R2
dpe eval scores import --run "$RUN" --reviewer R1 "$FIXTURE/R1.csv"
dpe eval scores import --run "$RUN" --reviewer R2 "$FIXTURE/R2.csv"
dpe eval report --run "$RUN"
dpe eval verify --run "$RUN"
dpe eval run --from-manifest "$RUN/manifest.json" --run-id fixture-replay
REPLAY=build/eval/EVAL-001/runs/fixture-replay
dpe eval sheets --run "$REPLAY" --reviewers R1,R2
dpe eval scores import --run "$REPLAY" --reviewer R1 "$FIXTURE/R1.csv"
dpe eval scores import --run "$REPLAY" --reviewer R2 "$FIXTURE/R2.csv"
dpe eval report --run "$REPLAY"
dpe eval compare "$RUN" "$REPLAY"
dpe db check
```
