import json
import shutil
from pathlib import Path

import pytest

from dpe.cli import main
from dpe.db.connection import connect, insert
from dpe.db.migrate import migrate
from dpe.seed.legacy_v01 import seed_import

SEED = Path("subjects/JP-001/seed/v0.1.0")


@pytest.fixture
def db(tmp_path):
    con = connect(tmp_path / "test.sqlite")
    migrate(con)
    yield con
    con.close()


@pytest.fixture
def cli(tmp_path, capsys):
    def invoke(*args, code=0):
        actual = main(
            ["--db", str(tmp_path / "test.sqlite"), "--json", *map(str, args)]
        )
        output = capsys.readouterr()
        assert actual == code, output
        if code and not output.out:
            assert len([line for line in output.err.splitlines() if not line.startswith("warning: ")]) == 1
            return output.err
        return json.loads(output.out)

    return invoke


@pytest.fixture
def seed(db):
    return seed_import(db, SEED)


@pytest.fixture
def sample(db, tmp_path):
    insert(db, "subjects", id="TEST-001", slug="test-001", display_name="Synthetic")
    dest = tmp_path / "fixtures"
    shutil.copytree(Path("tests/fixtures"), dest)
    return dest / "sample.json"


def edit(path, fn):
    data = json.loads(path.read_text())
    fn(data)
    path.write_text(json.dumps(data))


@pytest.fixture
def turns(sample):
    def modify(data):
        data["files"] = [
            dict(path="turns.txt", format="transcript", transcript_method="human")
        ]
        data["speakers"] = {
            label: dict(display_name=label, role=role)
            for label, role in [("FINCH", "subject"), ("WREN", "guest")]
        }

    edit(sample, modify)
    return sample


def counts(db):
    return {
        name: db.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0]
        for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }


@pytest.fixture
def batch(tmp_path,cli,db):
    path = tmp_path / "batch"
    shutil.copytree(Path("tests/fixtures/batch"),path)
    cli("subject","add","--id","TEST-002","--name","Synthetic")
    return path


