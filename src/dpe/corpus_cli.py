from pathlib import Path

from dpe.db.connection import insert, subject
from dpe.errors import DPEError
from dpe.intake import intake
from dpe.intake_policy import change_rights, reserve, rights_file, tag_id, tag_slug, transaction
from dpe.models import Relation, Review, Rights
from dpe.retrieval.guards import SEGMENT_FROM, SUBJECT_SEGMENT, VISIBLE_DOCUMENT, VISIBLE_SOURCE
from dpe.retrieval.search import exchange_show


def register(top, sub, command):
    def group(name):
        return sub(command(top,name),"action")

    def scoped(group, action):
        parser = command(group,action)
        parser.add_argument("--subject",required=True)
        return parser

    scoped(group("duplicates"),"list")
    batch = group("intake")
    command(batch,"validate").add_argument("path",type=Path)
    p = scoped(batch,"import")
    p.add_argument("path",type=Path)
    p.add_argument("--rights",type=Path)
    for flag in ("--continue-on-error","--dry-run"):
        p.add_argument(flag,action="store_true")
    h = group("holdout")
    p = scoped(h,"reserve")
    p.add_argument("path",type=Path)
    p.add_argument("--files",type=Path)
    scoped(h,"list")
    r = group("rights")
    scoped(r,"list").add_argument("--status",choices=list(Rights))
    scoped(r,"apply").add_argument("path",type=Path)
    p = scoped(r,"set")
    p.add_argument("key")
    p.add_argument("--status",required=True,choices=list(Rights))
    p.add_argument("--note",required=True)
    p.add_argument("--redistributable",action="store_true")
    command(group("exchange"),"show").add_argument("id",type=int)
    t = group("tag")
    scoped(t,"list")
    for action in ("add","remove"):
        p = command(t,action)
        p.add_argument("--subject")
        target = p.add_mutually_exclusive_group(required=True)
        target.add_argument("--source")
        target.add_argument("--exchange",type=int)
        p.add_argument("tag")
    e = group("evidence")
    scoped(e,"list").add_argument("--principle")
    p = scoped(e,"link")
    p.add_argument("--principle",required=True)
    p.add_argument("--segment",type=int,required=True)
    p.add_argument("--excerpt")
    p.add_argument("--relation",choices=list(Relation),default="supports")
    p.add_argument("--note")
    g = group("principle")
    scoped(g,"list")
    p = scoped(g,"review")
    p.add_argument("key")
    p.add_argument("--state",required=True,choices=list(Review))
    p.add_argument("--note")


def one(db, query, params, error):
    row = db.execute(query,params).fetchone()
    if row is None:
        raise DPEError(error)
    return row


def source_row(db,sid,key):
    return one(db,"SELECT * FROM sources WHERE subject_id=? AND source_key=?",(sid,key),
               f"source_key {key}: source not found")


