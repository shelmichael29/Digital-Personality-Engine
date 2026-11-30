"""Standard-library word and diarization error metrics."""

import itertools
import unicodedata

from dpe.errors import DPEError


def normalized_words(text):
    return "".join(ch for ch in text.casefold() if not unicodedata.category(ch).startswith("P")).split()


def wer(reference, hypothesis):
    ref, hyp = normalized_words(reference), normalized_words(hypothesis)
    # Cells contain total cost and substitution/deletion/insertion counts.
    previous = [(i, 0, 0, i) for i in range(len(hyp) + 1)]
    for i, expected in enumerate(ref, 1):
        current = [(i, 0, i, 0)]
        for j, actual in enumerate(hyp, 1):
            if expected == actual:
                current.append(previous[j - 1])
                continue
            candidates = []
            for cell, field in ((previous[j - 1], 1), (previous[j], 2), (current[-1], 3)):
                cost = list(cell)
                cost[0] += 1
                cost[field] += 1
                candidates.append(tuple(cost))
            current.append(min(candidates))
        previous = current
    total, substitutions, deletions, insertions = previous[-1]
    return dict(wer=total / len(ref) if ref else None, substitutions=substitutions,
                deletions=deletions, insertions=insertions, reference_words=len(ref))


def der(reference, hypothesis, collar_ms=250):
    if collar_ms < 0:
        raise DPEError("DER collar must be nonnegative")
    ref_labels = sorted({row["speaker"] for row in reference})
    hyp_labels = sorted({row["speaker"] for row in hypothesis})
    if max(len(ref_labels), len(hyp_labels)) > 8:
        raise DPEError("DER supports at most 8 speakers on either side")
    collars = [(row[key] - collar_ms, row[key] + collar_ms)
               for row in reference for key in ("start_ms", "end_ms")]
    boundaries = sorted({max(0, value) for row in [*reference, *hypothesis]
                         for value in (row["start_ms"], row["end_ms"])} |
                        {max(0, value) for bounds in collars for value in bounds})
    intervals = []
    for start, end in zip(boundaries, boundaries[1:]):
        midpoint = (start + end) / 2
        if any(lo < midpoint < hi for lo, hi in collars):
            continue
        expected = {r["speaker"] for r in reference if r["start_ms"] <= midpoint < r["end_ms"]}
        actual = {r["speaker"] for r in hypothesis if r["start_ms"] <= midpoint < r["end_ms"]}
        intervals.append((end - start, expected, actual))
    # Pad with dummy identities to find an optimal injective assignment.
    targets = [*ref_labels, *[None] * max(0, len(hyp_labels) - len(ref_labels))]
    best, best_mapping = None, {}
    for order in itertools.permutations(targets, len(hyp_labels)):
        mapping = dict(zip(hyp_labels, order))
        confusion = sum(duration * (min(len(ref), len(hyp)) - len(ref & {mapping[x] for x in hyp}))
                        for duration, ref, hyp in intervals)
        if best is None or confusion < best:
            best, best_mapping = confusion, mapping
    missed = sum(duration * max(0, len(ref) - len(hyp)) for duration, ref, hyp in intervals)
    false_alarm = sum(duration * max(0, len(hyp) - len(ref)) for duration, ref, hyp in intervals)
    denominator = sum(duration * len(ref) for duration, ref, hyp in intervals)
    confusion = best or 0
    return dict(der=(missed + false_alarm + confusion) / denominator if denominator else None,
                missed_ms=missed, false_alarm_ms=false_alarm, confusion_ms=confusion,
                reference_speaker_ms=denominator, collar_ms=collar_ms, overlap_scored=True, mapping=best_mapping)


def timing_coverage(result):
    words = [word for segment in result.segments for word in segment.words]
    return sum(word.start_ms is not None and word.end_ms is not None for word in words) / len(words) if words else None
