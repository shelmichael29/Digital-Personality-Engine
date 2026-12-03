"""Local ASR model checks, public transcription, and quality measurements."""

import hashlib
import os
from dataclasses import asdict
from pathlib import Path
from time import perf_counter

from dpe.errors import DPEError
from dpe.eval.storage import atomic_text, canonical, eval_root, identifier, inside, read_json, require_ignored, write_json
from dpe.ingest.manifest import contained_path, json_data, keys
from dpe.recording.importer import check_people
from dpe.recording.package import _load_package, load_package, package_directories, participants
from dpe.recording.readers import json_cues
from dpe.vault.access import audit, require_access

from .assemble import assemble
from .metrics import recording_scores
from .registry import get_transcriber, preflight, transcribe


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
    score = command(actions, "score")
    score.add_argument("--ref", type=Path, required=True)
    score.add_argument("--hyp", type=Path, required=True)
    score.add_argument("--out", type=Path, required=True)
    score.add_argument("--collar-ms", type=int, default=250)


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
    if args.action == "score":
        return score(args, db=db, db_path=db_path, access=access)
    return bench(args, db=db, db_path=db_path, access=access)


def bench(args, *, db=None, db_path=None, access=None):
    adapter = adapter_for(args)
    try:
        return _bench(args, adapter, db=db, db_path=db_path, access=access)
    finally:
        adapter.close()


def reference_packages(path, db, access):
    if access:
        require_access(db, access, admin=True)
    manifests = [(package, _load_package(package, verify_audio=False)) for package in package_directories(path)]
    seen = set()
    for _, manifest in manifests:
        key = manifest["recording_key"]
        if key in seen:
            raise DPEError(f"ASR reference: duplicate recording key {key}")
        seen.add(key)
        if not access and (db is None or not db.execute(
            "SELECT 1 FROM subjects WHERE id=? AND subject_kind='public_figure'", (manifest["subject_id"],)
        ).fetchone()):
            raise DPEError("personal recordings must be benchmarked inside their family vault (--db VAULT)")
    return manifests


def report_output(path, action, db, db_path, access):
    output = path.resolve()
    if access:
        root = eval_root(family_db=db)
        allowed = inside(root, "asr")
        if allowed.is_symlink() or not output.is_relative_to(allowed):
            raise DPEError(f"personal ASR {action} output must stay inside the vault eval/asr directory")
        relative = output.relative_to(Path(db_path).resolve().parent).as_posix()
        reserved = db.execute("""SELECT 1 FROM deletion_ledger l,json_each(l.record,'$.eval_runs') r
                                 WHERE ?=r.value OR instr(?,r.value||'/')=1 LIMIT 1""",
                              (relative, relative)).fetchone()
        if reserved:
            raise DPEError(f"ASR {action} path reserved by a deletion tombstone")
    require_ignored(output, f"ASR {action} output", directory=True)
    return output


def recording_identity(manifest):
    return dict(recording_key=manifest["recording_key"], subject_id=manifest["subject_id"],
                declared_participants=manifest.get("declared_participants", manifest["participants"]))


def recording_report(manifest, reference, hypothesis, collar):
    return {**recording_identity(manifest), **recording_scores(reference, hypothesis, collar)}


def check_bench_reuse(output, manifests):
    existing = {path.name.removesuffix(".hyp.json") for path in output.glob("*.hyp.json")}
    if not existing:
        return
    try:
        rows = {row["recording_key"]: row for row in read_json(output / "report.json")["recordings"]}
        identities = {manifest["recording_key"]: recording_identity(manifest) for _, manifest in manifests}
        if all(all(rows[key][field] == value for field, value in identities[key].items()) for key in existing):
            return
    except (DPEError, KeyError, TypeError):
        pass
    raise DPEError("personal ASR bench output contains hypotheses with different or unknown provenance")


def reference_segments(package, manifest):
    transcript = manifest["transcript"]
    if not transcript or transcript.get("format") != "dpe_json" or transcript.get("method") != "human":
        raise DPEError(f"{package.name}: ASR scoring requires a human dpe_json reference")
    return read_json(contained_path(package, transcript["path"], "transcript.path"))["segments"]


def _bench(args, adapter, *, db=None, db_path=None, access=None):
    import platform
    import sys

    manifests = reference_packages(args.ref, db, access)
    output = report_output(args.hyp_out, "bench", db, db_path, access)
    if access:
        check_bench_reuse(output, manifests)
    reports, hypotheses = [], {}
    for package, manifest in manifests:
        if access:
            preflight(adapter, db, access, manifest)
        manifest, assets, _, _, _, _ = load_package(package)
        reference = reference_segments(package, manifest)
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
        row = recording_report(manifest, reference, rows, args.collar_ms)
        hypotheses[manifest["recording_key"]] = dict(segments=rows, der_mapping=row["der"]["mapping"])
        inference_ms = sum(stages[k] for k in ("diarize_ms", "asr_ms", "align_ms", "assign_ms"))
        coverage = sum(w.start_ms is not None and w.end_ms is not None for w in words) / len(words) if words else None
        row.update(rtf=elapsed * 1000 / audio_ms, rtf_total=elapsed * 1000 / audio_ms,
                   rtf_inference=inference_ms / audio_ms, stages_ms=stages, timing_coverage=coverage)
        reports.append(row)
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
    report = report_data(reports, args.collar_ms, engine=asdict(adapter.describe()), machine=machine)
    write_json(output / "report.json", report)
    for key, hypothesis in hypotheses.items():
        write_json(output / (identifier(key) + ".hyp.json"), hypothesis)
    atomic_text(output / "report.md", report_markdown(report, "Transcription benchmark"))
    return report


