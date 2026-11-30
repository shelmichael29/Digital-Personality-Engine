"""Append-only consent events and current scope decisions."""

import hashlib
from pathlib import Path

from dpe.db.connection import insert
from dpe.errors import DPEError
from dpe.vault.access import audit, require_access

SCOPES = ("capture", "retention", "transfer", "identification", "persona_use", "cloning", "posthumous")
METHODS = ("signed_form", "recorded_verbal", "in_app")


def current(db, sid, key, scope):
    return db.execute("""SELECT id,action FROM consent_events
        WHERE subject_id=? AND person_key=? AND scope=? ORDER BY id DESC LIMIT 1""", (sid, key, scope)).fetchone()


def active(db, sid, key, scope):
    event = current(db, sid, key, scope)
    return bool(event and event["action"] == "grant")


def subject_person(db, sid):
    row = db.execute("SELECT * FROM persons WHERE subject_id=? AND is_subject=1", (sid,)).fetchone()
    if not row:
        raise DPEError("personal subject requires exactly one subject person")
    return row


def record(db, access, args):
    require_access(db, access, admin=True)
    if args.action == "revoke" and args.scope in {"capture", "retention"}:
        raise DPEError("capture and retention revocation requires deletion ledger support")
    if not db.execute("SELECT 1 FROM persons WHERE subject_id=? AND person_key=?",
                      (args.subject, args.person)).fetchone():
        raise DPEError("person: unknown key")
    evidence = None
    if args.evidence:
        try:
            with Path(args.evidence).open("rb") as stream:
                evidence = hashlib.file_digest(stream, "sha256").hexdigest()
        except OSError:
            raise DPEError("consent evidence: unreadable file") from None
    event = insert(db, "consent_events", subject_id=args.subject, person_key=args.person,
                   scope=args.scope, action=args.action, method=args.method, evidence_sha256=evidence,
                   jurisdiction=args.jurisdiction, recorded_by=access.viewer_key, note=args.note)
    audit(db, access, "consent " + args.action, args.subject, [args.person, event])
    return dict(event=event, person=args.person, scope=args.scope, state=args.action)
