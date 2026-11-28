import csv
import hashlib
import json
import os
import subprocess
import sys
import shutil
from pathlib import Path

import pytest

from dpe.catalog import CATALOG_COLUMNS
from dpe.cli import main
from dpe.db.connection import connect, insert
from dpe.db.migrate import check, migrate
from dpe.ingest.importer import local_import
from dpe.intake import inspect_batch
from dpe.intake_policy import reserve
from dpe.retrieval.search import search
from conftest import SEED, counts, edit

BATCH = Path("tests/fixtures/batch")
SID = "TEST-002"


def manifest(batch,key="A"):
    return batch / "sources" / ("SYN-" + key) / "manifest.json"


def authorized(batch,key="A"):
    p = manifest(batch,key)
    edit(p,lambda m:m["source"].update(rights_status="owned_licensed"))
    return p


def imported(cli,batch):
    return cli("intake","import",batch,"--subject",SID,"--rights",batch/"rights.csv","--continue-on-error",code=2)


def register(batch,cli,**values):
    row = dict(source_key="PRIVATE",sha256="",date_value="",reason_selected="fixture",
               reserved_on="2026-01-01",reserved_by="fixture",url="")
    row.update(values)
    path = batch / "register.csv"
    with path.open("w",newline="") as f:
        writer = csv.DictWriter(f,fieldnames=list(row))
        writer.writeheader()
        writer.writerow(row)
    cli("holdout","reserve","--subject",SID,path)
    return path


def test_42_seeded_m1_upgrade(tmp_path):
    # Execute the actual immutable M1 importer and retrieval code against a fresh database.
    legacy = tmp_path / "legacy"
    legacy.mkdir()
    revision = "9191e31403af5f3824f5540c30c612f1c8d6eb31"
    paths = subprocess.check_output(["git","ls-tree","-r","--name-only",revision,"src/dpe"],text=True).splitlines()
    for path in paths:
        dest = legacy / path
        dest.parent.mkdir(parents=True,exist_ok=True)
        dest.write_bytes(subprocess.check_output(["git","show",f"{revision}:{path}"]))
    database = tmp_path/"m1.db"
    def legacy_cli(*args):
        output = subprocess.check_output(
            [sys.executable,"-m","dpe.cli","--db",str(database),"--json",*map(str,args)],
            env={**os.environ,"PYTHONPATH":str(legacy/"src")},cwd=legacy,text=True)
        return json.loads(output)
    assert legacy_cli("db","migrate")["version"] == 1
    legacy_cli("seed","import",SEED.resolve())
    legacy_cli("subject","add","--id","TEST-001","--name","Synthetic")
    legacy_cli("import",Path("tests/fixtures/sample.json").resolve())
    transcript = json.loads((BATCH/"sources/SYN-A/manifest.json").read_text())
    transcript.update(manifest_version=1,subject_id="TEST-001")
    transcript["source"].update(rights_status="owned_licensed")
    for field in ("date_basis","speaker_basis"):
        transcript["source"].pop(field)
    path = tmp_path/"manifest.json"
    path.write_text(json.dumps(transcript))
    shutil.copyfile(BATCH/"sources/SYN-A/transcript.txt",tmp_path/"transcript.txt")
    legacy_cli("import",path)
    queries = [("copper","TEST-001"),("gauge","TEST-001"),("responsibility","JP-001")]
    old_results = [legacy_cli("search",query,"--subject",subject) for query,subject in queries]
    db = connect(database)
    for name,url in (("ALIAS","https://fixture.invalid/A#part"),("OPAQUE","legacy reference")):
        db.execute("""INSERT INTO sources(subject_id,source_key,title,url,source_type,date_precision,coverage,
                   rights_status,rights_note,acquisition_method)
                   VALUES('TEST-001',?,?,?,'article','unknown','metadata_only','unknown','fixture','manual_entry')""",
                   (name,name,url))
    def snapshots():
        return {t:[tuple(r) for r in db.execute(f"SELECT * FROM {t} ORDER BY 1")] for t in
                ("subjects","subject_assets","principles","principle_evidence","sources","segments",
                 "documents","import_runs","evaluation_cases","evaluation_case_principles","speakers")}
    def hits():
        return [[r[0] for r in db.execute(f"SELECT rowid FROM {t} WHERE {t} MATCH ? ORDER BY rowid",(q,))]
                for t,q in (("principles_fts","responsibility"),("segments_fts","copper"))]
    before,found = snapshots(),hits()
    assert all(found)
    migrate(db)
    assert db.execute("SELECT count(*) FROM source_urls WHERE url='https://fixture.invalid/A'").fetchone()[0] == 1
    assert db.execute("SELECT canonical_url FROM sources WHERE source_key='OPAQUE'").fetchone()[0] is None
    after = snapshots()
    for table,rows in before.items():
        assert [r[:len(old)] for r,old in zip(after[table],rows,strict=True)] == rows
    for (query,subject),old in zip(queries,old_results,strict=True):
        new = search(db,query,subject)
        for kind,items in old.items():
            identity = "segment_id" if kind == "segments" else "principle_key"
            assert [i[identity] for i in items] == [i[identity] for i in new[kind]]
            assert [i["snippet"] for i in items] == [i["snippet"] for i in new[kind]]
    assert hits() == found and check(db)["fts"] == "ok"
    db.close()


