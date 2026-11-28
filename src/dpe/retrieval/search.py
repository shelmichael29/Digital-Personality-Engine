from dpe.db.connection import subject
from dpe.errors import DPEError
from .query import expression

PROVENANCE = "s.source_key,s.title,s.source_type,s.date_value,s.date_raw,s.coverage,s.rights_status"


def search(db, query, sid, kind="all", limit=8, match="any", speaker="subject", statuses=(),
           exclude_inference=False):
    subject(db, sid)
    if not 1 <= limit <= 50:
        raise DPEError("search.limit: expected 1 to 50")
    term = expression(query, match)
    out = {}
    if kind in ("all", "principles"):
        filters = ""
        if exclude_inference:
            filters += " AND p.status <> 'inference'"
        if statuses:
            filters += " AND p.status IN (" + ",".join("?" for _ in statuses) + ")"
        rows = db.execute("""SELECT p.id,p.subject_id,'principle' AS kind,p.principle_key,
                          p.topic,p.status,p.caveat,snippet(principles_fts,1,'','','…',24) AS snippet,
                          bm25(principles_fts) AS score FROM principles_fts
                          JOIN principles p ON p.id=principles_fts.rowid
                          WHERE principles_fts MATCH ? AND p.subject_id=?
                          AND NOT EXISTS (SELECT 1 FROM principle_evidence e
                          JOIN sources s ON s.id=e.source_id WHERE e.principle_id=p.id AND s.is_holdout)
                          """ + filters + " ORDER BY score,p.id LIMIT ?", (term, sid, *statuses, limit))
        out["principles"] = []
        for row in rows:
            item = dict(row)
            item["sources"] = [dict(r) for r in db.execute(f"""SELECT {PROVENANCE},
                               COALESCE(e.locator,g.locator,s.locator_note) AS locator
                               FROM principle_evidence e JOIN sources s ON s.id=e.source_id
                               LEFT JOIN segments g ON g.id=e.segment_id
                               WHERE e.principle_id=? ORDER BY s.source_key,e.id""", (row["id"],))]
            item["source_keys"] = list(dict.fromkeys(s["source_key"] for s in item["sources"]))
            out["principles"].append(item)
    if kind in ("all", "segments"):
        guard = "" if speaker == "any" else """AND ((d.media_format <> 'transcript' AND s.source_type IN
                   ('book','book_excerpt','article','biography','research_paper','other')) OR
                   (d.media_format='transcript' AND v.is_subject=1 AND g.attribution_confidence IN ('verified','high')))"""
        out["segments"] = [dict(r) for r in db.execute(f"""
            SELECT s.subject_id,'segment' AS kind,g.id AS segment_id,{PROVENANCE},g.locator,
            v.label AS speaker_label,v.role AS speaker_role,g.attribution_confidence,
            snippet(segments_fts,0,'','','…',24) AS snippet,bm25(segments_fts) AS score
            FROM segments_fts JOIN segments g ON g.id=segments_fts.rowid
            JOIN documents d ON d.id=g.document_id JOIN sources s ON s.id=g.source_id
            LEFT JOIN speakers v ON v.id=g.speaker_id WHERE segments_fts MATCH ? AND s.subject_id=?
            AND s.is_holdout=0 AND g.duplicate_of IS NULL {guard}
            ORDER BY score,g.id LIMIT ?""", (term,sid,limit))]
    return out
