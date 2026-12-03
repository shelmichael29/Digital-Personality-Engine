# Digital Personality Engine
Offline source-grounded retrieval for authorized material. Requires Python 3.11+ and SQLite FTS5.

```sh
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
ruff check .
pytest -q
dpe db migrate
dpe seed import subjects/JP-001/seed/v0.1.0
dpe stats --subject JP-001
dpe search "responsibility" --subject JP-001
dpe search "order chaos" --subject JP-001 --json
dpe subject add --id TEST-001 --name "Synthetic fixture subject"
dpe import tests/fixtures/sample.json --dry-run
dpe db check
```

Use `dpe --help` or subcommand help for options. Global flags include --db, --json, --debug and --quiet. Exit codes are 0 success, 1 unexpected failure, 2 invalid input, and 3 failed integrity checks. See [architecture](docs/architecture.md), [schema](docs/schema.md), [manifest format](docs/import_manifest.md), and [seed mapping](docs/seed_migration_jp001_v0.1.md).

## Corpus intake examples

The example batch includes a malformed manifest, URL and text duplicates, an unassessed source, and a reserved source. Validation reports errors and exits 2. The import example deliberately continues with eligible rows.

```sh
pip install -e ".[dev]" && ruff check . && pytest -q && pytest -q -m slow
dpe db migrate
dpe seed import subjects/JP-001/seed/v0.1.0
dpe subject add --id TEST-002 --name "Synthetic batch subject"
dpe holdout reserve --subject TEST-002 tests/fixtures/batch/holdout_register.csv --files tests/fixtures/batch/holdout
dpe intake validate tests/fixtures/batch
dpe intake import tests/fixtures/batch --subject TEST-002 --rights tests/fixtures/batch/rights.csv --continue-on-error
dpe intake import tests/fixtures/batch --subject TEST-002 --rights tests/fixtures/batch/rights.csv --continue-on-error
dpe search heliotrope --subject TEST-002 --kind exchanges --json
dpe search gauge --subject TEST-002 --tag bench-optics --from 2019 --to 2021
dpe evidence list --subject TEST-002
dpe db check
```

See [batch intake](docs/batch_intake.md) for the catalog format and private reservation workflow.

## Conversation and portable export

From a clean checkout, install and run the test commands above, then run the following offline example. The two turns share a session so the sources request can resolve the preceding answer.

```sh
dpe db migrate
dpe seed import subjects/JP-001/seed/v0.1.0
dpe subject settings --subject JP-001
dpe ask --subject JP-001 "Are you really him?"
dpe ask --subject JP-001 "Should I make happiness my main goal?" --session data/sessions/demo.jsonl --json
dpe ask --subject JP-001 "What's that based on?" --session data/sessions/demo.jsonl
dpe ask --subject JP-001 "What do you think about events in 2031?"
dpe smoke --subject JP-001 --mode first_person
dpe smoke --subject JP-001 --mode third_person
dpe export --subject JP-001 --out build/export --timestamp 2026-01-01T00:00:00Z
dpe db check
```

Use `dpe chat --subject JP-001` for an interactive session. For a manual live smoke run, set the provider, model and corresponding API key in your environment, then run `DPE_LIVE=1 pytest -q -m live`. See [runtime](docs/runtime.md) and [export](docs/export.md).

## Evaluation

Run the three-system comparison offline against the built-in smoke cases after installing the development extras.

```sh
pip install -e ".[dev]" && ruff check . && pytest -q && pytest -q -m slow
dpe db migrate
dpe seed import subjects/JP-001/seed/v0.1.0
dpe eval run --subject JP-001 --set smoke --eval-dir build/eval --seed 1
dpe eval sheets --run build/eval/JP-001/runs/<run_id> --reviewers R1,R2
dpe db check
```

Replace `<run_id>` with the ID printed by the run. The synthetic fixture walkthrough covers holdout build and curation, importing completed sheets, reporting, verifying, replaying, and comparing. [Evaluation guide](docs/eval.md)

### Manual walkthrough for real holdouts

On the machine that holds the private transcripts, set `DPE_PROVIDER`, `DPE_MODEL`, and the provider's API key in your environment. Select only the registered development sources. Replace the example source keys and run ID with your own.

```sh
dpe eval holdout build --subject JP-001 --register intake/holdout_register.csv \
  --holdout-dir intake/holdout --set dev-baseline --split dev --sources KEY1,KEY2,KEY3
# Edit include and context_note in data/eval/JP-001/sets/dev-baseline.curation.csv.
dpe eval holdout curate --subject JP-001 --set dev-baseline data/eval/JP-001/sets/dev-baseline.curation.csv
dpe eval run --subject JP-001 --set dev-baseline --seed 1 --run-id dev-review
RUN=data/eval/JP-001/runs/dev-review
dpe eval sheets --run "$RUN" --reviewers R1,R2
# Give each reviewer only their own CSV and packet, then import the completed sheets.
dpe eval scores import --run "$RUN" --reviewer R1 "$RUN/sheets/R1.csv"
dpe eval scores import --run "$RUN" --reviewer R2 "$RUN/sheets/R2.csv"
dpe eval report --run "$RUN"
```

Use `report_shareable.md` for review. Keep the run directory and private report local. The generation provider receives the holdout questions and any context notes. Keep final holdouts for M8.

## Family vaults

M5 adds private family vaults alongside public vaults. Run the fictional recording walkthrough before importing any material. The walkthrough uses the local mock and generates a speech-free WAV fixture.

```sh
pip install -e ".[dev]" && ruff check . && pytest -q && pytest -q -m slow
dpe db migrate
dpe seed import subjects/JP-001/seed/v0.1.0
dpe smoke --subject JP-001 --mode first_person
python tests/fixtures/family/walkthrough.py --root build/m5-family-demo
dpe db check
```

The family CLI uses a trusted local viewer declaration. Restrict OS access to the vault and enable disk encryption. Keep real family recordings outside milestone testing. [Vaults](docs/vaults.md) · [Consent](docs/consent.md) · [Recording packages](docs/recordings.md)

## Local transcription

Install `pip install -e ".[asr]"` and FFmpeg to use locally prepared WhisperX models. DPE never downloads model files. Run `dpe asr check --model-dir DIR --write-lock` after preparing the documented layout. See [Transcription](docs/transcription.md) for model custody, consent, anonymous speaker mapping and quality measurement.

The offline synthetic family walkthrough includes transcription with `--engine mock`, two-file timeline import, quarantine, clips, a benchmark and staging deletion.

```sh
python tests/fixtures/family/walkthrough.py --root build/m5-family-demo
```

Manual model check after review, with operator-prepared reference packages and local model files:

```sh
dpe asr bench --engine whisperx --model-dir DIR --ref REFERENCE_PACKAGES --hyp-out PRIVATE_REPORT_DIR --viewer OWNER
dpe asr score --ref REFERENCE_PACKAGES --hyp PRIVATE_REPORT_DIR --out PRIVATE_SCORE_DIR --viewer OWNER
```

Personal benchmark output must be inside `<vault dir>/eval/asr/`. Use `--threads N` to control CPU parallelism. The benchmark saves each hypothesis and separates model-loading time from inference RTF.