def test_43_noop_and_future(db,cli):
    assert migrate(db)["applied"] == []
    db.execute("PRAGMA user_version=5")
    assert "newer" in cli("db","migrate",code=2)


def test_44_principles_fts(db,seed):
    row = db.execute("SELECT id FROM principles ORDER BY id LIMIT 1").fetchone()
    db.execute("UPDATE principles SET review_state='disputed',summary='frostglass' WHERE id=?",row)
    assert db.execute("SELECT rowid FROM principles_fts WHERE principles_fts MATCH 'frostglass'").fetchone()[0] == row[0]
    new = insert(db,"principles",subject_id="JP-001",principle_key="NEW",topic="glassneedle",
                 summary="test",status="documented")
    db.execute("DELETE FROM principles WHERE id=?",(new,))
    assert not db.execute("SELECT rowid FROM principles_fts WHERE principles_fts MATCH 'glassneedle'").fetchall()
    assert check(db)["fts"] == "ok"


def test_45_schema_enum_parity(db):
    from test_migrations import test_38_sql_enum_lists_match_models
    test_38_sql_enum_lists_match_models(db)


def test_46_v1(sample,db):
    assert local_import(db,sample)["counts"]["segments"] == 2


def test_47_missing_basis(batch,cli):
    assert "speaker_basis" in cli("import",authorized(batch,"E"),code=2)


@pytest.mark.parametrize("kind",["podcast_episode","interview_transcript"])
def test_48_verified_solo_type(batch,cli,kind):
    p = authorized(batch,"C")
    edit(p,lambda m:m["source"].update(source_type=kind))
    assert f"single_speaker_verified not allowed for {kind}" in cli("import",p,code=2)


def test_49_unlabeled(batch,db):
    local_import(db,authorized(batch,"B"))
    assert not search(db,"Marshlight",SID)["segments"]
    assert search(db,"Marshlight",SID,speaker="any")["segments"][0]["attribution_confidence"] == "low"


def test_50_authorship(sample,cli):
    edit(sample,lambda m:m.update(manifest_version=2))
    edit(sample,lambda m:m["source"].update(date_basis="published",source_type="other"))
    assert "authored_by_subject" in cli("import",sample,code=2)
    edit(sample,lambda m:m["source"].update(authored_by_subject=False))
    cli("import",sample)
    assert not cli("search","copper","--subject","TEST-001")["segments"]


def test_51_dates(batch,db):
    p = authorized(batch)
    edit(p,lambda m:m["source"].update(recording_date="2019-02",date_basis="recorded"))
    local_import(db,p)
    hit = search(db,"gauge",SID)["segments"][0]
    assert (hit["effective_date"],hit["date_basis"]) == ("2019-02","recorded")


def test_52_manifest_holdout(batch,cli):
    p = authorized(batch)
    edit(p,lambda m:m.update(is_holdout=True))
    assert "holdouts are never imported" in cli("import",p,code=2)


def test_53_key(batch,cli):
    register(batch,cli,source_key="SYN-A")
    assert "holdout refused by source_key" in cli("import",authorized(batch),code=2)


def test_54_sha(batch,cli):
    raw = manifest(batch).with_name("transcript.txt").read_bytes()
    register(batch,cli,sha256=hashlib.sha256(raw).hexdigest())
    assert "holdout refused by sha256" in cli("import",authorized(batch),code=2)


def test_55_url(batch,cli):
    register(batch,cli,url="https://www.youtube.com/watch?v=fixture")
    p = authorized(batch)
    edit(p,lambda m:m["source"].update(alt_urls=["https://youtu.be/fixture"]))
    assert "holdout refused by url" in cli("import",p,code=2)


def test_56_minhash_privacy(batch,cli,db):
    private = batch/"holdout"/"PRIVATE"
    private.mkdir()
    body = "SUBJ: " + " ".join(f"crystal{i}" for i in range(400))
    (private/"transcript.txt").write_text(body)
    path = register(batch,cli)
    reserve(db,SID,path,batch/"holdout")
    p = authorized(batch,"B")
    p.with_name("transcript.txt").write_text(body + " ending")
    assert "holdout refused by minhash" in cli("import",p,code=2)
    for table in counts(db):
        for row in db.execute(f'SELECT * FROM "{table}"'):
            assert all("crystal0" not in v for v in row if isinstance(v,str))


