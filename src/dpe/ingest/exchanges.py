from itertools import groupby

from dpe.db.connection import insert, recording_id


def exchange_runs(rows):
    prompt = []
    ordinal = 0
    for is_subject, group in groupby(rows, key=lambda r: r["is_subject"]):
        turns = list(group)
        if not is_subject:
            prompt = turns
            continue
        if prompt and all(r["attribution_confidence"] in ("verified","high") for r in prompt + turns):
            ordinal += 1
            yield ordinal, prompt, turns
        prompt = []


def build_exchanges(db, source_id, document_id, *, recording=False):
    rows = db.execute("""SELECT g.*,v.is_subject FROM segments g JOIN speakers v ON v.id=g.speaker_id
                         WHERE document_id=? ORDER BY ordinal""", (document_id,))
    for ordinal, prompt, turns in exchange_runs(rows):
        identity = {"id": recording_id(db, "exchanges")} if recording else {}
        insert(db, "exchanges", **identity, document_id=document_id, source_id=source_id, ordinal=ordinal,
               start_ms=prompt[0]["start_ms"], end_ms=turns[-1]["end_ms"],
               prompt_first_segment=prompt[0]["id"], prompt_last_segment=prompt[-1]["id"],
               answer_first_segment=turns[0]["id"], answer_last_segment=turns[-1]["id"],
               prompt_text="\n".join(r["text"] for r in prompt),
               answer_text="\n".join(r["text"] for r in turns))
