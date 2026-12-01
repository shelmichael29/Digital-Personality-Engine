"""Local ASR model checks, public transcription, and quality measurements."""

import os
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
    parser.add_argument("--threads", type=int, default=os.cpu_count() or 1)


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
                                                ("model_dir", "device", "asr_model", "compute_type", "batch_size", "threads")}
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
    try:
        result = transcribe(adapter, args.audio, language=args.language, min_speakers=None, max_speakers=None)
        info = asdict(adapter.describe())
    finally:
        adapter.close()
    transcript, _, _ = assemble(result)
    lines = ["WEBVTT", ""]
    for row in transcript["segments"]:
        lines.extend([f'{timestamp(row["start_ms"])} --> {timestamp(row["end_ms"])}',
                      f'<v {row["speaker"]}>{row["text"]}</v>', ""])
    atomic_text(args.out, "\n".join(lines))
    write_json(args.out.with_name(args.out.name + ".engine.json"), info)
    return dict(out=str(args.out), segments=len(result.segments), wall_ms=round((perf_counter() - started) * 1000))


def execute(args, *, db=None, db_path=None, access=None):
    if args.action == "check":
        from .whisperx_adapter import check_models
        return check_models(args.model_dir, write_lock=args.write_lock)
    if args.action == "transcribe-file":
        return public_transcribe(args)
    return bench(args, db=db, db_path=db_path, access=access)

def bench(args, *, db=None, db_path=None, access=None):
    adapter = adapter_for(args)
    try:
        return _bench(args, adapter, db=db, db_path=db_path, access=access)
    finally:
        adapter.close()


