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
