from pathlib import Path

import pytest

from conftest import edit
from dpe.db.connection import insert
from dpe.ingest.importer import local_import
from dpe.retrieval.search import search
from test_corpus_intake import SID, authorized, batch, imported, register  # noqa: F401


def test_67_url_identity(batch,cli):
    first = authorized(batch)
    edit(first,lambda m:m["source"].update(url="https://youtube.com/shorts/Synthetic"))
    cli("import",first)
    other = authorized(batch,"C")
    edit(other,lambda m:m["source"].update(alt_urls=["https://youtu.be/Synthetic"]))
    assert "url https://www.youtube.com/watch?v=Synthetic already belongs to source SYN-A" in cli(
        "import",other,code=2)


def test_68_prefer_timestamps(batch,db):
    p = authorized(batch,"C")
    body = " ".join(f"signal{i}" for i in range(500))
    p.with_name("transcript.txt").write_text("SUBJ: " + body)
    local_import(db,p)
    p = authorized(batch,"D")
    p.with_name("transcript.txt").write_text("[00:00:01] SUBJ: " + body)
    local_import(db,p)
    rows = search(db,"signal1",SID)["segments"]
    assert rows and {r["source_key"] for r in rows} == {"SYN-D"}
    assert [r[0] for r in db.execute("SELECT duplicate_of FROM documents ORDER BY id")] == [2,None]


def test_69_exchange_order(batch,cli,db):
    local_import(db,authorized(batch))
    rows = db.execute("""SELECT prompt_first_segment,prompt_last_segment,answer_first_segment,
        answer_last_segment,start_ms,end_ms FROM exchanges ORDER BY ordinal""").fetchall()
    assert [tuple(r) for r in rows] == [(1,1,2,2,1000,10000),(3,3,4,4,10000,None)]
    hit = cli("search","heliotrope","--subject",SID,"--kind","exchanges")["exchanges"][0]
    assert "heliotrope" in hit["prompt"]["text"] and "heliotrope" not in hit["answer"]["text"]
    assert hit["evidence_side"] == "answer" and hit["prompt"]["role"] == "host"
    assert cli("exchange","show",str(hit["id"]))["answer"]["locator"]


def test_70_exchange_basis_and_confidence(batch,db):
    for key in ("B","C"):
        local_import(db,authorized(batch,key))
    assert not db.execute("SELECT 1 FROM exchanges").fetchone()
    p = authorized(batch)
    f = p.with_name("transcript.txt")
    f.write_text(f.read_text().replace("HOST: Why","HOST?: Why"))
    local_import(db,p)
    assert db.execute("SELECT count(*) FROM exchanges").fetchone()[0] == 1


@pytest.mark.parametrize("guard",["holdout","rights","duplicate"])
def test_71_exchange_guards(batch,cli,db,guard):
    local_import(db,authorized(batch))
    if guard == "holdout":
        register(batch,cli,source_key="SYN-A")
    elif guard == "rights":
        cli("rights","set","--subject",SID,"SYN-A","--status","metadata_only","--note","fixture")
    else:
        local_import(db,authorized(batch,"C"))
        db.execute("UPDATE documents SET duplicate_of=2 WHERE id=1")
    assert not search(db,"heliotrope",SID,kind="exchanges")["exchanges"]
    assert "unavailable" in cli("exchange","show","1",code=2)


def test_72_filters(batch,cli,db):
    imported(cli,batch)
    args = ["search","heliotrope","--kind","exchanges","--subject",SID]
    assert cli(*args,"--tag","bench-optics","--tag","measurement","--from","2019","--to","2021",
               "--source-type","podcast_episode")["exchanges"]
    for flags in (["--tag","bench-optics","--tag","absent"],["--from","2021"],["--to","2019"],
                  ["--source-type","lecture"]):
        assert not cli(*args,*flags)["exchanges"]
    db.execute("UPDATE sources SET date_value=NULL")
    assert not cli(*args,"--from","2000")["exchanges"]


def principle(db):
    insert(db,"principles",subject_id=SID,principle_key="P1",topic="Optics",summary="Glass",status="documented")


def test_73_evidence(batch,cli,db):
    local_import(db,authorized(batch))
    principle(db)
    cli("evidence","link","--subject",SID,"--principle","P1","--segment","2","--excerpt","violet gauge")
    hit = search(db,"optics",SID)["principles"][0]["sources"][0]
    assert hit["excerpt"] == "violet gauge" and hit["locator"] and hit["effective_date"] == "2020"


def test_74_bad_evidence(batch,cli,db):
    local_import(db,authorized(batch))
    principle(db)
    args = ["evidence","link","--subject",SID,"--principle","P1","--segment"]
    assert "not found verbatim" in cli(*args,"2","--excerpt","made up",code=2)
    assert "300" in cli(*args,"2","--excerpt","x"*301,code=2)
    assert "segment 1" in cli(*args,"1",code=2)
    local_import(db,authorized(batch,"B"))
    assert "segment 5" in cli(*args,"5",code=2)
    cli("subject","add","--id","OTHER","--name","Other")
    insert(db,"principles",subject_id="OTHER",principle_key="P1",topic="Test",summary="Other",status="documented")
    assert "OTHER" in cli("evidence","link","--subject","OTHER","--principle","P1","--segment","2",code=2)
    register(batch,cli,source_key="SYN-A")
    assert "segment 2" in cli(*args,"2",code=2)


def test_75_disputed(db,batch,cli):
    principle(db)
    cli("principle","review","--subject",SID,"P1","--state","disputed")
    assert cli("principle","list","--subject",SID)[0]["review_state"] == "disputed"


def test_76_unmapped_hint(batch,cli):
    p = authorized(batch)
    p.with_name("transcript.txt").write_text("SUBJ: Start.\nOK: This is prose.\n")
    assert "line 2: unmapped speaker OK — if this line is prose" in cli("import",p,code=2)


def test_77_agnostic_source_and_docs():
    for p in Path("src/dpe").rglob("*.py"):
        assert all(value not in p.read_text() for value in ("JP-001","Peterson"))
    for p in [Path("README.md"),*Path("docs").rglob("*.md")]:
        assert "github.com/" not in p.read_text()
