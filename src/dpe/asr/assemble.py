"""Convert anonymous engine words into recording-local transcript segments."""

from collections import Counter
from statistics import mean


def assemble(result, *, offset_ms=0, asset=None, first_label=1):
    labels, output, reasons = {}, [], []

    def local(speaker):
        key = speaker or "__unassigned__"
        if key not in labels:
            labels[key] = f"UNKNOWN_{first_label + len(labels)}"
        return labels[key]

    for segment in result.segments:
        # Register labels in word order, independent of majority voting.
        for word in segment.words:
            if word.speaker:
                local(word.speaker)
        counts = Counter(word.speaker for word in segment.words if word.speaker)
        majority = counts.most_common(1)[0][0] if counts else None
        timed = [word for word in segment.words if word.start_ms is not None and word.end_ms is not None]
        timed_counts = Counter(word.speaker or majority for word in timed)
        mixed = bool(timed and max(timed_counts.values(), default=0) / len(timed) < .8)
        groups = []
        for word in segment.words:
            speaker = word.speaker or majority
            if mixed and groups and groups[-1][0] == speaker:
                groups[-1][1].append(word)
            elif mixed:
                groups.append((speaker, [word]))
        if not mixed:
            groups = [(majority, segment.words)]
        for index, (speaker, words) in enumerate(groups):
            start = segment.start_ms if index == 0 else next(
                (word.start_ms for word in words if word.start_ms is not None), segment.start_ms)
            end = segment.end_ms if index == len(groups) - 1 else next(
                (word.start_ms for word in groups[index + 1][1] if word.start_ms is not None), segment.end_ms)
            no_speaker = not counts
            uncertain = no_speaker or mixed and (end - start < 1000 or len({w.speaker or majority for w in words}) > 1)
            label = local(speaker)
            probabilities = [word.p for word in words if word.p is not None]
            row = dict(start_ms=start + offset_ms, end_ms=end + offset_ms,
                       text=" ".join(word.text for word in words) if mixed else segment.text,
                       speaker=label + ("?" if uncertain else ""),
                       words=[dict(w=w.text, start_ms=None if w.start_ms is None else w.start_ms + offset_ms,
                                   end_ms=None if w.end_ms is None else w.end_ms + offset_ms,
                                   p=w.p, speaker=local(w.speaker or majority)) for w in words])
            if probabilities:
                row["confidence"] = mean(probabilities)
            if asset is not None:
                row["asset"] = asset
            output.append(row)
            if uncertain:
                reasons.append(dict(start_ms=row["start_ms"], end_ms=row["end_ms"], label=label,
                                    reason="no_speaker" if no_speaker else "diarization_uncertain"))
    return {"segments": output}, list(labels.values()), reasons
