import hashlib
from pathlib import Path


def assemble(db, sid, name, mode, bans, *, persist=True):
    template = Path(__file__).with_name("templates") / (mode + ".txt")
    rules = template.read_text(encoding="utf8").format(display_name=name,
                                                       banned_phrases=", ".join(bans) or "(none)")
    assets = db.execute("""SELECT kind,content FROM subject_assets WHERE subject_id=?
        AND kind IN ('profile','reasoning_framework','system_prompt') ORDER BY kind,version,id""", (sid,))
    background = "\n\n".join(kind + "\n" + content for kind, content in assets)
    instructions = "Historical background assets:\n" + background + "\n\nCurrent response rules:\n" + rules
    digest = hashlib.sha256(instructions.encode()).hexdigest()
    if persist:
        db.execute("""INSERT INTO subject_assets(subject_id,kind,version,filename,content,sha256)
            VALUES (?,'other',?,?,?,?) ON CONFLICT(subject_id,kind,version) DO NOTHING""",
                   (sid, "0.3-" + digest, f"instructions_v0.3_{mode}.txt", instructions, digest))
    return instructions, digest