def corpus_command(db,a):
    sid = getattr(a,"subject",None)
    if sid:
        subject(db,sid)
    if a.command == "duplicates":
        return [dict(r) for r in db.execute("""SELECT p.*,s.source_key AS source_a,t.source_key AS source_b
            FROM possible_duplicates p JOIN documents a ON a.id=p.doc_a JOIN documents b ON b.id=p.doc_b
            JOIN sources s ON s.id=a.source_id JOIN sources t ON t.id=b.source_id
            WHERE s.subject_id=? AND t.subject_id=? ORDER BY p.doc_a,p.doc_b""",(sid,sid))]
    if a.command == "intake":
        return intake(db,a)
    if a.command == "holdout":
        if a.action == "reserve":
            return reserve(db,sid,a.path,a.files)
        return [dict(r) for r in db.execute("""SELECT source_key,date_value,reserved_on,
            sha256 IS NOT NULL AS has_sha256,url IS NOT NULL AS has_url,minhash IS NOT NULL AS has_minhash
            FROM holdouts WHERE subject_id=? ORDER BY source_key""",(sid,))]
    if a.command == "exchange":
        return exchange_show(db,a.id)
    if a.command == "rights":
        if a.action == "list":
            return [dict(r) for r in db.execute("""SELECT source_key,rights_status,rights_note,redistributable
                FROM sources WHERE subject_id=? AND (? IS NULL OR rights_status=?) ORDER BY source_key""",
                (sid,a.status,a.status))]
        changes = rights_file(a.path) if a.action == "apply" else {
            a.key:dict(rights_status=a.status,rights_note=a.note,redistributable=a.redistributable)}
        with transaction(db):
            for key,v in changes.items():
                old = source_row(db,sid,key)
                change_rights(db,old["id"],old,v["rights_status"],v["rights_note"],v["redistributable"],
                              "rights_file" if a.action == "apply" else "cli")
        return {"updated":len(changes)}
    if a.command == "tag":
        if a.action == "list":
            return [dict(r) for r in db.execute("SELECT name FROM tags WHERE subject_id=? ORDER BY name",(sid,))]
        with transaction(db):
            if a.source:
                if not sid:
                    raise DPEError("--subject required with --source")
                target = source_row(db,sid,a.source)["id"]
                table,col = "source_tags","source_id"
            else:
                row = one(db,"SELECT s.subject_id FROM exchanges x JOIN sources s ON s.id=x.source_id WHERE x.id=?",
                          (a.exchange,),f"exchange {a.exchange}: missing")
                if sid and sid != row[0]:
                    raise DPEError("exchange: subject mismatch")
                sid,target,table,col = row[0],a.exchange,"exchange_tags","exchange_id"
            if a.action == "add":
                tid = tag_id(db,sid,a.tag)
                db.execute(f"INSERT OR IGNORE INTO {table} VALUES(?,?,'cli')",(target,tid))
            else:
                db.execute(f"""DELETE FROM {table} WHERE {col}=? AND tag_id IN
                            (SELECT id FROM tags WHERE subject_id=? AND name=?)""",
                           (target,sid,tag_slug(a.tag)))
        return {"tag":a.tag}
    if a.command == "principle":
        if a.action == "list":
            return [dict(r) for r in db.execute("SELECT * FROM principles WHERE subject_id=? ORDER BY principle_key",(sid,))]
        if not db.execute("UPDATE principles SET review_state=?,review_note=? WHERE subject_id=? AND principle_key=?",
                          (a.state,a.note,sid,a.key)).rowcount:
            raise DPEError(f"principle {a.key}: missing")
        return {"principle":a.key,"review_state":a.state}
    if a.action == "list":
        return [dict(r) for r in db.execute(f"""SELECT p.principle_key,e.excerpt,e.locator,e.segment_id,e.relation,e.note
            FROM principle_evidence e JOIN principles p ON p.id=e.principle_id
            JOIN segments g ON g.id=e.segment_id {SEGMENT_FROM} WHERE p.subject_id=?
            AND (? IS NULL OR p.principle_key=?) AND {VISIBLE_DOCUMENT} AND ({SUBJECT_SEGMENT}) ORDER BY e.id""",
            (sid,a.principle,a.principle))]
    with transaction(db):
        principle = one(db,"SELECT id FROM principles WHERE subject_id=? AND principle_key=?",(sid,a.principle),
                        f"principle {a.principle}: missing")
        row = one(db,f"""SELECT g.*,s.subject_id,d.media_format,CASE
              WHEN s.subject_id<>? THEN 'different subject'
              WHEN NOT ({VISIBLE_SOURCE}) THEN 'holdout'
              WHEN s.rights_status IN ('unknown','metadata_only') THEN 'rights unavailable'
              WHEN d.duplicate_of IS NOT NULL OR g.duplicate_of IS NOT NULL THEN 'duplicate'
              WHEN g.attribution_confidence='low' OR s.speaker_basis='unlabeled' THEN 'low confidence'
              WHEN d.media_format='transcript' AND v.is_subject=0 THEN 'non-subject speaker'
              WHEN NOT COALESCE(({SUBJECT_SEGMENT}),0) THEN 'unverified attribution or authorship'
              ELSE NULL END AS problem
              FROM segments g {SEGMENT_FROM} WHERE g.id=?""",(sid,a.segment),
              f"segment {a.segment}: missing")
        if row["problem"]:
            raise DPEError(f"segment {a.segment}: {row['problem']} for {sid}")
        if a.excerpt is not None:
            if len(a.excerpt) > 300:
                raise DPEError(f"segment {a.segment}: excerpt exceeds 300 characters")
            if not a.excerpt.strip() or " ".join(a.excerpt.split()) not in " ".join(row["text"].split()):
                raise DPEError(f"excerpt not found verbatim in segment {a.segment}")
        evidence = insert(db,"principle_evidence",principle_id=principle[0],source_id=row["source_id"],
                          segment_id=a.segment,excerpt=a.excerpt,locator=row["locator"],relation=a.relation,note=a.note)
    return {"id":evidence}
