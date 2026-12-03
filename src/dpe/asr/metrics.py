"""Standard-library word and diarization error metrics."""

import itertools
import unicodedata
from difflib import SequenceMatcher

from dpe.errors import DPEError


def normalized_words(text):
    categories = ((character, unicodedata.category(character)) for character in text.casefold())
    return "".join(" " if category == "Pd" else character
                   for character, category in categories if category == "Pd" or not category.startswith("P")).split()


def wer(reference, hypothesis):
    return _wer(normalized_words(reference), normalized_words(hypothesis))


def _wer(ref, hyp, ignored=(), *, track_excluded=False):
    # Minimize edit distance before discounting timed insertions. Keep the former
    # S/D/I tie order, then prefer more compound matches and excluded insertions.
    def edit(cell, operation, *, ignore=False):
        cost, substitutions, deletions, insertions, compounds, excluded = cell
        return (cost + 1, substitutions + (operation == "S"), deletions + (operation == "D"),
                insertions + (operation == "I"), compounds, excluded - ignore)

    def compound(cell):
        return (*cell[:4], cell[4] - 1, cell[5])

    initial = [(0, 0, 0, 0, 0, 0)]
    for j in range(len(hyp)):
        initial.append(edit(initial[-1], "I", ignore=j in ignored))
    previous, two_back = initial, None
    for i, expected in enumerate(ref, 1):
        current = [(i, 0, i, 0, 0, 0)]
        for j, actual in enumerate(hyp, 1):
            diagonal = previous[j - 1]
            matched = diagonal if expected == actual else edit(diagonal, "S")
            candidates = [matched, edit(previous[j], "D"), edit(current[-1], "I", ignore=j - 1 in ignored)]
            if i >= 2 and ref[i - 2] + expected == actual:
                candidates.append(compound(two_back[j - 1]))
            if j >= 2 and expected == hyp[j - 2] + actual:
                candidates.append(compound(previous[j - 2]))
            current.append(min(candidates))
        two_back, previous = previous, current
    total, substitutions, deletions, insertions, compounds, excluded = previous[-1]
    score = dict(wer=(total + excluded) / len(ref) if ref else None, substitutions=substitutions,
                deletions=deletions, insertions=insertions + excluded, reference_words=len(ref),
                compound_matches=-compounds)
    if track_excluded:
        score["excluded_insertions"] = -excluded
    return score


def _hypothesis_words(rows, excluded):
    tokens, ignored = [], set()
    for row in rows:
        words = normalized_words(row["text"])
        if excluded:
            segment_midpoint = (row["start_ms"] + row["end_ms"]) / 2
            midpoints = [segment_midpoint] * len(words)
            timed_tokens, timings = [], []
            for word in row.get("words", []):
                pieces = normalized_words(word["w"])
                start, end = word.get("start_ms"), word.get("end_ms")
                midpoint = (start + end) / 2 if start is not None and end is not None else segment_midpoint
                timed_tokens.extend(pieces)
                timings.extend([midpoint] * len(pieces))
            if words == timed_tokens:
                midpoints = timings
            elif timed_tokens:
                # The aligner can omit words. Preserve the transcript's tokens
                # and use segment time where a word has no corresponding timing.
                for i, j, size in SequenceMatcher(None, words, timed_tokens, autojunk=False).get_matching_blocks():
                    midpoints[i:i + size] = timings[j:j + size]
            ignored.update(len(tokens) + index for index, time in enumerate(midpoints)
                           if any(start <= time <= end for start, end in excluded))
        tokens.extend(words)
    return tokens, ignored


def recording_scores(reference, hypothesis, collar_ms):
    def words(rows, *, clean=False):
        return [word for row in rows for word in normalized_words(
            row.get("clean_text", row["text"]) if clean else row["text"])]

    excluded = [row for row in reference if row.get("unscorable")]
    scorable = [row for row in reference if not row.get("unscorable")]
    tokens, ignored = _hypothesis_words(hypothesis, [(row["start_ms"], row["end_ms"]) for row in excluded])
    verbatim = _wer(words(reference), tokens)

    def filtered(ref):
        score = _wer(ref, tokens, ignored, track_excluded=True)
        return dict(score, excluded_segments=len(excluded), excluded_reference_words=excluded_words)

    excluded_words = len(words(excluded))
    scorable_score = filtered(words(scorable)) if excluded else dict(
        verbatim, excluded_segments=0, excluded_reference_words=0, excluded_insertions=0)
    annotated = sum("clean_text" in row for row in scorable)
    clean_score = filtered(words(scorable, clean=True)) if annotated else dict(scorable_score)
    scores = der(reference, [dict(row, speaker=row["speaker"].removesuffix("?")) for row in hypothesis], collar_ms)
    denominator = scores["reference_speaker_ms"]
    scores["confusion_rate"] = scores["confusion_ms"] / denominator if denominator else None
    return dict(wer=verbatim, wer_scorable=scorable_score,
                wer_clean=dict(clean_score, annotated_segments=annotated), der=scores)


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
