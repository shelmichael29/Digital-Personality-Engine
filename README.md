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
