import os
import argparse
import json
import sqlite3
import sys
import traceback
from contextlib import closing
from pathlib import Path

from dpe import __version__
from dpe.asr.commands import register_asr, execute as asr_command
from dpe.corpus_cli import corpus_command, register
from dpe.intake import intake
from dpe.config import db_path
from dpe.db.connection import connect, insert, subject
from dpe.db.migrate import VERSION, check, migrate, version
from dpe.eval.cli import dispatch_eval, eval_run_paths, exit_status, register_eval, run_only
from dpe.eval.storage import locked, read_json
from dpe.errors import DPEError, IntegrityFailure
from dpe.ingest.importer import local_import
from dpe.models import ResponseMode, Status
from dpe.quarantine import execute as quarantine_command
from dpe.quarantine import register as register_quarantine
from dpe.recording.clips import clip
from dpe.recording.commands import register_recording, validate_packages
from dpe.recording.importer import execute as recording_command
from dpe.runtime.export import export
from dpe.runtime.session import Session
from dpe.runtime.smoke import smoke
from dpe.intake_policy import transaction
from dpe.runtime.settings import change, configure, settings
from dpe.retrieval.search import search
from dpe.seed.legacy_v01 import seed_import

from dpe.vault.access import AccessContext, audit, bind_access, require_access
from dpe.vault.backup import restore
from dpe.vault.ledger import check_ledger, paths, read_ledger
from dpe.vault.commands import COMMANDS as VAULT_COMMANDS
from dpe.vault.commands import execute as vault_command
from dpe.vault.commands import is_admin, register_vault
from dpe.vault.storage import initialize, private_path
from dpe.vault.sessions import export_session


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise DPEError(f"{self.prog}: {message}")


def parser():
    globals_ = argparse.ArgumentParser(add_help=False, argument_default=argparse.SUPPRESS)
    globals_.add_argument("--db")
    globals_.add_argument("--viewer")
    for flag in ("--json", "--debug"):
        globals_.add_argument(flag, action="store_true")
    globals_.add_argument("-q", "--quiet", action="store_true")
    root = Parser(prog="dpe", parents=[globals_])
    root.add_argument("--version", action="version", version=__version__)

    def sub(parent, dest):
        return parent.add_subparsers(dest=dest, required=True)

    def command(subs, key):
        return subs.add_parser(key, parents=[globals_])

    top = sub(root, "command")
    register_asr(top, sub, command)
    db = sub(command(top, "db"), "action")
    command(db, "migrate")
    command(db, "check")
    subjects = sub(command(top, "subject"), "action")
    add = command(subjects, "add")
    add.add_argument("--id", required=True)
    add.add_argument("--name", required=True)
    add.add_argument("--description")
    add.add_argument("--kind", choices=("public_figure", "personal"), default="public_figure")
    command(subjects,"configure").add_argument("path",type=Path)
    command(subjects,"settings").add_argument("--subject",required=True)
    setter = command(subjects,"set")
    setter.add_argument("--subject",required=True)
    setter.add_argument("--mode",choices=list(ResponseMode))
    for flag in ("--disclosure","--advice-note","--corpus-end"):
        setter.add_argument(flag)
    for flag in ("--ban","--unban"):
        setter.add_argument(flag,action="append",default=[])
    command(subjects, "list")
    command(subjects, "show").add_argument("id")
    seed = command(sub(command(top, "seed"), "action"), "import")
    seed.add_argument("path", type=Path)
    seed.add_argument("--subject-name")
    local = command(top, "import")
    local.add_argument("path", type=Path)
    local.add_argument("--dry-run", action="store_true")
    local.add_argument("--update-source", action="store_true")
    local.add_argument("--max-chars", type=int, default=1200)
    sources = sub(command(top, "source"), "action")
    for action in ("list", "show"):
        p = command(sources, action)
        p.add_argument("--subject", required=True)
        if action == "show":
            p.add_argument("key")
    clip_parser = command(sources, "clip")
    clip_parser.add_argument("ref", type=int)
    clip_parser.add_argument("--out", type=Path, required=True)
    clip_parser.add_argument("--pad-ms", type=int, default=500)
    command(top, "stats").add_argument("--subject", required=True)
    p = command(top, "search")
    p.add_argument("query")
    p.add_argument("--subject", required=True)
    p.add_argument("--kind", choices=["principles","segments","exchanges","all"], default="all")
    p.add_argument("--match", choices=["any","all"], default="any")
    p.add_argument("--speaker", choices=["subject","any"], default="subject")
    p.add_argument("--limit", type=int, default=8)
    p.add_argument("--exclude-inference", action="store_true")
    p.add_argument("--status", choices=list(Status), action="append", default=[])
    p.add_argument("--tag",action="append",default=[])
    p.add_argument("--from",dest="from_date")
    p.add_argument("--to",dest="to_date")
    p.add_argument("--source-type",action="append",default=[])
    for action in ("ask", "chat", "smoke"):
        runtime = command(top, action)
        runtime.add_argument("--subject", required=True)
        runtime.add_argument("--mode", choices=list(ResponseMode))
        runtime.add_argument("--provider", choices=["mock", "anthropic", "openai_compatible"])
        runtime.add_argument("--no-log", action="store_true")
        if action == "ask":
            runtime.add_argument("question")
            runtime.add_argument("--session", type=Path)
    bundle = command(top, "export")
    bundle.add_argument("--subject", required=True)
    bundle.add_argument("--out", required=True, type=Path)
    bundle.add_argument("--formats", default="json,text,sqlite")
    bundle.add_argument("--mode", choices=list(ResponseMode))
    bundle.add_argument("--timestamp")
    bundle.add_argument("--include-media", action="store_true")
    register_eval(top, sub, command)
    register_vault(top, sub, command)
    register_recording(top, sub, command)
    register_quarantine(top, sub, command)
    session_export = command(sub(command(top, "session"), "action"), "export")
    session_export.add_argument("file", type=Path)
    session_export.add_argument("--subject", required=True)
    register(top,sub,command)
    return root