def _bench(args, adapter, *, db=None, db_path=None, access=None):
    import platform
    import sys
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
    reports, hypotheses = [], {}
    for package, manifest in manifests:
        if access:
            preflight(adapter, db, access, manifest)
        manifest, assets, _, _, _, _ = load_package(package)
        if manifest["transcript"] is None or manifest["transcript"]["format"] != "dpe_json":
            raise DPEError("ASR bench requires a human dpe_json reference")
        reference = read_json(package / manifest["transcript"]["path"])["segments"]
        rows, labels, words = [], [], []
        stages = dict.fromkeys(("lock_ms", "load_ms", "diarize_ms", "asr_ms", "align_ms", "assign_ms"), 0.0)
        started = perf_counter()
        for index, asset in enumerate(assets):
            result = transcribe(adapter, asset["path"], language=args.language,
                                min_speakers=None, max_speakers=None, db=db, access=access,
                                manifest=manifest if access else None)
            for key in stages:
                stages[key] += getattr(adapter, "last_timings", {}).get(key, 0)
            shifted, names, _ = assemble(result, offset_ms=asset["offset_ms"], asset=index, first_label=len(labels) + 1)
            rows.extend(shifted["segments"])
            labels.extend(names)
            words.extend(word for segment in result.segments for word in segment.words)
        elapsed = perf_counter() - started
        audio_ms = sum(a["duration_ms"] for a in assets)
        if access:
            audit(db, access, "asr bench", manifest["subject_id"], [manifest["recording_key"]], external=adapter.external)
        scores = der(reference, [dict(r, speaker=r["speaker"].removesuffix("?")) for r in rows], args.collar_ms)
        denominator = scores["reference_speaker_ms"]
        scores["confusion_rate"] = scores["confusion_ms"] / denominator if denominator else None
        hypotheses[manifest["recording_key"]] = dict(segments=rows, der_mapping=scores["mapping"])
        reports.append(dict(recording_key=manifest["recording_key"], subject_id=manifest["subject_id"],
                            declared_participants=manifest["participants"],
                            wer=wer(" ".join(r["text"] for r in reference), " ".join(r["text"] for r in rows)),
                            der=scores, rtf=elapsed * 1000 / audio_ms, rtf_total=elapsed * 1000 / audio_ms,
                            rtf_inference=sum(stages[k] for k in ("diarize_ms", "asr_ms", "align_ms", "assign_ms")) / audio_ms,
                            stages_ms=stages,
                            timing_coverage=(sum(w.start_ms is not None and w.end_ms is not None for w in words) / len(words) if words else None)))
    try:
        import resource
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        peak = peak if sys.platform == "darwin" else peak * 1024
    except (ImportError, AttributeError):
        peak = None
    try:
        ram = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    except (ValueError, OSError, AttributeError):
        ram = None
    cpu = platform.processor() or platform.machine()
    if sys.platform.startswith("linux"):
        try:
            with open("/proc/cpuinfo") as stream:
                cpu = next(line.split(":", 1)[1].strip() for line in stream if line.startswith("model name"))
        except (OSError, StopIteration):
            pass
    elif sys.platform == "darwin":
        import subprocess
        try:
            cpu = subprocess.check_output(["sysctl", "-n", "machdep.cpu.brand_string"], text=True).strip()
        except (OSError, subprocess.CalledProcessError):
            pass
    machine = dict(cpu_model=cpu, logical_cpus=os.cpu_count(), ram_bytes=ram, threads=args.threads, peak_rss_bytes=peak)
    report = dict(engine=asdict(adapter.describe()), machine=machine,
                  collar_ms=args.collar_ms, overlap_scored=True, recordings=reports)
    if len(reports) > 1:
        words = sum(r["wer"]["reference_words"] for r in reports)
        errors = sum(sum(r["wer"][key] for key in ("substitutions", "deletions", "insertions")) for r in reports)
        speaker_ms = sum(r["der"]["reference_speaker_ms"] for r in reports)
        der_errors = sum(sum(r["der"][key] for key in ("missed_ms", "false_alarm_ms", "confusion_ms")) for r in reports)
        confusion = sum(r["der"]["confusion_ms"] for r in reports)
        report["combined"] = dict(wer=errors / words if words else None, wer_errors=errors, wer_reference_words=words,
            der=der_errors / speaker_ms if speaker_ms else None, der_error_ms=der_errors,
            der_reference_speaker_ms=speaker_ms, confusion_rate=confusion / speaker_ms if speaker_ms else None,
            method="micro-average")
    for key, hypothesis in hypotheses.items():
        from dpe.eval.storage import identifier
        write_json(output / (identifier(key) + ".hyp.json"), hypothesis)
    write_json(output / "report.json", report)
    lines = ["# Transcription benchmark", "", f"Engine {report['engine']}", f"Machine {machine}",
             f"Collar {args.collar_ms} ms. Overlap scored.", "",
             "| Recording | WER | S/D/I | Reference words | DER | Missed/false alarm/confusion ms | Confusion rate | RTF total | RTF inference |",
             "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for row in reports:
        w, d = row["wer"], row["der"]
        lines.append(f"| {row['recording_key']} | {w['wer']} | {w['substitutions']}/{w['deletions']}/{w['insertions']} | {w['reference_words']} | {d['der']} | {d['missed_ms']}/{d['false_alarm_ms']}/{d['confusion_ms']} | {d['confusion_rate']} | {row['rtf_total']} | {row['rtf_inference']} |")
    if "combined" in report:
        combined = report["combined"]
        counts = [sum(r["wer"][key] for r in reports) for key in ("substitutions", "deletions", "insertions")]
        durations = [sum(r["der"][key] for r in reports) for key in ("missed_ms", "false_alarm_ms", "confusion_ms")]
        lines.append(f"| Combined | {combined['wer']} | {counts[0]}/{counts[1]}/{counts[2]} | {combined['wer_reference_words']} | {combined['der']} | {durations[0]}/{durations[1]}/{durations[2]} | {combined['confusion_rate']} | — | — |")
    for row in reports:
        lines.append("")
        lines.append(f"Stage timings (ms) for {row['recording_key']}: {row['stages_ms']}")
    atomic_text(output / "report.md", "\n".join(lines) + "\n")
    return report
