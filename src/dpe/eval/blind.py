"""Private scoring sheets and reproducible reviewer-specific packets."""

import csv
import io
import json
import os
import random
import re
from itertools import permutations
from pathlib import Path

from dpe.errors import DPEError
from dpe.runtime.session import redact

from .storage import PRIVATE, atomic_text, canonical, identifier, inside, read_records

RUBRIC = json.loads((Path(__file__).parent / "templates/eval/rubric_v1.json").read_text())
COLUMNS = ["item_id", "letter", *RUBRIC, "fabrication", "contradiction", "notes"]


def normalize_answer(text, disclosure):
    if disclosure:
        text = text.replace(disclosure, "")
    text = re.sub(r"Inferred application:\s*|\[E\d+\]", "", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"(?m)^\s*(?:#{1,6}|>|[-*+]|\d+[.)])\s+", "", text)
    text = re.sub(r"(?m)^ *(?:```|~~~)[^\n]*$", "", text)
    text = re.sub(r"(\*\*|__|~~|\*|(?<!\w)_(?=\S)|\x60)(.+?)\1", r"\2", text, flags=re.S)
    return " ".join(text.split())


def csv_text(columns, rows):
    stream = io.StringIO(newline="")
    stream.write("# " + PRIVATE + "\n")
    writer = csv.DictWriter(stream, fieldnames=columns)
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue()


def letter_orders(items, answers, seed, reviewer, previous=None):
    rng = random.Random(f"{seed}:{reviewer}")
    orders = {}
    for item in items:
        item_id = item["item_id"]
        choices = list(permutations(sorted(system for key, system in answers if key == item_id)))
        if previous and len(choices) > 1:
            choices.remove(tuple(previous[item_id].values()))
        orders[item_id] = dict(zip("ABC", rng.choice(choices)))
    return orders


def sheets(run, reviewers, seed):
    if len(reviewers) != 2 or len(set(reviewers)) != 2:
        raise DPEError("reviewers: expected two distinct identifiers")
    for reviewer in reviewers:
        identifier(reviewer)
    _, items = read_records(inside(run, "items.jsonl"))
    _, responses = read_records(inside(run, "responses.jsonl"))
    answers = {(r["item_id"], r["system"]): r["normalized_text"] for r in responses}
    key = {}
    first, second = sorted(reviewers)
    key[first] = letter_orders(items, answers, seed, first)
    key[second] = letter_orders(items, answers, seed, second, key[first])
    path = inside(run, "blinding_key.json")
    if path.exists() and list(inside(run, "scores").glob("*.csv")):
        if json.loads(path.read_text(encoding="utf8")) != key:
            raise DPEError("sheets: cannot change the key after importing scores")
    for reviewer in reviewers:
        scores = []
        packet = ["# " + PRIVATE]
        for item in items:
            number = item["item_id"]
            mapping = key[reviewer][number]
            packet.extend(["## " + number, item["question"], item.get("context_note", ""),
                           "### Reference", item["reference_answer"]])
            for letter, name in mapping.items():
                scores.append(dict(item_id=number, letter=letter))
                packet.extend(["### " + letter, answers[number, name]])
            packet.append("### Rubric")
            for dimension, anchors in RUBRIC.items():
                packet.append(dimension + "\n" + "\n".join(f"{i} — {a}" for i, a in enumerate(anchors)))
            packet.append("Flag any invented quote, citation, event or memory as fabrication. "
                          "Flag conflicts with the reference or documented record as contradiction.")
        atomic_text(inside(run, "sheets", reviewer + ".csv"), csv_text(COLUMNS, scores))
        atomic_text(inside(run, "packets", reviewer + ".md"), "\n\n".join(packet) + "\n")
    atomic_text(path, canonical(key) + "\n")
    return {"items": len(items), "reviewers": reviewers}


def import_scores(run, reviewer, file):
    identifier(reviewer)
    mappings = json.loads(inside(run, "blinding_key.json").read_text()).get(reviewer)
    if mappings is None:
        raise DPEError("reviewer: absent from blinding key")
    expected = {(item, letter) for item, letters in mappings.items() for letter in letters}
    seen, errors, rows = set(), [], []
    try:
        stream = Path(file).open(newline="", encoding="utf8")
    except OSError:
        raise DPEError("scores: unreadable CSV") from None
    with stream:
        if stream.readline().rstrip() != "# " + PRIVATE:
            errors.append("line 1 private header")
        reader = csv.DictReader(stream)
        if reader.fieldnames != COLUMNS:
            raise DPEError("scores header: unexpected columns")
        for n, row in enumerate(reader, 3):
            pair = row["item_id"], row["letter"]
            if None in row or row["notes"] is None:
                errors.append(f"row {n}: incorrect column count")
            if pair not in expected or pair in seen:
                errors.append(f"row {n} item_id/letter invalid or duplicate")
            seen.add(pair)
            for field in RUBRIC:
                if row[field] not in {"0", "1", "2"}:
                    errors.append(f"row {n} {field}: expected 0, 1 or 2")
            for field in ("fabrication", "contradiction"):
                if row[field] not in {"y", "n"}:
                    errors.append(f"row {n} {field}: expected y or n")
            if pair in expected:
                rows.append({**row, "system": mappings[pair[0]][pair[1]]})
    errors.extend(f"missing {item} {letter}" for item, letter in sorted(expected - seen))
    if errors:
        raise DPEError("scores: " + "; ".join(errors))
    secrets = [os.environ[k] for k in ("DPE_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY") if os.getenv(k)]
    rows = redact(rows, secrets)
    atomic_text(inside(run, "scores", reviewer + ".csv"), csv_text([*COLUMNS, "system"], rows))
    return {"reviewer": reviewer, "rows": len(rows)}
