"""Build bounded evidence packs from the existing guarded searches."""

import json
import os
import re
from collections import Counter

from dpe.db.connection import subject
from dpe.models import AUTHORIZED_RIGHTS
from dpe.recording.clips import media_info
from dpe.vault.access import bind_access
from dpe.retrieval.guards import SEGMENT_FROM, SUBJECT_SEGMENT, VISIBLE_DOCUMENT, VISIBLE_SOURCE
from dpe.retrieval.search import search

STOP = set("a an the this that you your what where when how why do did would should "
           "have has about think are is to my me in of and say said quote exact words "
           "verbatim question i make as on".split())


def corpus_end(db, sid, *, access=None, external=False):
    if subject(db, sid).get("subject_kind") == "personal":
        bind_access(db, access, external=external)
    segment_date = db.execute(f"""SELECT max(coalesce(s.recording_date,s.date_value))
        FROM segments g {SEGMENT_FROM} WHERE s.subject_id=? AND ({VISIBLE_DOCUMENT})
        AND ({SUBJECT_SEGMENT})""", (sid,)).fetchone()[0]

    principle_date = db.execute(f"""SELECT max(coalesce(s.recording_date,s.date_value))
        FROM sources s JOIN principle_evidence e ON e.source_id=s.id
        JOIN principles p ON p.id=e.principle_id WHERE p.subject_id=? AND e.segment_id IS NULL
        AND p.status='documented' AND ({VISIBLE_SOURCE})""", (sid,)).fetchone()[0]
    return max(filter(None, (segment_date, principle_date)), default=None)


def build_pack(db, sid, question, segments_only=False, *, access=None, external=False):
    personal = subject(db, sid).get("subject_kind") == "personal"
    if personal:
        bind_access(db, access, external=external)
    terms = [t for t in re.findall(r"\w+", question.casefold()) if t not in STOP]
    row = db.execute("SELECT query_expansions_json FROM subject_settings WHERE subject_id=?", (sid,)).fetchone()
    expansions = json.loads(row[0]) if row else {}
    terms += [extra for term in terms for extra in expansions.get(term, [])]
    if not terms:
        return []
    result = search(db, " ".join(terms), sid, kind="segments" if segments_only else "all", limit=50, access=access, external=external)
    candidates = []
    for row in result.get("principles", []):
        summary = db.execute("SELECT summary FROM principles WHERE id=?", (row["id"],)).fetchone()[0]
        for source in row["sources"]:
            item = {**source, "kind": "principle", "db_id": row["id"], "text": summary,
                    "principle_key": row["principle_key"], "status": row["status"],
                    "review_state": row["review_state"], "caveat": row["caveat"]}
            candidates.append((0 if row["review_state"] == "reviewed" else 3, row["score"], item))
            if source["segment_id"] and source["excerpt"]:
                candidates.append((1, row["score"], {**item, "kind": "segment",
                                    "db_id": source["segment_id"], "text": source["excerpt"]}))
    for rank, row in enumerate(result.get("exchanges", [])):
        answer = db.execute("SELECT answer_text FROM exchanges WHERE id=?", (row["id"],)).fetchone()[0]
        candidates.append((2, rank, {**row, "kind": "exchange", "db_id": row["id"],
                            "text": answer, "locator": row["answer"]["locator"]}))
    for row in result["segments"]:
        text = db.execute("SELECT text FROM segments WHERE id=?", (row["segment_id"],)).fetchone()[0]
        candidates.append((4, row["score"], {**row, "db_id": row["segment_id"], "text": text}))
    pack, seen, counts, remaining = [], set(), Counter(), 9000
    for _, _, row in sorted(candidates, key=lambda entry: (*entry[:2], entry[2]["db_id"])):
        source, unit = row["source_key"], (row["kind"], row["db_id"])
        if counts[source] >= 3 or unit in seen:
            continue
        item = {key: row.get(key) for key in ("kind", "db_id", "source_key", "effective_date",
                "date_basis", "rights_status", "source_type", "locator", "principle_key",
                "status", "caveat", "review_state")}
        size = min(301, remaining) if segments_only else remaining
        item.update(id=f"E{len(pack) + 1}", source_title=row["title"], text=row["text"][:size])
        remaining -= len(item["text"])
        seen.add(unit)
        counts[source] += 1
        if personal:
            ref = row["db_id"]
            if row["kind"] == "exchange":
                ref = db.execute("SELECT answer_first_segment FROM exchanges WHERE id=?", (ref,)).fetchone()[0]
            if row["kind"] in {"segment", "exchange"}:
                provenance = media_info(db, ref)
                identity = db.execute("SELECT source_id,content_hash FROM segments WHERE id=?", (ref,)).fetchone()
                item.update(ref=ref, source_id=identity["source_id"], content_sha256=identity["content_hash"])
                if provenance:
                    item["media"] = provenance[1]
        pack.append(item)
        if not remaining or len(pack) == 12:
            break
    return pack


def external_pack(pack):
    policy = os.getenv("DPE_PROVIDER_RIGHTS")
    allowed = ({s.strip() for s in policy.split(",")} if policy is not None else
               AUTHORIZED_RIGHTS)
    return [item if item["rights_status"] in allowed or item["kind"] == "principle"
            else {**item, "text": ""} for item in pack]
