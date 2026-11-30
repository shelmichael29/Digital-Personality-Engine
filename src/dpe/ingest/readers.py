from dpe.warnings import warn
import re

from dpe.errors import DPEError
from dpe.models import Span
from .segment import chunks, paragraphs

TURN = re.compile(r"^(?:\[(\d{2}):([0-5]\d):([0-5]\d)\]\s+)?([A-Z][A-Z0-9_]{0,31})(\?)?:[ \t]*(.*)$")


def bracket_turns(text, speakers, method, name, *, unlabeled=False, end_ms=None):
    turns = []
    offset = 0
    for line_no, line in enumerate(text.split("\n"), 1):
        start = offset
        offset += len(line) + 1
        if not line:
            continue
        m = TURN.match(line)
        if not m:
            if not turns or re.match(r"^\[\d[^]]*:", line):
                raise DPEError(f"{name} line {line_no}: expected speaker label or valid timestamp")
            turns[-1].end = start + len(line)
            continue
        label = m[4].strip()
        if label not in speakers:
            raise DPEError(
                f"{name} line {line_no}: unmapped speaker {label} — if this line is prose, "
                "not a speaker label, prefix it with the current speaker's label or lowercase "
                "the first word"
            )
        time = None if m[1] is None else (
            int(m[1])*3600 + int(m[2])*60 + int(m[3]))*1000
        if unlabeled:
            confidence = "low"
        elif m[5]:
            confidence = "low"
            warn(name, f"line {line_no}: uncertain speaker {label}")
        else:
            confidence = {"human": "verified", "publisher": "verified",
                          "asr": "high", "unknown": "unknown"}[method]
        if turns:
            turns[-1].end_ms = time
        turns.append(Span(start + m.start(6), start + len(line), f"line {line_no}",
                          label=label, confidence=confidence, start_ms=time))
        if time is not None:
            turns[-1].locator = ":".join(m.groups()[:3])
    if turns and end_ms is not None:
        turns[-1].end_ms = end_ms
    for turn in turns:
        if turn.end_ms is not None and turn.start_ms is not None:
            if turn.end_ms < turn.start_ms:
                raise DPEError(f"{name} {turn.locator}: decreasing timestamp")
            h, rem = divmod(turn.end_ms//1000, 3600)
            minute, sec = divmod(rem, 60)
            turn.locator += f"–{h:02}:{minute:02}:{sec:02}"
    return turns


def segment_turns(text, turns, limit):
    for turn in turns:
        for a, b in chunks(text, turn.start, turn.end, limit):
            yield Span(a, b, turn.locator, label=turn.label, confidence=turn.confidence,
                       start_ms=turn.start_ms, end_ms=turn.end_ms, asr_confidence=turn.asr_confidence)


def transcript(text, speakers, method, limit, name, *, unlabeled=False):
    return segment_turns(text, bracket_turns(text, speakers, method, name, unlabeled=unlabeled), limit)


def spans(text, file, speakers, limit, name, *, unlabeled=False):
    if file["format"] == "transcript":
        return transcript(text, speakers, file["transcript_method"], limit, name, unlabeled=unlabeled)
    return paragraphs(text, file["format"], limit)
