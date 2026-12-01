"""Generate fictional packages and deterministic speech-free PCM at test time."""

import hashlib
import json
import struct
import wave

SUBJECT = "FAM-T001"
STORY = "The luminous moon dial measured the fictional workshop compass near the window."
SPOUSE_STORY = "The quartz lantern circled the violet observatory in this fictional rehearsal."
FINCH = {"label": "FINCH", "person_key": "FINCH", "role": "subject"}
WREN = {"label": "WREN", "person_key": "WREN", "role": "interviewer"}
UNKNOWN = {"label": "UNKNOWN_1", "person_key": None, "role": "unknown"}


def edit(path, change):
    manifest = path / "recording.json"
    value = json.loads(manifest.read_text())
    change(value)
    manifest.write_text(json.dumps(value))


def setup(invoke):
    for key, options in (("FINCH", ("--is-subject",)), ("WREN", ()), ("LARK", ())):
        invoke("person", "add", "--subject", SUBJECT, "--key", key, "--name", f"Fixture {key}",
               "--viewer", "OWNER", *options)
        if key != "LARK":
            for scope in ("capture", "retention", "persona_use"):
                invoke("consent", "grant", "--subject", SUBJECT, "--person", key,
                       "--scope", scope, "--viewer", "OWNER")
    for key, role in (("EXECUTOR", "executor"), ("MEMBER", "family"), ("SPOUSE", "family"), ("GUEST", "guest")):
        invoke("viewer", "add", "--key", key, "--name", f"Fixture {key}", "--role", role, "--viewer", "OWNER")
    for group in ("family", "spouse"):
        invoke("group", "add", "--key", group, "--viewer", "OWNER")
    for group, key in (("family", "MEMBER"), ("family", "SPOUSE"), ("spouse", "SPOUSE")):
        invoke("group", "join", "--key", group, "--member", key, "--viewer", "OWNER")


def package(root, key, kind, content, people, *, audio=True, groups=(), bad_hash=False, frequency=7):
    folder = root / key
    folder.mkdir(parents=True)
    (folder / "transcript.txt").write_text(content)
    assets = []
    if audio:
        audio_dir = folder / "audio"
        audio_dir.mkdir()
        path = audio_dir / "sample.wav"
        with wave.open(str(path), "wb") as wav:
            wav.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
            wav.writeframes(b"".join(struct.pack("<h", (i * frequency) % 1000) for i in range(32000)))
        assets.append(dict(path="audio/sample.wav", sha256="0" * 64 if bad_hash else
                           hashlib.sha256(path.read_bytes()).hexdigest(), format="wav_pcm16",
                           sample_rate=8000, channels=1, duration_ms=4000, offset_ms=0, regions=[]))
    record = dict(package_version=1, recording_key=key, subject_id=SUBJECT, captured_by="phone",
                  device=dict(model="Fixture device", app="Fixture app", boot_id=None),
                  capture_start_utc="2025-02-03T12:00:00Z", utc_uncertainty_ms=100,
                  clock_source="phone_network", language="en", audio=assets,
                  transcript=dict(path="transcript.txt", format=kind, method="human"), participants=people,
                  audience=dict(groups=list(groups), viewers=[]))
    (folder / "recording.json").write_text(json.dumps(record))
    return folder


