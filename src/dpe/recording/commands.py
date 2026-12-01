"""Command arguments and package validation for recording operations."""

import os
from pathlib import Path

from dpe.errors import DPEError

from .package import load_package, package_directories


def register_recording(top, sub, command):
    recording = sub(command(top, "recording"), "action")
    command(recording, "validate").add_argument("path", type=Path)
    import_ = command(recording, "import")
    import_.add_argument("path", type=Path)
    import_.add_argument("--subject", required=True)
    import_.add_argument("--dry-run", action="store_true")
    import_.add_argument("--min-asr-confidence", type=float, default=.6)
    import_.add_argument("--continue-on-error", action="store_true")
    import_.add_argument("--keep-staged", action="store_true")
    transcribe = command(recording, "transcribe")
    transcribe.add_argument("path", type=Path)
    transcribe.add_argument("--subject", required=True)
    transcribe.add_argument("--show-text", action="store_true")
    transcribe.add_argument("--engine", choices=("mock", "whisperx"), default="whisperx")
    transcribe.add_argument("--model-dir")
    transcribe.add_argument("--device", choices=("auto", "cpu", "cuda"), default="auto")
    transcribe.add_argument("--asr-model")
    transcribe.add_argument("--compute-type")
    transcribe.add_argument("--language")
    transcribe.add_argument("--batch-size", type=int, default=8)
    transcribe.add_argument("--threads", type=int, default=os.cpu_count() or 1)
    assignment = command(recording, "assign-speakers")
    assignment.add_argument("key")
    assignment.add_argument("--subject", required=True)
    assignment.add_argument("--map", action="append", default=[])
    assignment.add_argument("--single-speaker", action="store_true")
    assignment.add_argument("--merge", action="store_true")
    staged = sub(command(recording, "staging"), "operation")
    for operation in ("list", "show", "discard"):
        cmd = command(staged, operation)
        cmd.add_argument("--subject", required=True)
        if operation != "list":
            cmd.add_argument("key")
    remove = command(recording, "delete")
    remove.add_argument("key")
    remove.add_argument("--subject", required=True)
    remove.add_argument("--reason", required=True)
    audience = command(recording, "audience")
    audience.add_argument("key")
    audience.add_argument("--subject", required=True)
    audience.add_argument("--groups", default="")
    audience.add_argument("--viewers", default="")


def validate_packages(path):
    packages = []
    for directory in package_directories(path):
        try:
            manifest, assets, _, _, turns, _ = load_package(directory)
        except DPEError as exc:
            packages.append({"package": directory.name, "error": str(exc)})
        else:
            entry = {"package": manifest["recording_key"], "turns": len(turns), "media_assets": len(assets)}
            if manifest["transcript"] is None:
                entry["status"] = "needs_transcription"
            packages.append(entry)
    return {"packages": packages, "errors": [p["error"] for p in packages if "error" in p]}
