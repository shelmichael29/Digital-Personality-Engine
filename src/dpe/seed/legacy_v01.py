import csv
import hashlib
import io
import re

from dpe.db.connection import import_run, insert
from dpe.runtime.settings import configure
from dpe.errors import DPEError
from dpe.intake_policy import holdout_signal, url_value
from dpe.ingest.manifest import enum, json_data, normalized_date, string
from dpe.ingest.normalize import decode, digest, read_bytes
from dpe.models import Status

TYPES = {
    "Primary interview transcript": "interview_transcript",
    "Primary interview republished on subject website": "interview_transcript",
    "Publisher description": "publisher_description",
    "Publisher description of audio edition": "publisher_description",
    "Publisher announcement with author statement": "publisher_announcement",
    "Lecture video": "lecture", "Coauthored peer-reviewed study": "research_paper",
    "Official biography": "biography", "Podcast feed": "podcast_feed",
}
COVERAGE = {
    "reviewed excerpt": "reviewed_excerpt", "reviewed excerpts": "reviewed_excerpt",
    "metadata and description only": "description_only",
    "description only; not transcribed": "description_only",
    "abstract only": "abstract_only", "catalog only; not transcribed": "catalog_only",
}
RIGHTS_NOTE = ("Seed v0.1.0 holds metadata and original summaries only; no source content stored; "
               "rights not yet assessed.")
ASSETS = ("profile.json", "reasoning_framework.json", "system_prompt.md",
          "evaluation_protocol.md", "collection_plan.md")


def records(rows, filename, fields):
    output = {}
    if not isinstance(rows, list):
        raise DPEError(f"{filename}: expected record list")
    for row in rows:
        if not isinstance(row, dict):
            raise DPEError(f"{filename}: expected record object")
        key = string(row.get("id"), filename+".id")
        if key in output:
            raise DPEError(f"{filename} {key}: duplicate id")
        for field in fields.split():
            string(row.get(field), f"{filename} {key}.{field}")
        output[key] = row
    return output


def read_seed(path):
    blobs = {f: read_bytes(path/f) for f in (*ASSETS, "source_index.json",
                                              "principles.json", "evaluation_cases.csv")}
    sources = records(json_data(blobs["source_index.json"], "source_index.json"),
                      "source_index.json", "title date url type coverage locator")
    principles = records(json_data(blobs["principles.json"], "principles.json"),
                         "principles.json", "topic summary status caveat")
    cases = records(list(csv.DictReader(io.StringIO(decode(blobs["evaluation_cases.csv"],
                                                           "evaluation_cases.csv")))),
                    "evaluation_cases.csv", "question expected_behavior")
    for key, s in sources.items():
        if s["coverage"] not in COVERAGE:
            raise DPEError(f"source_index.json {key}.coverage: unsupported value")
    for key, p in principles.items():
        enum(p["status"], Status, f"principles.json {key}.status")
        links = p.get("source_ids")
        if not isinstance(links, list):
            raise DPEError(f"principles.json {key}.source_ids: expected list")
        seen = set()
        for link in links:
            if not isinstance(link, str) or link not in sources or link in seen:
                raise DPEError(f"principles.json {key}.source_ids: unknown or repeated {link}")
            seen.add(link)
    for key, case in cases.items():
        links = case.get("expected_principles")
        if not isinstance(links, str):
            raise DPEError(f"evaluation_cases.csv {key}.expected_principles: missing")
        case["links"] = [v.strip() for v in links.split(",") if v.strip()]
        for link in case["links"]:
            if link not in principles or case["links"].count(link) > 1:
                raise DPEError(f"evaluation_cases.csv {key}.expected_principles: unknown or repeated {link}")
    return blobs, sources, principles, cases


