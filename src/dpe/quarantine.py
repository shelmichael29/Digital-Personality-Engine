"""Resolve uncertain speaker attribution with a recorded local decision."""

import json

from dpe.db.connection import now
from dpe.errors import DPEError
from dpe.ingest.exchanges import build_exchanges
from dpe.intake_policy import transaction
from dpe.retrieval.guards import SEGMENT_FROM, VISIBLE_DOCUMENT
from dpe.vault.access import audit, bind_access, require_access


def register(top, sub, command):
    quarantine = sub(command(top, "quarantine"), "action")
    listing = command(quarantine, "list")
    listing.add_argument("--subject", required=True)
    listing.add_argument("--state", choices=("open", "confirmed", "reassigned", "discarded"), default="open")
    listing.add_argument("--show-text", action="store_true")
    resolve = command(quarantine, "resolve")
    resolve.add_argument("ref", type=int)
    resolve.add_argument("--by", required=True)
    resolve.add_argument("--note")
    choice = resolve.add_mutually_exclusive_group(required=True)
    choice.add_argument("--confirm", action="store_true")
    choice.add_argument("--speaker")
    choice.add_argument("--discard", action="store_true")


def discard_exchanges(db, document):
    db.execute("DELETE FROM exchange_tags WHERE exchange_id IN (SELECT id FROM exchanges WHERE document_id=?)",
               (document,))
    db.execute("DELETE FROM exchanges WHERE document_id=?", (document,))


def execute(db, args, access):
    require_access(db, access, admin=args.action == "resolve")
    bind_access(db, access)
    with transaction(db):
        if args.action == "list":
            text = ", g.text" if args.show_text and args.state != "discarded" else ""
            rows = [dict(row) for row in db.execute(f"""SELECT g.id ref,v.label,g.start_ms,g.end_ms,
                q.reasons,q.state {text} FROM segments g {SEGMENT_FROM}
                JOIN quarantine q ON q.segment_id=g.id WHERE s.subject_id=? AND q.state=?
                AND ({VISIBLE_DOCUMENT}) ORDER BY g.id""", (args.subject, args.state))]
            for row in rows:
                row["reasons"] = json.loads(row["reasons"])
            audit(db, access, "quarantine list", args.subject, [row["ref"] for row in rows])
            return rows
        row = db.execute("""SELECT g.id, g.source_id,g.document_id,s.subject_id,g.speaker_id FROM segments g
                            JOIN quarantine q ON q.segment_id=g.id JOIN sources s ON s.id=g.source_id
                            WHERE g.id=? AND q.state='open'""", (args.ref,)).fetchone()
        if not row:
            raise DPEError("quarantine segment unavailable")
        speaker = row["speaker_id"]
        if args.speaker:
            replacement = db.execute("SELECT id FROM speakers WHERE source_id=? AND label=?",
                                     (row["source_id"], args.speaker)).fetchone()
            if not replacement:
                raise DPEError("speaker: not a participant of this recording")
            speaker = replacement[0]
        state = "discarded" if args.discard else "reassigned" if args.speaker else "confirmed"
        db.execute("UPDATE segments SET speaker_id=?,attribution_confidence=? WHERE id=?",
                   (speaker, "low" if args.discard else "verified", args.ref))
        db.execute("UPDATE quarantine SET state=?,resolved_by=?,resolved_at=?,note=? WHERE segment_id=?",
                   (state, args.by, now(), args.note, args.ref))
        discard_exchanges(db, row["document_id"])
        build_exchanges(db, row["source_id"], row["document_id"], recording=True)
        audit(db, access, "quarantine resolve", row["subject_id"], [args.ref])
        return {"ref": args.ref, "state": state}