@pytest.mark.parametrize("signal",["source_key","sha256","url","minhash"])
def test_57_registered_after_import(batch,db,cli,signal):
    local_import(db,authorized(batch))
    doc = db.execute("SELECT * FROM documents").fetchone()
    identities = {"source_key":"SYN-A", "sha256":doc["raw_sha256"],
                  "url":"https://fixture.invalid/A", "minhash":doc["minhash"]}
    values = {"source_key":"PRIVATE", signal:identities[signal]}
    insert(db,"holdouts",subject_id=SID,reserved_on="2026-01-01",**values)
    if signal == "url":
        db.execute("DELETE FROM source_urls")
        db.execute("UPDATE sources SET canonical_url=NULL")
    for speaker in ("any","subject"):
        assert not any(search(db,"gauge",SID,speaker=speaker).values())


def test_58_holdout_directory_unread(batch,monkeypatch):
    original = Path.open
    def checked(path,*args,**kwargs):
        assert batch/"holdout" not in path.parents
        return original(path,*args,**kwargs)
    monkeypatch.setattr(Path,"open",checked)
    inspect_batch(batch)


def test_59_rights(batch,db,cli):
    result = imported(cli,batch)
    assert "rights file" in result["skipped"]["SYN-H"]
    assert db.execute("SELECT count(*) FROM rights_events WHERE origin='rights_file'").fetchone()[0] >= 3
    path = batch/"limited.csv"
    path.write_text("source_key,rights_status,rights_note,redistributable\nSYN-A,open_license,fixture,true\n")
    cli("rights","apply","--subject",SID,path)
    assert db.execute("SELECT new_status FROM rights_events ORDER BY id DESC").fetchone()[0] == "open_license"


def test_60_revoke(batch,db,cli):
    local_import(db,authorized(batch))
    before = db.execute("SELECT count(*) FROM segments").fetchone()[0]
    cli("rights","set","--subject",SID,"SYN-A","--status","unknown","--note","review")
    assert not any(search(db,"gauge",SID).values())
    assert db.execute("SELECT count(*) FROM segments").fetchone()[0] == before


def test_61_validation_errors(batch,db):
    shutil.rmtree(batch/"sources"/"SYN-H")
    (batch/"sources"/"EXTRA").mkdir()
    manifest(batch,"C").with_name("transcript.txt").write_text("SUBJ: updated")
    before = counts(db)
    _,issues = inspect_batch(batch,db)
    assert {i["field"] for i in issues} >= {"source_key","url","minhash","manifest","sha256"}
    assert all(set(i) >= {"file","source_key","field","reason"} for i in issues)
    assert counts(db) == before
    assert main(["--db",str(batch/"absent"),"intake","validate",str(batch)]) == 2


def test_62_warnings(batch):
    path = batch/"catalog.csv"
    with path.open() as f:
        rows = list(csv.DictReader(f))
    for row in rows:
        row["recording_date"] = row["date_value"]
        row["speakers_count"] = "1"
    with path.open("w",newline="") as f:
        writer = csv.DictWriter(f,fieldnames=CATALOG_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    edit(manifest(batch,"C"),lambda m:m["source"].update(title="EP 12 | Fictional guest"))
    _,issues = inspect_batch(batch)
    assert {i["field"] for i in issues if i["severity"] == "warning"} == {"speaker_basis","recording_date"}


def test_63_continue_repeat(batch,cli):
    first = imported(cli,batch)
    assert first["imported"] == 4 and len(first["skipped"]) == 4
    again = imported(cli,batch)
    assert again["unchanged"] == 4 and again["imported"] == 0


def test_64_dry_run(batch,cli,db):
    before = counts(db)
    cli("intake","import",batch,"--subject",SID,"--continue-on-error","--rights",batch/"rights.csv","--dry-run",code=2)
    assert counts(db) == before


def test_65_metadata(batch,cli,db):
    imported(cli,batch)
    assert db.execute("SELECT duration_min FROM source_metadata LIMIT 1").fetchone()[0] == 50
    assert {r[0] for r in db.execute("SELECT name FROM tags")} == {"bench-optics","measurement"}
    assert {r[0] for r in db.execute("SELECT origin FROM source_tags")} == {"catalog"}

def test_84_legacy_other_requires_authorship(sample,cli,db):
    edit(sample,lambda m:m["source"].update(source_type="other"))
    cli("import",sample)
    assert db.execute("SELECT authored_by_subject FROM sources").fetchone()[0] == 0
    assert not cli("search","copper","--subject","TEST-001")["segments"]


def test_85_partial_import_returns_summary(batch,cli):
    summary = imported(cli,batch)
    assert summary["imported"] and summary["skipped"]
    assert imported(cli,batch)["unchanged"] == summary["imported"]
