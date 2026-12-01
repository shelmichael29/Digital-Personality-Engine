"""Local ASR model checks, public transcription, and quality measurements."""

from dataclasses import asdict
from pathlib import Path
from time import perf_counter

from dpe.errors import DPEError
from dpe.eval.storage import atomic_text, eval_root, inside, read_json, require_ignored, write_json

from .assemble import assemble
from .registry import get_transcriber, transcribe


def options(parser):
    parser.add_argument("--engine", choices=("mock", "whisperx"), default="whisperx")
    parser.add_argument("--model-dir")
    parser.add_argument("--device", choices=("auto", "cpu", "cuda"), default="auto")
    parser.add_argument("--asr-model")
    parser.add_argument("--compute-type")
    parser.add_argument("--batch-size", type=int, default=8)
    parser.add_argument("--language", default="en")


def register_asr(top, sub, command):
    actions = sub(command(top, "asr"), "action")
    check = command(actions, "check")
    check.add_argument("--model-dir", required=True)
    check.add_argument("--write-lock", action="store_true")
    public = command(actions, "transcribe-file")
    public.add_argument("audio", type=Path)
    public.add_argument("--out", type=Path, required=True)
    options(public)
    bench = command(actions, "bench")
    bench.add_argument("--ref", type=Path, required=True)
    bench.add_argument("--hyp-out", type=Path, required=True)
    bench.add_argument("--collar-ms", type=int, default=250)
    options(bench)


def adapter_for(args):
    options = {} if args.engine == "mock" else {key: getattr(args, key) for key in
                                                ("model_dir", "device", "asr_model", "compute_type", "batch_size")}
    return get_transcriber(args.engine, **options)


def timestamp(ms):
    seconds, milliseconds = divmod(ms, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02}.{milliseconds:03}"


def public_transcribe(args):
    require_ignored(args.out.resolve(), "ASR output")
    adapter = adapter_for(args)
    started = perf_counter()
    result = transcribe(adapter, args.audio, language=args.language, min_speakers=None, max_speakers=None)
    transcript, _, _ = assemble(result)
    lines = ["WEBVTT", ""]
    for row in transcript["segments"]:
        lines.extend([f'{timestamp(row["start_ms"])} --> {timestamp(row["end_ms"])}',
                      f'<v {row["speaker"]}>{row["text"]}</v>', ""])
    atomic_text(args.out, "\n".join(lines))
    write_json(args.out.with_name(args.out.name + ".engine.json"), asdict(adapter.describe()))
    return dict(out=str(args.out), segments=len(result.segments), wall_ms=round((perf_counter() - started) * 1000))


def execute(args, *, db=None, db_path=None, access=None):
    if args.action == "check":
        from .whisperx_adapter import check_models
        return check_models(args.model_dir, write_lock=args.write_lock)
    if args.action == "transcribe-file":
        return public_transcribe(args)
    return bench(args, db=db, db_path=db_path, access=access)

def bench(args, *, db=None, db_path=None, access=None):
    import platform
    from dpe.recording.package import _load_package, load_package, package_directories
    from .metrics import der, wer
    from .registry import preflight
    from dpe.vault.access import audit

    packages = package_directories(args.ref)
    manifests = [(package, _load_package(package, verify_audio=False)) for package in packages]
    if not access:
        for _, manifest in manifests:
            if db is None or not db.execute(
                "SELECT 1 FROM subjects WHERE id=? AND subject_kind='public_figure'",
                (manifest["subject_id"],),
            ).fetchone():
                raise DPEError("personal recordings must be benchmarked inside their family vault (--db VAULT)")
    adapter = adapter_for(args)
    output = args.hyp_out.resolve()
    if access:
        allowed = inside(eval_root(family_db=db), "asr")
        if not output.is_relative_to(allowed):
            raise DPEError("personal ASR bench output must stay inside the vault eval/asr directory")
    if access:
        relative = output.relative_to(Path(db_path).resolve().parent).as_posix()
        if db.execute("""SELECT 1 FROM deletion_ledger l,json_each(l.record,'$.eval_runs') r
                          WHERE r.value=? LIMIT 1""", (relative,)).fetchone():
            raise DPEError("ASR bench path reserved by a deletion tombstone")
    require_ignored(output, "ASR bench output", directory=True)
    reports = []
    for package, manifest in manifests:
        if access:
            preflight(adapter, db, access, manifest)
        manifest, assets, _, _, _, _ = load_package(package)
        if manifest["transcript"] is None or manifest["transcript"]["format"] != "dpe_json":
            raise DPEError("ASR bench requires a human dpe_json reference")
        reference = read_json(package / manifest["transcript"]["path"])["segments"]
        rows, labels, words = [], [], []
        started = perf_counter()
        for index, asset in enumerate(assets):
            result = transcribe(adapter, asset["path"], language=args.language,
                                min_speakers=None, max_speakers=None, db=db, access=access,
                                manifest=manifest if access else None)
            shifted, names, _ = assemble(result, offset_ms=asset["offset_ms"], asset=index, first_label=len(labels) + 1)
            rows.extend(shifted["segments"])
            labels.extend(names)
            words.extend(word for segment in result.segments for word in segment.words)
        elapsed = perf_counter() - started
        audio_ms = sum(a["duration_ms"] for a in assets)
        if access:
            audit(db, access, "asr bench", manifest["subject_id"], [manifest["recording_key"]], external=adapter.external)
        reports.append(dict(recording_key=manifest["recording_key"], subject_id=manifest["subject_id"],
                            declared_participants=manifest["participants"],
                            wer=wer(" ".join(r["text"] for r in reference), " ".join(r["text"] for r in rows)),
                            der=der(reference, [dict(r, speaker=r["speaker"].removesuffix("?")) for r in rows], args.collar_ms), rtf=elapsed * 1000 / audio_ms,
                            timing_coverage=(sum(w.start_ms is not None and w.end_ms is not None for w in words) / len(words) if words else None)))
    report = dict(engine=asdict(adapter.describe()), machine=platform.processor() or platform.machine(),
                  collar_ms=args.collar_ms, overlap_scored=True, recordings=reports)
    write_json(output / "report.json", report)
    atomic_text(output / "report.md", "# Transcription benchmark\n\n" +
                "\n".join(f'{r["recording_key"]} WER {r["wer"]["wer"]}, DER {r["der"]["der"]}, RTF {r["rtf"]}' for r in reports) +
                f"\n\nCollar {args.collar_ms} ms. Overlap scored.\n")
    return report
