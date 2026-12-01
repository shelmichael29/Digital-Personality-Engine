"""Viewer-gated WAV slicing and media provenance."""

import wave

from dpe.errors import DPEError
from dpe.eval.storage import inside
from dpe.retrieval.guards import SEGMENT_FROM, VISIBLE_DOCUMENT, VISIBLE_SEGMENT
from dpe.vault.access import audit, bind_access
from dpe.vault.storage import configured_paths, private_path


def media_info(db, ref):
    row = db.execute(f"""SELECT a.*,g.start_ms,g.end_ms FROM segments g {SEGMENT_FROM}
        JOIN media_assets a ON a.id=g.media_asset_id WHERE g.id=? AND ({VISIBLE_DOCUMENT})
        AND ({VISIBLE_SEGMENT})""", (ref,)).fetchone()
    if row is None:
        return None
    region = db.execute("""SELECT boot_id,mono_start_sample,mono_clock_hz FROM media_regions
        WHERE asset_id=? AND start_ms<=? AND end_ms>=? ORDER BY ordinal LIMIT 1""",
                        (row["id"], row["start_ms"] - row["offset_ms"], row["end_ms"] - row["offset_ms"])).fetchone()
    info = {key: row[key] for key in ("start_ms", "end_ms", "playable", "state")}
    info.update(asset_sha256=row["sha256"], **(dict(region) if region else {}))
    engine = db.execute("""SELECT engine_name,engine_version FROM transcription_runs
                           WHERE source_id=? ORDER BY id DESC LIMIT 1""", (row["source_id"],)).fetchone()
    if engine:
        info["engine"] = dict(name=engine["engine_name"], version=engine["engine_version"])
    return row, info


def clip(db, args, vault_path, vault, access):
    bind_access(db, access)
    visible = media_info(db, args.ref)
    if not visible:
        raise DPEError("audio no longer available")
    row, info = visible
    if row["state"] != "present":
        raise DPEError("audio no longer available")
    if args.pad_ms < 0:
        raise DPEError("pad-ms: expected nonnegative integer")
    audit(db, access, "source clip", row["subject_id"], [args.ref])
    if not row["playable"]:
        return dict(info, file=row["rel_path"])
    root, _ = configured_paths(vault_path, vault)
    source = inside(root, row["rel_path"])
    if not source.is_file():
        raise DPEError("audio no longer available")
    private_path(args.out)
    if args.out.exists():
        raise DPEError("clip output already exists")
    from dpe.eval.storage import atomic_bytes

    import io

    buffer = io.BytesIO()
    with wave.open(str(source), "rb") as original:
        hz = original.getframerate()
        start = max(0, (row["start_ms"] - row["offset_ms"] - args.pad_ms) * hz // 1000)
        end = min(original.getnframes(), ((row["end_ms"] - row["offset_ms"] + args.pad_ms) * hz + 999) // 1000)
        original.setpos(start)
        frames = original.readframes(end - start)
        with wave.open(buffer, "wb") as export:
            export.setnchannels(original.getnchannels())
            export.setsampwidth(original.getsampwidth())
            export.setframerate(hz)
            export.writeframes(frames)
    atomic_bytes(args.out, buffer.getvalue())
    return dict(info, out=str(args.out))
