"""Fingerprint the corpus and prompt inputs without storing any text in a manifest."""

import hashlib
import subprocess
from pathlib import Path

from dpe import __version__
from dpe.db.connection import subject
from dpe.retrieval.guards import (
    EXCHANGE_FROM, SEGMENT_FROM, SUBJECT_SEGMENT, VISIBLE_DOCUMENT, VISIBLE_EXCHANGE, VISIBLE_SOURCE,
)
from dpe.runtime import instructions
from dpe.runtime.export import collect, render_text_bundle
from dpe.runtime.settings import settings

from .storage import canonical, records_hash

TEMPLATES = Path(__file__).parent / "templates/eval"
SYSTEMS = ("generic", "prompt_only", "dpe")


def sha(text):
    return hashlib.sha256(text.encode("utf8")).hexdigest()


def corpus_hash(db, sid):
    config = settings(db, sid)
    config.pop("updated_at", None)
    records = [("subject_settings", config)]
    queries = {
        "source": f"""SELECT s.source_key, s.title, s.source_type, d.sha256, s.rights_status,
            s.redistributable, coalesce(s.recording_date,s.date_value) effective_date, s.date_basis,
            s.speaker_basis, s.authored_by_subject, s.is_holdout, d.duplicate_of IS NOT NULL duplicate,
            ({VISIBLE_SOURCE}) visible FROM sources s LEFT JOIN documents d ON d.source_id=s.id
            WHERE s.subject_id=?""",
        "segment": f"""SELECT s.source_key, d.sha256, g.ordinal, g.locator, g.content_hash,
            g.attribution_confidence, v.label, g.text FROM segments g {SEGMENT_FROM}
            WHERE s.subject_id=? AND ({VISIBLE_DOCUMENT}) AND ({SUBJECT_SEGMENT})""",
        "exchange": f"""SELECT s.source_key, d.sha256, x.ordinal, x.prompt_text, x.answer_text,
            first_prompt.locator prompt_locator, first_answer.locator answer_locator
            FROM exchanges x {EXCHANGE_FROM} WHERE s.subject_id=? AND ({VISIBLE_EXCHANGE})""",
        "principle": """SELECT principle_key, topic, status, review_state, summary, caveat FROM principles
            WHERE subject_id=?""",
        "evidence": """SELECT p.principle_key, e.segment_id, e.relation, e.excerpt, e.locator,
            s.source_key FROM principle_evidence e JOIN principles p ON p.id=e.principle_id
            JOIN sources s ON s.id=e.source_id WHERE p.subject_id=?""",
    }
    for kind, sql in queries.items():
        for row in db.execute(sql, (sid,)):
            row = dict(row)
            for key in ("summary", "excerpt", "caveat", "text", "prompt_text", "answer_text"):
                if key in row and row[key] is not None:
                    row[key] = sha(row[key])
            records.append((kind, row))
    return records_hash(sorted(records, key=canonical))


def prompts(db, sid, mode, *, access=None, external=False, bundle_refs=None):
    generic = (TEMPLATES / f"generic_{mode}.txt").read_text(encoding="utf8")
    template = Path(instructions.__file__).with_name("templates") / f"{mode}.txt"
    package = collect(db, sid, mode, persist_instructions=False, access=access, external=external)
    if bundle_refs is not None:
        for table, kind in (("sources", "source"), ("segments", "segment"), ("exchanges", "exchange")):
            bundle_refs.extend({"kind": kind, "db_id": row["id"]} for row in package[table])
    texts = dict(generic=generic.format(display_name=subject(db, sid)["display_name"]),
                 prompt_only=render_text_bundle(package), dpe=package["instructions"])
    runtime_template = sha(template.read_text(encoding="utf8"))
    templates = dict(generic=sha(generic), dpe=runtime_template, prompt_only=runtime_template)
    return texts, templates


def git_state():
    def git(*args):
        return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout

    try:
        return git("rev-parse", "HEAD").strip(), bool(git("status", "--porcelain"))
    except (OSError, subprocess.CalledProcessError):
        return None, None


def fingerprints(db, sid):
    return dict(engine_version=__version__,
                schema_version=db.execute("SELECT max(version) FROM schema_migrations").fetchone()[0],
                corpus_snapshot_sha256=corpus_hash(db, sid))


def prompt_hashes(texts, templates):
    return dict(prompt_template_sha256=templates, system_prompt_sha256={key: sha(text) for key, text in texts.items()})
