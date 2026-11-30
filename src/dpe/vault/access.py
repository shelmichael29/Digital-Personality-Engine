"""Authorization supplied by the trusted local command-line interface."""

import json
from dataclasses import dataclass

from dpe.db.connection import now
from dpe.errors import DPEError


@dataclass(frozen=True)
class AccessContext:
    viewer_key: str
    role: str
    trust: str

    def __post_init__(self):
        if self.trust == "authenticated":
            raise DPEError("authentication not implemented")
        if self.trust != "local_trusted":
            raise DPEError("vault: invalid access trust")


def require_access(db, access, *, admin=False, owner=False):
    viewer = None
    if isinstance(access, AccessContext):
        viewer = db.execute("SELECT role FROM viewers WHERE viewer_key=?", (access.viewer_key,)).fetchone()
    if admin or owner:
        roles = {"owner"} if owner else {"owner", "executor"}
        if not viewer or viewer["role"] not in roles or viewer["role"] != access.role:
            raise DPEError("owner required" if owner else "owner or executor required")
    if not viewer or viewer["role"] != access.role:
        raise DPEError("viewer required for personal subject")
    return access


def audit(db, access, command, subject_id=None, refs=(), *, external=False):
    db.execute("""INSERT INTO access_log(at,viewer_key,role,trust,command,subject_id,refs,external)
                  VALUES(?,?,?,?,?,?,?,?)""",
               (now(), access.viewer_key, access.role, access.trust, command, subject_id,
                json.dumps(list(refs), separators=(",", ":")), int(external)))


def bind_access(db, access, *, external=False):
    """Bind a verified request identity to the guarded SQL on this connection."""
    require_access(db, access)
    db.create_function("dpe_viewer", 0, lambda: access.viewer_key)
    db.create_function("dpe_external", 0, lambda: int(external))


def transfer_required(db, sid, external):
    if not external:
        return
    from dpe.consent.state import active, subject_person

    person = subject_person(db, sid)
    if not active(db, sid, person["person_key"], "transfer"):
        raise DPEError("transfer consent required for external provider")