def build(root):
    package(root, "R0001", "bracket", f"[00:00:00] FINCH: {STORY}", [FINCH])
    vtt = """WEBVTT

00:00.000 --> 00:00.400
<v WREN>Where did the fictional workshop keep its stargazer lens?

00:00.450 --> 00:01.000
<v FINCH>The workshop kept its stargazer lens beside the brass clock.

00:01.100 --> 00:01.450
<v WREN?>Could the cardboard tower stand on its side?

00:01.600 --> 00:02.600
<v FINCH>A papier mache compass balanced against the violet panel. [crosstalk]

00:02.100 --> 00:02.700
<v UNKNOWN_1>The stage crew whispered about the imaginary glass gears.
"""
    package(root, "R0002", "webvtt", vtt, [FINCH, WREN, UNKNOWN], groups=["family"], frequency=9)
    body = {"segments": [dict(start_ms=0, end_ms=1000, speaker="FINCH", text="The cardboard sundial tilted.",
                              confidence=.5, words=[{"w": "The", "start_ms": 0}, {"w": "cardboard"}])]}
    package(root, "R0003", "dpe_json", json.dumps(body), [FINCH], frequency=11)
    package(root, "R0004", "bracket", f"[00:00:00] FINCH: {SPOUSE_STORY}", [FINCH],
            groups=["spouse"], frequency=13)
    package(root, "R0005", "bracket", "[00:00:00] LARK: My fictional scene starts at dawn.",
            [dict(label="LARK", person_key="LARK", role="participant")])
    package(root, "R0006", "bracket", f"[00:00:00] FINCH: {STORY}", [FINCH], bad_hash=True)
    package(root, "R0007", "srt", "1\n00:00:00,000 --> 00:00:01,000\nFINCH: The papier mache telescope rose.",
            [FINCH], audio=False)


def build_asr(root):
    """Synthetic ASR inputs and hash-bound outputs, generated without speech files."""
    for key in ("A0001", "A0002", "A0003", "A0004", "A0005", "A0006"):
        people = [FINCH, WREN] if key != "A0006" else [FINCH, dict(label="LARK", person_key="LARK", role="participant")]
        if key == "A0002":
            people.append(UNKNOWN)
        folder = package(root, key, "dpe_json", "", people, frequency=17)
        manifest = json.loads((folder / "recording.json").read_text())
        manifest["transcript"] = None
        if key in {"A0002", "A0003", "A0004", "A0005"}:
            manifest["package_version"] = 2
            second = folder / "audio/second.wav"
            with wave.open(str(second), "wb") as wav:
                wav.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
                wav.writeframes(b"".join(struct.pack("<h", (i * 23) % 1000) for i in range(32000)))
            manifest["audio"].append(dict(manifest["audio"][0], path="audio/second.wav", offset_ms=6000,
                                           sha256=hashlib.sha256(second.read_bytes()).hexdigest()))
        if key == "A0005":
            manifest["audio"][1]["offset_ms"] = 3000
        reference = {"segments": [dict(start_ms=0, end_ms=1000, speaker="FINCH", text="The fictional dial moved.", asset=0),
                                  dict(start_ms=6100, end_ms=7100, speaker="WREN", text="The fictional bell rang.", asset=1)]}
        if key in {"A0003", "A0004", "A0005"}:
            manifest["transcript"] = dict(path="transcript.json", format="dpe_json", method="human")
            if key == "A0004":
                reference["segments"][1].update(start_ms=4500, end_ms=5000)
            (folder / "transcript.json").write_text(json.dumps(reference))
        (folder / "recording.json").write_text(json.dumps(manifest))
        for asset in manifest["audio"]:
            audio = folder / asset["path"]
            result = dict(audio_sha256=asset["sha256"], language="en", duration_ms=4000,
                          speakers=["SPEAKER_00", "SPEAKER_01"], segments=[
                dict(start_ms=0, end_ms=2000, text="The fictional dial slowly moved", words=[
                    dict(text=text, start_ms=i * 400, end_ms=(i + 1) * 400, p=.9,
                         speaker="SPEAKER_00" if i < 3 else "SPEAKER_01")
                    for i, text in enumerate("The fictional dial slowly moved".split())]),
                dict(start_ms=2100, end_ms=2900, text="Fictional silence", words=[dict(text="Fictional", speaker=None),
                                                                                 dict(text="silence", speaker=None)]),
                dict(start_ms=3000, end_ms=4000, text="The fictional bell rang", words=[
                    dict(text=text, start_ms=3000 + i * 250, end_ms=3250 + i * 250, p=.3, speaker="SPEAKER_00")
                    for i, text in enumerate("The fictional bell rang".split())])])
            audio.with_name(audio.name + ".mock_asr.json").write_text(json.dumps(result))
