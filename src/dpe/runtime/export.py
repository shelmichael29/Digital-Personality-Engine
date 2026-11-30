import hashlib
import json
import sqlite3
import tempfile
from pathlib import Path

from dpe import __version__
from dpe.db.connection import now, subject
from dpe.errors import DPEError
from dpe.retrieval.guards import EXCHANGE_FROM, SEGMENT_FROM, VISIBLE_DOCUMENT, VISIBLE_EXCHANGE, VISIBLE_SOURCE
from .instructions import assemble
from .session import Session
from .settings import settings

LABEL = "Unofficial AI simulation package; not the person; not affiliated or endorsed"


def rows(db, sql, *args):
    return [dict(r) for r in db.execute(sql, args)]


def collect(db, sid, mode, *, persist_instructions=True):
    name = subject(db, sid)["display_name"]
    config = settings(db, sid)
    instructions, digest = assemble(db, sid, name, mode, config["banned_phrases"],
                                    persist=persist_instructions)
    sources = rows(db, f"""SELECT s.id,s.source_key,s.title,s.source_type,s.rights_status,s.redistributable,
        coalesce(s.recording_date,s.date_value) effective_date,s.date_basis FROM sources s
        WHERE s.subject_id=? AND ({VISIBLE_SOURCE}) ORDER BY s.source_key""", sid)
    for source in sources:
        source["tags"] = [r[0] for r in db.execute("""SELECT t.name FROM tags t JOIN source_tags st
            ON st.tag_id=t.id WHERE st.source_id=? ORDER BY t.name""", (source["id"],))]
    segments = rows(db, f"""SELECT g.id,g.source_id,g.locator,g.text,v.label speaker_label,
        v.is_subject,g.attribution_confidence FROM segments g {SEGMENT_FROM}
        WHERE s.subject_id=? AND s.redistributable=1 AND g.duplicate_of IS NULL
        AND ({VISIBLE_DOCUMENT}) ORDER BY g.id""", sid)
    exchanges = rows(db, f"""SELECT x.id,x.source_id,x.prompt_text,x.answer_text,pv.label prompt_speaker_label,av.label answer_speaker_label FROM exchanges x
        {EXCHANGE_FROM} JOIN speakers av ON av.id=first_answer.speaker_id WHERE s.subject_id=? AND s.redistributable=1 AND ({VISIBLE_EXCHANGE})
        ORDER BY x.id""", sid)
    for exchange in exchanges:
        exchange["sides"] = [
            {"evidence_side": "prompt", "speaker_label": exchange["prompt_speaker_label"],
             "text": exchange["prompt_text"]},
            {"evidence_side": "answer", "speaker_label": exchange["answer_speaker_label"],
             "text": exchange["answer_text"]},
        ]
    principles = rows(db, f"""SELECT p.id,p.principle_key,p.summary,p.status,p.caveat,p.review_state
        FROM principles p WHERE p.subject_id=? AND NOT EXISTS (SELECT 1 FROM principle_evidence e
        JOIN sources s ON s.id=e.source_id WHERE e.principle_id=p.id AND NOT ({VISIBLE_SOURCE}))
        ORDER BY p.principle_key""", sid)
    allowed = {s["id"] for s in segments}
    for principle in principles:
        links = rows(db, """SELECT source_id,segment_id,locator,excerpt,relation FROM principle_evidence
            WHERE principle_id=? ORDER BY id""", principle["id"])
        for link in links:
            if link["segment_id"] not in allowed:
                link["excerpt"] = None
        principle["evidence"] = links
    return dict(label=LABEL, subject_id=sid, display_name=name, response_mode=mode, settings=config,
                instructions=instructions, instructions_sha256=digest,
                disclosure=Session(db, sid, mode, log=False).disclosure,
                principles=principles, sources=sources, segments=segments, exchanges=exchanges)