def score(args, *, db=None, db_path=None, access=None):
    manifests = reference_packages(args.ref, db, access)
    output = report_output(args.out, "score", db, db_path, access)
    hyp_dir = args.hyp.resolve()
    require_ignored(hyp_dir, "ASR hypothesis", directory=True)
    if not hyp_dir.is_dir():
        raise DPEError("ASR hypothesis: expected a directory")
    paths = {path.name.removesuffix(".hyp.json"): path for path in hyp_dir.glob("*.hyp.json") if path.is_file()}
    reports, hashes, missing = [], {}, []
    for package, manifest in manifests:
        key = manifest["recording_key"]
        path = paths.pop(key, None)
        if path is None:
            missing.append(key)
            continue
        if access:
            declared = manifest.get("declared_participants", manifest["participants"])
            check_people(db, manifest["subject_id"], participants(declared))
        manifest, *_ = load_package(package, read_audio=False)
        reference = reference_segments(package, manifest)
        safe_path = inside(hyp_dir, path.name).resolve()
        require_ignored(safe_path, "ASR hypothesis")
        try:
            raw = safe_path.read_bytes()
        except OSError:
            raise DPEError(f"{key}: unreadable ASR hypothesis") from None
        hypothesis = json_data(raw, f"{key} hypothesis")
        keys(hypothesis, f"{key} hypothesis", "segments", "der_mapping")
        for cue in json_cues(canonical({"segments": hypothesis["segments"]})):
            if cue.end <= cue.start or not cue.label:
                raise DPEError(f"{key}: invalid ASR hypothesis segment")
        reports.append(recording_report(manifest, reference, hypothesis["segments"], args.collar_ms))
        hashes[path.name] = hashlib.sha256(raw).hexdigest()
        if access:
            audit(db, access, "asr score", manifest["subject_id"], [key])

    report = report_data(reports, args.collar_ms, hyp_source={"path": str(args.hyp), "sha256": hashes},
                         missing=sorted(missing), unmatched=sorted(path.name for path in paths.values()))
    write_json(output / "score.json", report)
    atomic_text(output / "score.md", report_markdown(report, "Transcription rescore"))
    return report


WER_VARIANTS = ("wer", "wer_scorable", "wer_clean")
EDITS = ("substitutions", "deletions", "insertions")
DER_COMPONENTS = ("missed_ms", "false_alarm_ms", "confusion_ms")


def report_data(recordings, collar, **metadata):
    if collar < 0:
        raise DPEError("DER collar must be nonnegative")
    report = dict(collar_ms=collar, overlap_scored=True, recordings=recordings, **metadata)
    if len(recordings) <= 1:
        return report
    combined = {"method": "micro-average"}
    for variant in WER_VARIANTS:
        words = sum(row[variant]["reference_words"] for row in recordings)
        errors = sum(row[variant][key] for row in recordings for key in EDITS)
        combined.update({variant: errors / words if words else None,
                         f"{variant}_errors": errors, f"{variant}_reference_words": words})
    speaker_ms = sum(row["der"]["reference_speaker_ms"] for row in recordings)
    der_errors = sum(row["der"][key] for row in recordings for key in DER_COMPONENTS)
    confusion = sum(row["der"]["confusion_ms"] for row in recordings)
    combined.update(der=der_errors / speaker_ms if speaker_ms else None, der_error_ms=der_errors,
                    der_reference_speaker_ms=speaker_ms, confusion_rate=confusion / speaker_ms if speaker_ms else None)
    report["combined"] = combined
    return report


def report_markdown(report, title):
    lines = [f"# {title}", ""]
    for key in ("engine", "machine", "hyp_source", "missing", "unmatched"):
        if key in report:
            lines.append(f"{key.capitalize()} {report[key]}")
    lines.extend([f"Collar {report['collar_ms']} ms. Overlap scored.", "",
                  "verbatim = every word as spoken; scorable = buried speech excluded; "
                  "clean = scorable with repeats and corrected restarts removed", "",
                  "| Recording | Verbatim WER | Scorable WER | Clean WER | S/D/I (verbatim) | Reference words (verbatim) | "
                  "DER | Missed/false alarm/confusion ms | Confusion rate | RTF total | RTF inference |",
                  "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"])

    def ratio(rate, errors, count):
        return f"{rate:.2%} ({errors}/{count})" if rate is not None else f"undefined ({errors}/{count})"

    def row_text(cells):
        return "| " + " | ".join(map(str, cells)) + " |"

    for row in report["recordings"]:
        rates = [ratio(row[key]["wer"], sum(row[key][edit] for edit in EDITS), row[key]["reference_words"])
                 for key in WER_VARIANTS]
        w, d = row["wer"], row["der"]
        lines.append(row_text([row["recording_key"], *rates, "/".join(str(w[key]) for key in EDITS),
                               w["reference_words"], d["der"], "/".join(str(d[key]) for key in DER_COMPONENTS),
                               d["confusion_rate"], row.get("rtf_total", "—"), row.get("rtf_inference", "—")]))
    if "combined" in report:
        combined = report["combined"]
        rates = [ratio(combined[key], combined[f"{key}_errors"], combined[f"{key}_reference_words"])
                 for key in WER_VARIANTS]
        counts = "/".join(str(sum(row["wer"][key] for row in report["recordings"])) for key in EDITS)
        durations = "/".join(str(sum(row["der"][key] for row in report["recordings"])) for key in DER_COMPONENTS)
        lines.append(row_text(["Combined", *rates, counts, combined["wer_reference_words"], combined["der"],
                               durations, combined["confusion_rate"], "—", "—"]))
    for row in report["recordings"]:
        if "stages_ms" in row:
            lines.extend(["", f"Stage timings (ms) for {row['recording_key']}: {row['stages_ms']}"])
    return "\n".join(lines) + "\n"
