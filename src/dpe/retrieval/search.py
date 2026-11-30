from dpe.db.connection import subject
from dpe.errors import DPEError
from dpe.ingest.manifest import normalized_date
from dpe.intake_policy import tag_slug
from dpe.vault.access import bind_access
from .guards import EXCHANGE_FROM, SEGMENT_FROM, SUBJECT_SEGMENT, VISIBLE_DOCUMENT, VISIBLE_EXCHANGE, VISIBLE_PRINCIPLE_EVIDENCE, VISIBLE_SEGMENT
from .query import expression

PROVENANCE = "s.source_key,s.title,s.source_type,s.date_value,s.date_raw,s.coverage,s.rights_status,s.date_basis,COALESCE(s.recording_date,s.date_value) AS effective_date"


def search(db, query, sid, kind="all", limit=8, match="any", speaker="subject", statuses=(),
           exclude_inference=False, tags=(), from_date=None, to_date=None, source_types=(), *, access=None, external=False):
    if subject(db, sid).get("subject_kind") == "personal":
        bind_access(db, access, external=external)
    if not 1 <= limit <= 50:
        raise DPEError("search.limit: expected 1 to 50")
    term = expression(query, match)
    clauses, params = source_filters(tags, from_date, to_date, source_types)
    out = {}
    if kind in ("all", "principles"):
        filters = ""
        if exclude_inference:
            filters += " AND p.status <> 'inference'"
        if statuses:
            filters += " AND p.status IN (" + ",".join("?" for _ in statuses) + ")"
        if clauses:
            filters += f""" AND EXISTS (SELECT 1 FROM principle_evidence e JOIN sources s ON s.id=e.source_id
                           WHERE e.principle_id=p.id {clauses})"""
        rows = db.execute(f"""SELECT p.id,p.subject_id,'principle' AS kind,p.principle_key,
                          p.topic,p.status,p.review_state,p.caveat,snippet(principles_fts,1,'','','…',24) AS snippet,
                          bm25(principles_fts) AS score FROM principles_fts
                          JOIN principles p ON p.id=principles_fts.rowid
                          WHERE principles_fts MATCH ? AND p.subject_id=?
                          AND NOT EXISTS (SELECT 1 FROM principle_evidence e
                          JOIN sources s ON s.id=e.source_id LEFT JOIN segments g ON g.id=e.segment_id
                          LEFT JOIN documents d ON d.id=g.document_id LEFT JOIN speakers v ON v.id=g.speaker_id
                          WHERE e.principle_id=p.id AND NOT ({VISIBLE_PRINCIPLE_EVIDENCE}))
                          """ + filters + " ORDER BY score,p.id LIMIT ?", (term, sid, *statuses, *params, limit))
        out["principles"] = []
        for row in rows:
            item = dict(row)
            item["sources"] = [dict(r) for r in db.execute(f"""SELECT {PROVENANCE},
                               COALESCE(e.locator,g.locator,s.locator_note) AS locator,e.excerpt,e.segment_id,s.id AS source_id
                               FROM principle_evidence e JOIN sources s ON s.id=e.source_id
                               LEFT JOIN segments g ON g.id=e.segment_id
                               LEFT JOIN documents d ON d.id=g.document_id LEFT JOIN speakers v ON v.id=g.speaker_id
                               WHERE e.principle_id=? AND (e.segment_id IS NULL OR
                               (({VISIBLE_DOCUMENT}) AND ({SUBJECT_SEGMENT}))) ORDER BY s.source_key,e.id""", (row["id"],))]
            for source in item["sources"]:
                source["tags"] = get_tags(db, source.pop("source_id"))
            item["source_keys"] = list(dict.fromkeys(s["source_key"] for s in item["sources"]))
            out["principles"].append(item)
    if kind in ("all", "segments"):
        guard = "" if speaker == "any" else " AND (" + SUBJECT_SEGMENT + ")"
        rows = db.execute(f"""
            SELECT s.subject_id,s.id AS source_id,'segment' AS kind,g.id AS segment_id,{PROVENANCE},g.locator,
            v.label AS speaker_label,v.role AS speaker_role,g.attribution_confidence,
            snippet(segments_fts,0,'','','…',24) AS snippet,bm25(segments_fts) AS score
            FROM segments_fts JOIN segments g ON g.id=segments_fts.rowid {SEGMENT_FROM}
            WHERE segments_fts MATCH ? AND s.subject_id=? AND {VISIBLE_DOCUMENT}
            AND g.duplicate_of IS NULL AND {VISIBLE_SEGMENT} {guard} {clauses}
            ORDER BY score,g.id LIMIT ?""", (term,sid,*params,limit))
        out["segments"] = []
        for row in rows:
            item = dict(row)
            item["tags"] = get_tags(db,item.pop("source_id"))
            out["segments"].append(item)
    if kind in ("all","exchanges"):
        clauses, params = source_filters(tags, from_date, to_date, source_types, exchange=True)
        rows = db.execute(f"""SELECT x.id,s.id AS source_id,{PROVENANCE},pv.label,pv.role,
            snippet(exchanges_fts,0,'','','…',24) AS prompt,snippet(exchanges_fts,1,'','','…',24) AS answer,
            first_prompt.locator AS prompt_locator,first_answer.locator AS answer_locator
            FROM exchanges_fts JOIN exchanges x ON x.id=exchanges_fts.rowid {EXCHANGE_FROM}
            WHERE exchanges_fts MATCH ? AND s.subject_id=? AND {VISIBLE_EXCHANGE} {clauses}
            ORDER BY bm25(exchanges_fts),x.id LIMIT ?""", (term,sid,*params,limit))
        out["exchanges"] = [exchange_item(db,r) for r in rows]
    return out