def sqlite_bundle(path, package):
    connection = sqlite3.connect(path)
    try:
        connection.execute("PRAGMA user_version=5")
        columns = {
            "sources": "id INTEGER PRIMARY KEY,source_key TEXT,title TEXT,source_type TEXT,"
                       "rights_status TEXT,redistributable INTEGER,effective_date TEXT,date_basis TEXT,tags TEXT",
            "segments": "id INTEGER PRIMARY KEY,source_id INTEGER REFERENCES sources,locator TEXT,text TEXT,"
                        "speaker_label TEXT,is_subject INTEGER,attribution_confidence TEXT",
            "exchanges": "id INTEGER PRIMARY KEY,source_id INTEGER REFERENCES sources,prompt_text TEXT,answer_text TEXT,"
                         "prompt_speaker_label TEXT,answer_speaker_label TEXT",
            "principles": "id INTEGER PRIMARY KEY,principle_key TEXT,summary TEXT,status TEXT,caveat TEXT,review_state TEXT",
        }
        connection.execute("PRAGMA foreign_keys=ON")
        for table, schema in columns.items():
            connection.execute(f"CREATE TABLE {table}({schema})")
            names = [r[1] for r in connection.execute(f"PRAGMA table_info({table})")]
            marks = ",".join("?" for _ in names)
            connection.executemany(f"INSERT INTO {table} VALUES ({marks})",
                [[json.dumps(r[k]) if isinstance(r[k], list) else r[k] for k in names]
                 for r in package[table]])
        connection.execute("""CREATE TABLE exchange_sides(exchange_id INTEGER REFERENCES exchanges,
            evidence_side TEXT CHECK(evidence_side IN ('prompt','answer')),speaker_label TEXT,text TEXT,
            PRIMARY KEY(exchange_id,evidence_side))""")
        connection.executemany("INSERT INTO exchange_sides VALUES (?,?,?,?)",
            [(x["id"], side["evidence_side"], side.get("speaker_label"), side["text"])
             for x in package["exchanges"] for side in x["sides"]])
        connection.execute("""CREATE TABLE principle_evidence(principle_id INTEGER REFERENCES principles,
            source_id INTEGER REFERENCES sources,segment_id INTEGER REFERENCES segments,locator TEXT,
            excerpt TEXT,relation TEXT)""")
        for principle in package["principles"]:
            for link in principle["evidence"]:
                connection.execute("INSERT INTO principle_evidence VALUES (?,?,?,?,?,?)",
                    (principle["id"], link["source_id"], link["segment_id"] if link["segment_id"] in
                     {s["id"] for s in package["segments"]} else None, link["locator"], link["excerpt"],
                     link["relation"]))
        connection.execute("CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
        connection.executemany("INSERT INTO metadata VALUES (?,?)",
            [(k, json.dumps(v, sort_keys=True)) for k, v in sorted(package.items())
             if k not in ("principles", "sources", "segments", "exchanges")])
        connection.commit()
    finally:
        connection.close()


def render_text_bundle(package):
    sections = ["# " + LABEL, package["disclosure"], package["instructions"], "## Principles"]
    for p in package["principles"]:
        sections.extend([p["summary"], json.dumps(p["evidence"], ensure_ascii=False)])
    sections.append("## Source index")
    sections.extend(f'{s["source_key"]} — {s["title"]}' for s in package["sources"])
    sections.append("## Segments")
    for seg in package["segments"]:
        sections.append(f'{seg["locator"]} | speaker_label={seg["speaker_label"]} | '
                        f'is_subject={seg["is_subject"]} | attribution_confidence='
                        f'{seg["attribution_confidence"]}\n{seg["text"]}')
    sections.append("## Exchanges")
    for exchange in package["exchanges"]:
        for side in exchange["sides"]:
            sections.append(f'Exchange {exchange["id"]} | evidence_side={side["evidence_side"]} | '
                            f'speaker_label={side["speaker_label"]}\n{side["text"]}')
    return "\n\n".join(sections) + "\n"


def export(db, sid, out, formats, mode, timestamp):
    out = Path(out)
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise DPEError("export: output directory must be empty")
    if not formats or set(formats) - {"text", "json", "sqlite"}:
        raise DPEError("formats: expected json,text,sqlite")
    mode = mode or settings(db, sid)["response_mode"]
    package = collect(db, sid, mode)
    counts = {key: len(package[key]) for key in ("sources", "principles", "segments", "exchanges")}
    manifest = dict(engine_version=__version__, schema_version=5, subject_id=sid, label=LABEL,
                    display_name=package["display_name"], response_mode=mode,
                    exported_at=timestamp or now(), counts=counts, files={})
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as temp:
        stage = Path(temp) / "package"
        stage.mkdir()
        if "json" in formats:
            (stage / "package.json").write_text(json.dumps(package, sort_keys=True, indent=2))
        if "sqlite" in formats:
            sqlite_bundle(stage / "package.sqlite", package)
        if "text" in formats:
            (stage / "profile.md").write_text(render_text_bundle(package))
        for file in sorted(stage.iterdir()):
            manifest["files"][file.name] = hashlib.sha256(file.read_bytes()).hexdigest()
        (stage / "manifest.json").write_text(json.dumps(manifest, sort_keys=True, indent=2))
        stage.replace(out)
    return manifest
