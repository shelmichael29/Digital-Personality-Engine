"""Timed transcript readers backed by the shared segmenter."""

import html
import re
from dataclasses import dataclass

from dpe.asr.metrics import normalized_words
from dpe.errors import DPEError
from dpe.ingest.manifest import json_data, keys, string
from dpe.ingest.readers import bracket_turns, segment_turns
from dpe.models import Span

LABEL = re.compile(r"[A-Z][A-Z0-9_]{0,31}")
PREFIX = re.compile(r"^([A-Z][A-Z0-9_]{0,31})(\?)?:\s*")
VOICE = re.compile(r"^<v\s+([A-Z][A-Z0-9_]{0,31})(\?)?>", re.I)
TIME = re.compile(r"(?:(\d{2,}):)?([0-5]\d):([0-5]\d)[.,](\d{3})")


@dataclass
class Cue:
    label: str
    start: int
    end: int
    text: str
    uncertain: bool = False
    probability: float | None = None
    asset: int | None = None


def timestamp(raw):
    match = TIME.fullmatch(raw)
    if not match:
        raise DPEError("transcript timing: malformed cue timestamp")
    hours, minutes, seconds, fraction = (int(part or 0) for part in match.groups())
    return ((hours * 60 + minutes) * 60 + seconds) * 1000 + fraction


def captions(text, kind):
    text = text.lstrip("\ufeff")
    blocks = re.split(r"\n[ \t]*\n", text.strip())
    if kind == "webvtt":
        if not blocks or blocks[0].splitlines()[0].split(maxsplit=1)[0] != "WEBVTT":
            raise DPEError("transcript: expected WEBVTT header")
        blocks.pop(0)
    previous = None
    for number, block in enumerate(blocks, 1):
        lines = block.splitlines()
        if not lines or kind == "webvtt" and re.match(r"^(NOTE(?:\s|$)|STYLE$|REGION$)", lines[0]):
            continue
        if kind == "srt" and (not lines[0].strip().isdigit() or len(lines) < 3):
            raise DPEError(f"transcript cue {number}: missing SRT index")
        if "-->" not in lines[0]:
            lines.pop(0)
        timing = re.fullmatch(r"(\S+)\s+-->\s+(\S+)(?:\s+.*)?", lines[0]) if lines else None
        if not timing or len(lines) < 2:
            raise DPEError(f"transcript cue {number}: malformed cue")
        body = "\n".join(lines[1:]).strip()
        label = (VOICE.match(body) if kind == "webvtt" else None) or PREFIX.match(body)
        if label:
            previous = label[1]
            body = body[label.end():]
        elif kind != "srt" or previous is None:
            raise DPEError(f"transcript cue {number}: missing speaker label")
        body = html.unescape(re.sub(r"</?(?:v|c|b|i|u|ruby|rt|lang)(?:[ .][^>]*)?>", "", body))
        yield Cue(previous, timestamp(timing[1]), timestamp(timing[2]), body.strip(), bool(label and label[2]))


def integer(value, field, minimum=0):
    if type(value) is not int or value < minimum:
        raise DPEError(f"{field}: expected integer at least {minimum}")
    return value


def probability(value, field):
    if type(value) not in (int, float) or not 0 <= value <= 1:
        raise DPEError(f"{field}: expected probability from 0 to 1")


def json_cues(text, method=None):
    data = json_data(text.encode(), "transcript")
    keys(data, "transcript", "segments")
    if not isinstance(data["segments"], list):
        raise DPEError("transcript.segments: expected array")
    for number, segment in enumerate(data["segments"], 1):
        field = f"transcript.segments[{number}]"
        keys(segment, field, "start_ms end_ms speaker text", "confidence words asset clean_text unscorable")
        label = string(segment["speaker"], field + ".speaker")
        body = string(segment["text"], field + ".text")
        for key in ("clean_text", "unscorable"):
            if key in segment and method != "human":
                raise DPEError(f"{field}.{key}: allowed only for human transcripts")
        if "unscorable" in segment and type(segment["unscorable"]) is not bool:
            raise DPEError(f"{field}.unscorable: expected boolean")
        if "clean_text" in segment:
            clean = string(segment["clean_text"], field + ".clean_text")
            original = iter(normalized_words(body))
            for token in normalized_words(clean):
                if token not in original:
                    raise DPEError(f"{field}.clean_text: token {token!r} is out of order or absent from text")
        start = integer(segment["start_ms"], field + ".start_ms")
        end = integer(segment["end_ms"], field + ".end_ms")
        confidence = segment.get("confidence")
        if confidence is not None:
            probability(confidence, field + ".confidence")
        words = segment.get("words", [])
        if not isinstance(words, list):
            raise DPEError(f"{field}.words: expected array")
        for word in words:
            keys(word, field + ".words", "w", "start_ms end_ms p speaker")
            string(word["w"], field + ".words.w")
            for time in ("start_ms", "end_ms"):
                if word.get(time) is not None:
                    integer(word[time], field + ".words." + time)
            if word.get("p") is not None:
                probability(word["p"], field + ".words.p")
        yield Cue(label.removesuffix("?"), start, end, body, label.endswith("?"), confidence, segment.get("asset"))


def read_turns(text, kind, speakers, method, *, end_ms=None, unlabeled=False, asset_for=None):
    if kind == "bracket":
        return text, bracket_turns(text, speakers, method, "transcript", unlabeled=unlabeled, end_ms=end_ms)
    raw = json_cues(text, method) if kind == "dpe_json" else captions(text, kind)
    joined = []
    for index, cue in enumerate(raw, 1):
        if asset_for is not None:
            cue.asset = asset_for(cue.start, cue.end)
        if cue.label not in speakers:
            raise DPEError(f"transcript cue {index}: unmapped speaker")
        if not cue.text or cue.end <= cue.start or joined and cue.start < joined[-1].start:
            raise DPEError(f"transcript cue {index}: empty text or invalid cue interval")
        if joined and joined[-1].label == cue.label and joined[-1].asset == cue.asset:
            prior = joined[-1]
            prior.text += "\n" + cue.text
            prior.end = max(prior.end, cue.end)
            prior.uncertain |= cue.uncertain
            if cue.probability is not None:
                prior.probability = min(prior.probability, cue.probability) if prior.probability is not None else cue.probability
        else:
            joined.append(cue)
    turns = []
    pos = 0
    for cue in joined:
        confidence = "low" if unlabeled or cue.uncertain else {
            "human": "verified", "publisher": "verified", "asr": "high", "unknown": "unknown",
        }[method]
        end = pos + len(cue.text)
        turns.append(Span(pos, end, f"{cue.start}–{cue.end} ms", label=cue.label, confidence=confidence,
                          start_ms=cue.start, end_ms=cue.end, asr_confidence=cue.probability))
        pos = end + 1
    return "\n".join(cue.text for cue in joined), turns


def caption_segments(text, kind, speakers, method, limit, *, unlabeled=False):
    body, turns = read_turns(text, kind, speakers, method, unlabeled=unlabeled)
    return body, segment_turns(body, turns, limit)
