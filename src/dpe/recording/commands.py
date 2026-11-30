"""Command arguments and package validation for recording operations."""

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
            packages.append({"package": manifest["recording_key"], "turns": len(turns), "media_assets": len(assets)})
    return {"packages": packages, "errors": [p["error"] for p in packages if "error" in p]}