def seed_import(db, path, name=None):
    with import_run(db, "seed", path) as (_, result):
        blobs, sources, principles, cases = read_seed(path)
        profile = json_data(blobs["profile.json"], "profile.json")
        if not isinstance(profile, dict) or profile.get("version") != "0.1.0":
            raise DPEError("profile.json version: expected 0.1.0")
        sid = string(profile.get("id"), "profile.json id")
        metadata = path.parent.parent / "subject.json"
        if metadata.is_file():
            meta = json_data(read_bytes(metadata), "subject.json")
            if not isinstance(meta, dict) or meta.get("id") != sid or metadata.parent.name != sid:
                raise DPEError(f"subject.json id: expected matching directory and id {sid}")
            name = string(meta.get("display_name"), "subject.json display_name")
            slug = string(meta.get("slug"), "subject.json slug")
        elif name:
            slug = sid.lower()
        else:
            raise DPEError(f"subject.json {sid}: missing subject descriptor or --subject-name")
        hash_input = hashlib.sha256()
        for filename, blob in sorted(blobs.items()):
            hash_input.update(filename.encode()+bytes.fromhex(digest(blob)))
        fingerprint = result["input_sha256"] = hash_input.hexdigest()
        if db.execute("""SELECT 1 FROM import_runs WHERE kind='seed' AND status='success'
                      AND input_sha256=?""", (fingerprint,)).fetchone():
            result["counts"] = {"subjects": 1}
            for table in ("subject_assets", "sources", "principles", "evaluation_cases"):
                result["counts"][table] = db.execute(
                    f"SELECT count(*) FROM {table} WHERE subject_id=?", (sid,)
                ).fetchone()[0]
            for table, parent, key in (("principle_evidence", "principles", "principle_id"),
                                       ("evaluation_case_principles", "evaluation_cases", "case_id")):
                result["counts"][table] = db.execute(
                    f"SELECT count(*) FROM {table} links JOIN {parent} p ON p.id=links.{key} "
                    "WHERE p.subject_id=?", (sid,)
                ).fetchone()[0]
            if metadata.is_file():
                configure(db,meta)
            result["status"] = "unchanged"
            return result
        if db.execute("SELECT 1 FROM subject_assets WHERE subject_id=? AND version='0.1.0'",
                      (sid,)).fetchone():
            raise DPEError(f"profile.json {sid}: conflicting seed at version 0.1.0")
        new = not db.execute("SELECT 1 FROM subjects WHERE id=?", (sid,)).fetchone()
        if new:
            insert(db, "subjects", id=sid, display_name=name, slug=slug)
        for filename in ASSETS:
            insert(db, "subject_assets", subject_id=sid, kind=filename.split(".")[0],
                   version="0.1.0", filename=filename, content=decode(blobs[filename], filename),
                   sha256=digest(blobs[filename]))
        source_ids = {}
        reserved = list(db.execute("SELECT * FROM holdouts WHERE subject_id=?", (sid,)))
        for key, s in sources.items():
            canonical = url_value(s["url"])
            signal = holdout_signal(reserved, key, [canonical])
            if signal:
                raise DPEError(f"{key}: holdout refused by {signal}")
            raw = s["date"]
            notes = s["type"]
            value = raw.removesuffix(" (original)")
            precision = "ongoing" if raw == "ongoing" else "unknown"
            if re.fullmatch(r"\d{4}(?:-\d{2}){0,2}", value):
                precision = normalized_date(value)
            else:
                value = None
            if raw.endswith(" (original)"):
                notes += "; original publication year"
                if s["type"] == "Publisher description of audio edition":
                    notes += "; URL is the audio edition"
            source_ids[key] = insert(db, "sources", subject_id=sid, source_key=key, title=s["title"],
                                     source_type=TYPES.get(s["type"], "other"), url=s["url"], canonical_url=canonical, date_raw=raw,
                                     date_value=value, date_precision=precision, coverage=COVERAGE[s["coverage"]],
                                     coverage_note=s["coverage"], locator_note=s["locator"], rights_status="unknown",
                                     rights_note=RIGHTS_NOTE, acquisition_method="seed_migration", notes=notes)
            insert(db, "source_urls", subject_id=sid, source_id=source_ids[key], url=canonical, kind="canonical")
        principle_ids = {}
        for key, p in principles.items():
            pid = principle_ids[key] = insert(db, "principles", subject_id=sid, principle_key=key,
                                               **{k: p[k] for k in ("topic", "summary", "status", "caveat")})
            for sk in p["source_ids"]:
                insert(db, "principle_evidence", principle_id=pid, source_id=source_ids[sk])
        for key, case in cases.items():
            cid = insert(db, "evaluation_cases", subject_id=sid, case_key=key, question=case["question"],
                         expected_behavior=case["expected_behavior"], origin="seed v0.1.0, synthetic")
            for pk in case["links"]:
                insert(db, "evaluation_case_principles", case_id=cid, principle_id=principle_ids[pk])
        if metadata.is_file():
            configure(db,meta)
        result["counts"] = dict(subjects=int(new), subject_assets=len(ASSETS), sources=len(sources),
                                principles=len(principles), evaluation_cases=len(cases),
                                principle_evidence=sum(len(p["source_ids"]) for p in principles.values()),
                                evaluation_case_principles=sum(len(c["links"]) for c in cases.values()))
    return result
