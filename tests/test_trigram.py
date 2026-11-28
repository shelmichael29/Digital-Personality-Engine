import random

from conftest import edit
from dpe.db.connection import connect
from dpe.db import migrate as migrations
from dpe.ingest.fingerprint import AUTO_DUPLICATE, POSSIBLE_DUPLICATE, signature3
from dpe.ingest.importer import local_import
from dpe.intake_policy import reserve
from dpe.retrieval.search import search
from test_corpus_intake import SID, authorized, register


def words(seed):
    rng = random.Random(seed)
    return [f"w{rng.randrange(50000)}" for _ in range(15000)]


def substitute(tokens):
    changed = tokens.copy()
    for i in random.Random(17).sample(range(len(tokens)),len(tokens)//20):
        changed[i] = f"substitution{i}"
    return changed


def material(batch,key,tokens):
    path = authorized(batch,key)
    path.with_name("transcript.txt").write_text("SUBJ: " + " ".join(tokens))
    return path


def private(batch,cli,db,tokens):
    folder = batch/"holdout"/"PRIVATE"
    folder.mkdir(exist_ok=True)
    (folder/"transcript.txt").write_text("SUBJ: " + " ".join(tokens))
    reserve(db,SID,register(batch,cli),batch/"holdout")


def test_78_retranscription_review(batch,db,cli):
    tokens = words(78)
    local_import(db,material(batch,"A",tokens))
    local_import(db,material(batch,"C",substitute(tokens)))
    row, = cli("duplicates","list","--subject",SID)
    assert POSSIBLE_DUPLICATE <= row["jaccard3"] < AUTO_DUPLICATE
    assert not db.execute("SELECT id FROM documents WHERE duplicate_of IS NOT NULL").fetchone()


def test_79_retranscription_holdout(batch,db,cli):
    tokens = words(79)
    private(batch,cli,db,tokens)
    assert "minhash3-jaccard (PRIVATE)" in cli("import",material(batch,"C",substitute(tokens)),code=2)


def test_80_padded_clip_is_refused(batch,db,cli):
    tokens = words(80)
    private(batch,cli,db,tokens)
    padding = words(800)[:9000]
    padded = padding[:4500] + tokens[6750:8250] + padding[4500:]
    path = material(batch,"C",padded)
    assert "containment (PRIVATE)" in cli("import",path,code=2)
    assert not db.execute("SELECT id FROM documents").fetchone()


def test_81_twenty_unrelated_sources(batch,db,cli):
    private(batch,cli,db,words(81))
    for seed in range(20):
        path = material(batch,"C",words(seed))
        edit(path,lambda m:m["source"].update(source_key=f"SYN-{seed}",url=f"https://fixture.invalid/{seed}"))
        local_import(db,path)
    assert not cli("duplicates","list","--subject",SID)
    assert db.execute("SELECT count(*) FROM documents").fetchone()[0] == 20


def test_82_late_containment_reservation(batch,db,cli):
    tokens = words(82)
    padding = words(820)[:9000]
    local_import(db,material(batch,"C",padding[:4500] + tokens[3000:4500] + padding[4500:]))
    assert search(db,tokens[3000],SID)["segments"]
    private(batch,cli,db,tokens)
    assert not search(db,tokens[3000],SID)["segments"]


def test_83_schema_two_upgrade(tmp_path,monkeypatch):
    db = connect(tmp_path/"upgrade.db")
    with monkeypatch.context() as patch:
        patch.setattr(migrations,"SCRIPTS",migrations.SCRIPTS[:2])
        patch.setattr(migrations,"VERSION",2)
        migrations.migrate(db)
    db.execute("INSERT INTO subjects(id,slug,display_name) VALUES('T','t','Example')")
    db.execute("""INSERT INTO sources(subject_id,source_key,title,source_type,date_precision,coverage,
        rights_status,rights_note,acquisition_method) VALUES('T','K','title','article','unknown',
        'full_text','owned_licensed','test','local_import')""")
    db.execute("INSERT INTO import_runs(kind,input_name,status) VALUES('local_import','fixture','success')")
    db.execute("""INSERT INTO documents(source_id,original_filename,media_format,language,sha256,byte_size,
        transcript_method,import_run_id) VALUES(1,'deleted.txt','text','en','abc',12,'not_applicable',1)""")
    for n,t in ((2,"green clock"),(1,"red dial")):
        db.execute("""INSERT INTO segments(document_id,source_id,ordinal,text,char_start,char_end,locator,
            attribution_confidence,content_hash,word_count) VALUES(1,1,?,?,0,8,'line','not_applicable',?,2)""",
            (n,t,t))
    prior = tuple(db.execute("SELECT * FROM documents").fetchone())
    assert migrations.migrate(db)["applied"] == [3]
    row = db.execute("SELECT * FROM documents").fetchone()
    assert tuple(row)[:len(prior)] == prior
    assert (row["minhash3"],row["shingles3"]) == signature3("red dial green clock")
    assert migrations.migrate(db)["applied"] == []
    assert migrations.check(db)["integrity"] == "ok"
    db.close()