def stats(db, sid):
    counts = {}
    for table in ("subjects", "sources", "principles", "subject_assets", "evaluation_cases",
                  "documents", "segments", "speakers", "principle_evidence", "evaluation_case_principles"):
        if table == "subjects":
            sql = "subjects WHERE id=?"
        elif table in ("documents","segments","speakers","principle_evidence"):
            sql = table+" t JOIN sources s ON s.id=t.source_id WHERE s.subject_id=?"
        elif table == "evaluation_case_principles":
            sql = table+" t JOIN evaluation_cases c ON c.id=t.case_id WHERE c.subject_id=?"
        else:
            sql = table+" WHERE subject_id=?"
        counts[table] = db.execute("SELECT count(*) FROM "+sql, (sid,)).fetchone()[0]
    result = {"subject_id": sid, "counts": counts}
    for key in ("coverage","rights_status"):
        result[key] = dict(db.execute(f"SELECT {key},count(*) FROM sources WHERE subject_id=? GROUP BY {key}", (sid,)))
    result["holdouts"] = db.execute("SELECT count(*) FROM sources WHERE subject_id=? AND is_holdout=1",
                                    (sid,)).fetchone()[0]
    return result


def cli_access(db, args, *, bootstrap=False, admin=False):
    if bootstrap:
        return AccessContext("OWNER", "owner", "local_trusted")
    key = getattr(args, "viewer", None)
    if not key and not admin:
        key = os.environ.get("DPE_VIEWER")
    row = db.execute("SELECT role FROM viewers WHERE viewer_key=?", (key,)).fetchone()
    return AccessContext(key, row["role"], "local_trusted") if row else None


