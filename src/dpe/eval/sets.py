"""Build private evaluation items without importing held-out sources."""

import csv
import io
import json
import re
from contextlib import redirect_stderr
from pathlib import Path

from dpe.errors import DPEError
from dpe.ingest import exchanges, readers
from dpe.ingest.normalize import decode, digest, normalize
from dpe.retrieval.guards import SEGMENT_FROM, SUBJECT_SEGMENT, VISIBLE_DOCUMENT
from .storage import PRIVATE, atomic_text, identifier, inside, read_records, records_hash, write_records

COLUMNS = ("item_id", "source_key", "ordinal", "answer_words", "include", "exclude_reason",
           "context_note", "question")


def contamination(db, sid, answer):
    words = re.findall(r"[^\W_]+", answer)
    last = len(words) - 12
    if last < 0:
        return None
    for offset in sorted({round(last * i / 19) for i in range(20)}):
        phrase = '"' + " ".join(words[offset:offset + 12]) + '"'
        hit = db.execute(f"""SELECT g.id FROM segments_fts JOIN segments g ON g.id=segments_fts.rowid
            {SEGMENT_FROM} WHERE segments_fts MATCH ? AND s.subject_id=? AND ({VISIBLE_DOCUMENT})
            AND ({SUBJECT_SEGMENT}) ORDER BY g.id LIMIT 1""", (phrase, sid)).fetchone()
        if hit:
            return hit[0]
    return None


def set_path(root, sid, name):
    return inside(root, identifier(sid), "sets", identifier(name) + ".jsonl")


def source_items(db, args, key, folder, hashes):
    try:
        manifest = json.loads(inside(folder, "manifest.json").read_text())
        source = manifest["source"]
        if source["source_key"] != key or manifest["subject_id"] != args.subject:
            raise DPEError(f"{key}: manifest identity mismatch")
        if source.get("speaker_basis") != "labeled":
            raise DPEError(f"{key}: holdout needs labeled speakers to build items")
        files = [f for f in manifest["files"] if f["format"] == "transcript"]
        if len(files) != 1:
            raise DPEError(f"{key}: expected one transcript")
        raw = inside(folder, identifier(files[0]["path"])).read_bytes()
        text = normalize(decode(raw, key))
        if not all(h and h.lower() in {digest(raw), digest(text)} for h in hashes):
            raise DPEError(f"{key}: transcript sha256 mismatch")
        speakers = manifest["speakers"]
        turns = []
        try:
            with redirect_stderr(io.StringIO()):
                for span in readers.transcript(text, speakers, files[0]["transcript_method"], 1200, key):
                    role = speakers[span.label]["role"]
                    turns.append(dict(text=text[span.start:span.end], role=role, is_subject=role == "subject",
                                      locator=span.locator, attribution_confidence=span.confidence))
        except (DPEError, KeyError, ValueError):
            raise DPEError(f"{key}: invalid labeled transcript") from None
    except (OSError, ValueError, KeyError, TypeError):
        raise DPEError(f"{key}: unreadable or invalid holdout source") from None
    for ordinal, prompt, answer in exchanges.exchange_runs(turns):
        question = "\n".join(r["role"] + ": " + r["text"] for r in prompt)
        reference = "\n".join(r["text"] for r in answer)
        count = len(reference.split())
        hit = contamination(db, args.subject, reference)
        reason = ("contaminated" if hit is not None else "short answer" if count < args.min_answer_words
                  else "long question" if len(question) > args.max_question_chars else
                  "source cap" if ordinal > args.max_items_per_source else "")
        yield dict(item_id=f"{args.set}:{key}:{ordinal}", ordinal=ordinal, source_key=key,
                   effective_date=source.get("recording_date") or source.get("date_value"),
                   date_basis=source.get("date_basis", "unknown"), split=args.split,
                   question=question, reference_answer=reference, answer_words=count,
                   locators={"prompt": [r["locator"] for r in prompt], "answer": [r["locator"] for r in answer]},
                   include=int(not reason), exclude_reason=reason, context_note="", contamination_segment_id=hit)


def build(db, root, args):
    path = set_path(root, args.subject, args.set)
    if args.set == "smoke":
        raise DPEError("set: smoke is reserved")
    try:
        with Path(args.register).open(encoding="utf-8-sig", newline="") as stream:
            register = {r["source_key"]: r["sha256"] for r in csv.DictReader(stream)}
    except (OSError, KeyError, ValueError):
        raise DPEError("register: unreadable or invalid CSV") from None
    base = Path(args.holdout_dir).resolve()
    keys = args.sources.split(",") if args.sources else sorted(p.name for p in base.iterdir() if p.is_dir())
    items = []
    for key in sorted(set(keys)):
        identifier(key)
        row = db.execute("SELECT sha256 FROM holdouts WHERE subject_id=? AND source_key=?",
                         (args.subject, key)).fetchone()
        if key not in register or not row:
            raise DPEError(f"{key}: missing from holdout register or database registry")
        items.extend(source_items(db, args, key, inside(base, key), (register[key], row[0])))
    write_records(path, items, split=args.split, sha256=records_hash(items))
    stream = io.StringIO(newline="")
    stream.write("# " + PRIVATE + "\n")
    writer = csv.DictWriter(stream, fieldnames=COLUMNS, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(items)
    atomic_text(path.with_suffix(".curation.csv"), stream.getvalue())
    return {"set": args.set, "count": len(items), "sha256": records_hash(items)}


def curate(root, args):
    path = set_path(root, args.subject, args.set)
    header, items = read_records(path)
    indexed = {r["item_id"]: r for r in items}
    seen = set()
    with Path(args.file).open(encoding="utf8", newline="") as stream:
        if stream.readline().strip() != "# " + PRIVATE:
            raise DPEError("curation: missing private header")
        for n, row in enumerate(csv.DictReader(stream), 2):
            key = row.get("item_id")
            if key not in indexed or key in seen or row.get("include") not in {"0", "1"}:
                raise DPEError(f"curation row {n}: invalid item id or include value")
            item = indexed[key]
            if item["contamination_segment_id"] is not None and row["include"] == "1":
                raise DPEError(f"curation row {n}: contaminated item")
            item.update(include=int(row["include"]), context_note=row["context_note"])
            seen.add(key)
    write_records(path, items, split=header["split"], sha256=records_hash(items))
    return {"set": args.set, "sha256": records_hash(items)}