def get_tags(db, source_id):
    return [r[0] for r in db.execute("""SELECT name FROM source_tags st JOIN tags t ON t.id=st.tag_id
                                      WHERE st.source_id=? ORDER BY name""", (source_id,))]


def source_filters(tags, start, end, types, exchange=False):
    clauses, params = [], []
    for tag in tags:
        membership = "SELECT tag_id FROM source_tags WHERE source_id=s.id"
        if exchange:
            membership += " UNION SELECT tag_id FROM exchange_tags WHERE exchange_id=x.id"
        clauses.append(f"EXISTS(SELECT 1 FROM tags WHERE name=? AND id IN ({membership}))")
        params.append(tag_slug(tag))
    if types:
        clauses.append("s.source_type IN (" + ",".join("?" for _ in types) + ")")
        params.extend(types)
    for value, operator in ((start,">="),(end,"<=")):
        if value:
            normalized_date(value)
            clauses.append(f"substr(COALESCE(s.recording_date,s.date_value),1,?) {operator} ?")
            params.extend([len(value),value])
    return "".join(" AND " + c for c in clauses), params


def exchange_item(db, row):
    item = dict(row)
    item["tags"] = get_tags(db,item.pop("source_id"))
    item["prompt"] = {"text":item["prompt"], "speaker_label":item.pop("label"),
                      "role":item.pop("role"), "locator":item.pop("prompt_locator")}
    item["answer"] = {"text":item["answer"], "locator":item.pop("answer_locator")}
    speakers = [dict(r) for r in db.execute("""SELECT DISTINCT v.label AS speaker_label,v.role
         FROM exchanges x JOIN segments first ON first.id=x.prompt_first_segment
         JOIN segments last ON last.id=x.prompt_last_segment JOIN segments g ON g.document_id=x.document_id
         JOIN speakers v ON v.id=g.speaker_id WHERE x.id=? AND g.ordinal BETWEEN first.ordinal AND last.ordinal
         ORDER BY g.ordinal""", (item["id"],))]
    if len(speakers) > 1:
        item["prompt"]["speaker_label"] = None
        item["prompt"]["role"] = None
        item["prompt"]["speakers"] = speakers
    item["evidence_side"] = "answer"
    return item


def exchange_show(db, exchange_id):
    row = db.execute(f"""SELECT x.id,s.id AS source_id,{PROVENANCE},pv.label,pv.role,
        x.prompt_text AS prompt,x.answer_text AS answer,first_prompt.locator AS prompt_locator,
        first_answer.locator AS answer_locator FROM exchanges x {EXCHANGE_FROM}
        WHERE x.id=? AND {VISIBLE_EXCHANGE}""", (exchange_id,)).fetchone()
    if not row:
        raise DPEError(f"exchange {exchange_id}: unavailable")
    return exchange_item(db,row)
