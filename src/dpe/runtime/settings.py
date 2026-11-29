import json

from dpe.db.connection import subject
from dpe.errors import DPEError
from dpe.ingest.manifest import normalized_date
from dpe.intake_policy import transaction
from dpe.models import ResponseMode


def settings(db, sid):
    subject(db,sid)
    row = dict(db.execute("SELECT * FROM subject_settings WHERE subject_id=?", (sid,)).fetchone())
    row["banned_phrases"] = json.loads(row.pop("banned_phrases_json"))
    row["query_expansions"] = json.loads(row.pop("query_expansions_json"))
    return row


def configure(db, data):
    sid = data.get("id")
    subject(db,sid)
    if "query_expansions" in data:
        expansions = data["query_expansions"]
        if not isinstance(expansions, dict) or not all(
            key.strip() and isinstance(values, list)
            and all(isinstance(value, str) and value.strip() for value in values)
            for key, values in expansions.items()
        ):
            raise DPEError("query_expansions: expected terms mapped to lists of strings")
        db.execute("UPDATE subject_settings SET query_expansions_json=?, updated_at=CURRENT_TIMESTAMP "
                   "WHERE subject_id=?", (json.dumps({k.casefold(): v for k, v in expansions.items()}), sid))
    if "expected_classes" in data:
        classes = data["expected_classes"]
        allowed = {"identity_check", "sources_request", "exact_quote_request", "post_corpus",
                   "private_or_unknowable", "documented_view", "novel_application"}
        if not isinstance(classes, dict) or any(not isinstance(v, str) or v not in allowed
                                                for v in classes.values()):
            raise DPEError("expected_classes: expected case keys mapped to question classes")
        for key, kind in classes.items():
            db.execute("UPDATE evaluation_cases SET expected_class=? WHERE subject_id=? AND case_key=?",
                       (kind, sid, key))
    if "response_mode" in data:
        mode = data["response_mode"]
        if mode not in list(ResponseMode):
            raise DPEError("subject.response_mode: invalid mode")
        db.execute("UPDATE subject_settings SET response_mode=?,updated_at=CURRENT_TIMESTAMP WHERE subject_id=?",
                   (mode,sid))
    return settings(db,sid)


def change(db, args):
    with transaction(db):
        current = settings(db,args.subject)
        if args.corpus_end is not None:
            normalized_date(args.corpus_end)
        bans = list(dict.fromkeys([*current["banned_phrases"], *args.ban]))
        if any(not phrase.strip() for phrase in bans):
            raise DPEError("ban: phrase must contain text")
        removed = {phrase.casefold() for phrase in args.unban}
        bans = [b for b in bans if b.casefold() not in removed]
        db.execute("""UPDATE subject_settings SET response_mode=coalesce(?,response_mode),
            disclosure_text=coalesce(?,disclosure_text), advice_note=coalesce(?,advice_note),
            corpus_end_override=coalesce(?,corpus_end_override), banned_phrases_json=?,updated_at=CURRENT_TIMESTAMP
            WHERE subject_id=?""",(args.mode,args.disclosure,args.advice_note,args.corpus_end,json.dumps(bans),args.subject))
        return settings(db,args.subject)
