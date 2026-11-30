"""Family vault and identity administration."""

import re
from pathlib import Path

from dpe.consent.state import METHODS, SCOPES, record
from dpe.db.connection import insert
from dpe.errors import DPEError
from dpe.intake_policy import transaction

from .access import audit, require_access
from .storage import describe
from .backup import backup
from .ledger import erase, repair

COMMANDS = {"vault", "person", "consent", "viewer", "group"}


def register_vault(top, sub, command):
    vault = sub(command(top, "vault"), "action")
    init = command(vault, "init")
    init.add_argument("--kind", required=True, choices=("family",))
    init.add_argument("--id", required=True)
    init.add_argument("--owner")
    init.add_argument("--media-dir")
    command(vault, "show")
    command(vault, "access-log").add_argument("--since")
    command(vault, "repair")
    command(vault, "backup").add_argument("--out", required=True, type=Path)
    restore = command(vault, "restore")
    restore.add_argument("path", type=Path)
    restore.add_argument("--ledger", type=Path)
    restore.add_argument("--without-current-ledger")
    person = sub(command(top, "person"), "action")
    add = command(person, "add")
    add.add_argument("--subject", required=True)
    add.add_argument("--key", required=True)
    add.add_argument("--name", required=True)
    add.add_argument("--relationship")
    add.add_argument("--is-subject", action="store_true")
    command(person, "list").add_argument("--subject", required=True)
    delete = command(person, "delete")
    delete.add_argument("key")
    delete.add_argument("--subject", required=True)
    delete.add_argument("--reason", required=True)
    consent = sub(command(top, "consent"), "action")
    for action in ("grant", "revoke", "list", "history"):
        p = command(consent, action)
        p.add_argument("--subject", required=True)
        p.add_argument("--person", required=action in {"grant", "revoke"})
        if action in {"grant", "revoke"}:
            p.add_argument("--scope", choices=SCOPES, required=True)
            p.add_argument("--method", choices=METHODS, default="in_app")
            for option in ("evidence", "jurisdiction", "note"):
                p.add_argument("--" + option)
    viewers = sub(command(top, "viewer"), "action")
    viewer = command(viewers, "add")
    viewer.add_argument("--key", required=True)
    viewer.add_argument("--name", required=True)
    viewer.add_argument("--role", choices=("owner", "executor", "family", "guest"), required=True)
    command(viewers, "list")
    groups = sub(command(top, "group"), "action")
    for action in ("add", "join", "leave", "list"):
        p = command(groups, action)
        if action != "list":
            p.add_argument("--key", required=True)
        if action in {"join", "leave"}:
            p.add_argument("--member", required=True)


def is_admin(args):
    return (args.command in {"person", "consent", "viewer", "group"} and args.action not in {"list", "history"}
            or args.command == "vault" and args.action in {"repair", "backup", "restore"})


def valid_key(key, pattern):
    if not re.fullmatch(pattern, key):
        raise DPEError("invalid key")
    return key


def execute(db, args, path, access, family):
    command, action = args.command, args.action
    name = f"{command} {action}"
    sid = getattr(args, "subject", None)
    if command == "vault" and action == "show":
        if family:
            require_access(db, access)
            audit(db, access, name)
        return describe(db, path)
    if not family:
        raise DPEError("family vault required")
    require_access(db, access, admin=is_admin(args), owner=name == "vault access-log")
    if name == "vault repair":
        return repair(db, path, access)
    if name == "vault backup":
        return backup(db, path, args.out, access)
    if name == "person delete":
        return erase(db, path, "person", sid, args.key, args.reason, access)
    if name == "consent revoke" and args.scope in {"capture", "retention"}:
        return erase(db, path, "revoke", sid, args.person, args.note or f"{args.scope} revoked", access, args.scope)
    with transaction(db):
        if name == "vault access-log":
            rows = [dict(row) for row in db.execute("SELECT * FROM access_log WHERE at>=? ORDER BY id",
                                                   (args.since or "",))]
            audit(db, access, name, refs=[row["id"] for row in rows])
            return rows
        if command == "consent" and action in {"grant", "revoke"}:
            return record(db, access, args)
        if command == "person" and action == "add":
            key = valid_key(args.key, r"[A-Z][A-Z0-9-]{1,31}")
            insert(db, "persons", subject_id=sid, person_key=key, display_name=args.name,
                   relationship=args.relationship, is_subject=int(args.is_subject))
        elif command == "viewer" and action == "add":
            require_access(db, access, owner=args.role == "owner")
            key = valid_key(args.key, r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
            insert(db, "viewers", viewer_key=key, display_name=args.name, role=args.role)
        elif command == "group" and action != "list":
            key = valid_key(args.key, r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
            if action == "add":
                insert(db, "groups", group_key=key)
            elif action == "join":
                insert(db, "group_members", group_key=key, viewer_key=args.member)
            else:
                db.execute("DELETE FROM group_members WHERE group_key=? AND viewer_key=?", (key, args.member))
            if action != "add":
                audit(db, access, name, refs=[key, args.member])
                return {"key": key}
        else:
            return listed(db, args, access, name, sid)
        audit(db, access, name, sid, [key])
        return {"key": key}


def listed(db, args, access, name, sid):
    if args.command == "person":
        sql = "SELECT person_key,display_name,relationship,is_subject FROM persons WHERE subject_id=? ORDER BY person_key"
        parameters = (sid,)
    elif args.command == "consent":
        latest = "" if args.action == "history" else """AND id IN
            (SELECT max(id) FROM consent_events WHERE subject_id=c.subject_id GROUP BY person_key,scope)"""
        sql = f"""SELECT id,person_key,scope,action,at FROM consent_events c
            WHERE subject_id=? AND (? IS NULL OR person_key=?) {latest} ORDER BY id"""
        parameters = (sid, args.person, args.person)
    elif args.command == "viewer":
        sql, parameters = "SELECT viewer_key,display_name,role FROM viewers ORDER BY viewer_key", ()
    else:
        sql, parameters = """SELECT g.group_key,m.viewer_key FROM groups g LEFT JOIN group_members m
                             USING(group_key) ORDER BY g.group_key,m.viewer_key""", ()
    rows = [dict(row) for row in db.execute(sql, parameters)]
    audit(db, access, name, sid, [next(iter(row.values())) for row in rows])
    return rows