def dispatch(db, a, path=None):

    cmd = a.command
    if cmd == "db":
        if version(db) > VERSION:
            raise DPEError("database user_version: newer than supported")
        if a.action == "migrate":
            return migrate(db)
        result = check(db)
        if db.execute("SELECT vault_kind FROM vault").fetchone()[0] == "family":
            check_ledger(db, path)
            missing = db.execute("""SELECT id FROM subjects WHERE subject_kind='personal' AND
                NOT EXISTS (SELECT 1 FROM persons WHERE subject_id=subjects.id AND is_subject=1)""").fetchone()
            if missing:
                raise IntegrityFailure("personal subject requires exactly one subject person")
        return result
    if version(db) != VERSION:
        raise DPEError(f"database user_version {version(db)}: expected {VERSION}; run dpe db migrate")
    vault = db.execute("SELECT * FROM vault").fetchone()
    family = vault["vault_kind"] == "family"
    if family:
        _, ledger = paths(db, path)
        records, complete = read_ledger(ledger)
        if len(records) != len(complete):
            print("warning: pending deletion; run dpe vault repair", file=sys.stderr)
            if cmd != "vault" or a.action not in {"show", "repair"}:
                raise DPEError("pending deletion; run dpe vault repair")
    if cmd == "session":
        if not family:
            raise DPEError("family vault required")
        return export_session(db, a.subject, a.file, cli_access(db, a))
    if cmd == "quarantine" or cmd == "source" and a.action == "clip":
        if not family:
            raise DPEError("family vault required")
        access = cli_access(db, a, admin=cmd == "quarantine" and a.action == "resolve")
        return quarantine_command(db, a, access) if cmd == "quarantine" else clip(db, a, path, vault, access)
    if cmd == "recording":
        if not family:
            raise DPEError("family vault required")
        return recording_command(db, a, path, cli_access(db, a, admin=a.action != "staging" or a.operation == "discard"), vault)
    if cmd in VAULT_COMMANDS:
        access = cli_access(db, a, admin=is_admin(a)) if family else None
        return vault_command(db, a, path, access, family)
    access = None
    if family:
        access = cli_access(db, a, admin=cmd == "subject" and a.action == "add")
        require_access(db, access, admin=cmd == "subject" and a.action == "add")
        bind_access(db, access)
        allowed = (cmd in {"search", "ask", "chat", "smoke", "export", "eval", "asr"}
                   or cmd == "subject" and a.action in {"add", "show", "list"}
                   or cmd in {"evidence", "exchange"} and a.action in {"show", "list"})
        if not allowed:
            raise DPEError("command is not enabled for family vaults")
        if cmd == "subject":
            audit(db, access, "subject " + a.action, getattr(a, "id", None))
    if cmd == "asr":
        return asr_command(a, db=db, db_path=path, access=access)
    if cmd == "eval":
        return dispatch_eval(db, a, access=access)
    if cmd == "export":
        return export(db, a.subject, a.out, a.formats.split(","), a.mode, a.timestamp, access=access, include_media=a.include_media)
    if cmd == "smoke":
        return smoke(db, a.subject, a.mode, a.provider, access=access)
    if cmd in ("ask", "chat"):
        session = Session(db, a.subject, a.mode, a.provider, getattr(a, "session", None),
                          log=not a.no_log, access=access)
        if cmd == "ask":
            return session.turn(a.question, disclose=True)
        print(session.disclosure, flush=True)
        for line in sys.stdin:
            question = line.strip()
            if question == "/quit":
                break
            if question == "/mode" or question.startswith("/mode "):
                mode = question.partition(" ")[2] or (
                    "third_person" if session.mode == "first_person" else "first_person")
                if mode not in list(ResponseMode):
                    raise DPEError("mode: invalid response mode")
                session.mode = mode
                print(session.disclosure, flush=True)
            elif question:
                print(session.turn("show sources" if question == "/sources" else question)["answer"],
                      flush=True)
        return {}
    if cmd == "subject":
        if a.action == "settings":
            return settings(db,a.subject)
        if a.action == "set":
            return change(db,a)
        if a.action == "configure":
            with transaction(db):
                return configure(db,json.loads(a.path.read_text(encoding="utf8")))
        if a.action == "list":
            return [subject(db, row[0]) for row in db.execute("SELECT id FROM subjects ORDER BY id")]
        if a.action == "add":
            if not a.id.strip() or not a.name.strip():
                raise DPEError("subject id/name: empty value")
            insert(db, "subjects", id=a.id, slug=a.id.lower(), display_name=a.name, description=a.description, subject_kind=a.kind)
        return subject(db, a.id)
    if cmd == "seed":
        return seed_import(db, a.path, a.subject_name)
    if cmd == "import":
        return local_import(db, a.path, a.dry_run, a.update_source, a.max_chars)
    if cmd in ("duplicates","intake","holdout","rights","tag","exchange","principle","evidence"):
        value = corpus_command(db,a)
        if family:
            returned = value if isinstance(value, list) else [value]
            audit(db, access, cmd + " " + a.action, getattr(a, "subject", None),
                  [r.get("segment_id", r.get("id")) for r in returned if isinstance(r, dict)])
        return value
    subject(db, a.subject)
    if cmd == "stats":
        return stats(db, a.subject)
    if cmd == "search":
        found = search(db, a.query, a.subject, a.kind, a.limit, a.match, a.speaker, a.status, a.exclude_inference,
                      a.tag,a.from_date,a.to_date,a.source_type, access=access)
        if family:
            refs = [item.get("segment_id", item.get("id")) for rows in found.values() for item in rows]
            audit(db, access, "search", a.subject, refs)
        return found
    if a.action == "list":
        return [public_source(r) for r in db.execute("SELECT * FROM sources WHERE subject_id=? ORDER BY source_key",
                                                     (a.subject,))]
    row = db.execute("SELECT * FROM sources WHERE subject_id=? AND source_key=?", (a.subject, a.key)).fetchone()
    if not row:
        raise DPEError(f"source_key {a.key}: source not found")
    return public_source(row)


