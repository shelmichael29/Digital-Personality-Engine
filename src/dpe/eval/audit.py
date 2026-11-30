"""Audit responses with the runtime's checks and combine reviewer flags."""

import csv
from collections import defaultdict

from dpe.retrieval.guards import SEGMENT_FROM, SUBJECT_SEGMENT, VISIBLE_DOCUMENT
from dpe.runtime.checks import normalize, quoted_spans, unsupported_patterns
from dpe.runtime.session import Session

from .storage import inside, read_records, write_records


def human_scores(run):
    directory = inside(run, "scores")
    for path in sorted(directory.glob("*.csv")):
        with inside(directory, path.name).open(encoding="utf8", newline="") as stream:
            next(stream)
            yield path.stem, list(csv.DictReader(stream))


def flag_rows(run, findings):
    return [*findings, *(
        dict(item_id=row["item_id"], system=row["system"], check=check, span=row["notes"],
             source=f"reviewer {reviewer}")
        for reviewer, rows in human_scores(run) for row in rows
        for check in ("fabrication", "contradiction") if row[check] == "y"
    )]


def merge_flags(run):
    path = inside(run, "fabrication_log.jsonl")
    auto = [row for row in read_records(path)[1] if row["source"] == "auto"]
    write_records(path, flag_rows(run, auto))


def write_audit(db, run, manifest, responses, *, access=None):
    sid = manifest["subject_id"]
    session = Session(db, sid, manifest["mode"], log=False, access=access)
    corpus = [normalize(r[0]) for r in db.execute(f"""SELECT g.text FROM segments g {SEGMENT_FROM}
        WHERE s.subject_id=? AND ({VISIBLE_DOCUMENT}) AND ({SUBJECT_SEGMENT})""", (sid,))]
    findings = []
    for row in responses:
        raw = row["raw_text"]
        checks = defaultdict(list)
        checks["quote_audit"] = [span for span in quoted_spans(raw) if not any(span in text for text in corpus)]
        if row["system"] == "dpe":
            for failure in row.get("failures", []):
                for check, spans in failure.items():
                    checks[check].extend(spans)
        else:
            checks.update(unsupported_patterns(raw, session.settings["banned_phrases"], session.name))
        findings.extend(dict(item_id=row["item_id"], system=row["system"], check=check,
                             span=span, source="auto")
                        for check, spans in checks.items() for span in dict.fromkeys(spans))
    write_records(inside(run, "fabrication_log.jsonl"), flag_rows(run, findings))