def public_source(row):
    fields = {"capture_start_utc", "captured_by", "recording_device_json", "utc_uncertainty_ms",
              "clock_source", "device_boot_id", "recording_sha256"}
    return {key: row[key] for key in row.keys() if key not in fields}


def render(value, indent=""):
    if isinstance(value, dict):
        for key, child in value.items():
            if isinstance(child, (list, dict)) and child:
                print(f"{indent}{key}")
                render(child, indent+"  ")
            else:
                print(f"{indent}{key}  {child if child is not None else '—'}")
    else:
        for child in value:
            if isinstance(child, dict):
                render(child, indent)
            else:
                print(f"{indent}{child}")


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    try:
        a = parser().parse_args(args)
        if a.command == "asr" and a.action in {"check", "transcribe-file"}:
            result = asr_command(a)
            if getattr(a, "json", False):
                print(json.dumps(result, ensure_ascii=False))
            else:
                render(result)
            return 0
        if a.command == "recording" and a.action == "validate":
            result = validate_packages(a.path)
            if getattr(a, "json", False):
                print(json.dumps(result, ensure_ascii=False))
            else:
                render(result)
            return 2 if result["errors"] else 0
        personal_run = (a.command == "eval" and any(
            read_json(Path(folder) / "manifest.json").get("viewer_key") for folder in eval_run_paths(a)))
        if a.command == "eval" and run_only(a) and not personal_run:
            value = dispatch_eval(None, a)
            if not getattr(a, "quiet", False):
                if getattr(a, "json", False):
                    print(json.dumps(value, ensure_ascii=False))
                else:
                    render(value)
            return exit_status(a, value)
        path = db_path(getattr(a, "db", None))
        if a.command == "intake" and a.action == "validate":
            if path.exists():
                with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro",uri=True)) as db:
                    value = intake(db,a)
            else:
                value = intake(None,a)
            if getattr(a,"json",False):
                print(json.dumps(value))
            else:
                for issue in value["problems"]:
                    if issue["severity"] == "warning":
                        continue
                    print(" | ".join(str(issue[k]) for k in ("file","source_key","field","reason")))
            return 0 if value["valid"] else 2
        if a.command == "vault" and a.action == "restore":
            value = restore(a.path, path, a.ledger, a.without_current_ledger,
                            lambda db: cli_access(db, a, admin=True))
            if getattr(a, "json", False):
                print(json.dumps(value, ensure_ascii=False))
            else:
                render(value)
            return 0
        init_vault = a.command == "vault" and a.action == "init"
        if init_vault:
            if not a.owner or not a.owner.strip():
                raise DPEError("family init requires --owner")
            private_path(path)
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            private_path(path, create=True)
        if not path.exists() and not init_vault and (a.command != "db" or a.action != "migrate"):
            if a.command == "db" and a.action == "check":
                raise IntegrityFailure(f"{path.name}: missing database")
            raise DPEError(f"{path.name}: missing database; run dpe db migrate")
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(connect(path, _cli=True)) as db:
            if init_vault:
                migrate(db)
                initialize(db, path, a.id, a.owner, cli_access(db, a, bootstrap=True), a.media_dir)
                a.action = "show"
                a.viewer = "OWNER"
            if a.command == "eval" and not db.execute(
                    "SELECT 1 FROM vault WHERE vault_kind='family'").fetchone():
                db.execute("PRAGMA query_only=ON")
                db.execute("BEGIN")
            if a.command != "chat" and version(db) == VERSION and db.execute(
                    "SELECT 1 FROM vault WHERE vault_kind='family'").fetchone():
                with locked(path.resolve().parent):
                    value = dispatch(db, a, path.resolve())
            else:
                value = dispatch(db, a, path)
        if not getattr(a, "quiet", False):
            if getattr(a, "json", False):
                print(json.dumps(value, ensure_ascii=False))
            elif a.command == "ask":
                if not value["answer"].endswith(value["disclosure"]):
                    print(value["disclosure"])
                print(value["answer"])
            else:
                render(value)
        if a.command == "recording" and value.get("errors"):
            return 2
        if a.command == "eval":
            return exit_status(a, value)
        if a.command == "smoke" and value["passed"] != value["total"]:
            return 2
        return 2 if a.command == 'intake' and value['skipped'] else 0
    except Exception as exc:
        if "--debug" in args:
            traceback.print_exc()
        else:
            print(" ".join(str(exc).splitlines()), file=sys.stderr)
        if isinstance(exc, DPEError):
            return exc.code
        if isinstance(exc, sqlite3.IntegrityError):
            return 2
        if isinstance(exc, sqlite3.DatabaseError) and "check" in args:
            return 3
        return 1


if __name__ == "__main__":
    sys.exit(main())
