"""Item-paired statistics for ordinal human ratings."""

from collections import Counter
from random import Random
from statistics import fmean


def agreement(pairs):
    pairs = list(pairs)
    n = len(pairs)
    if not n:
        return dict(n=0, exact_percent=None, kappa=None, weighted_kappa=None,
                    reason="undefined: no paired ratings")
    left = Counter(a for a, b in pairs)
    right = Counter(b for a, b in pairs)
    exact = sum(a == b for a, b in pairs)
    result = dict(n=n, exact_percent=100 * exact / n)
    for key, distance in (("kappa", lambda a, b: int(a != b)),
                          ("weighted_kappa", lambda a, b: (a - b) ** 2)):
        observed = sum(distance(a, b) for a, b in pairs)
        expected = sum(distance(a, b) * left[a] * right[b] for a in left for b in right) / n
        result[key] = 1 - observed / expected if expected else None
        if not expected:
            result["reason"] = "undefined: no variance in paired ratings"
    return result


def paired_interval(differences, seed):
    values = tuple(differences)
    if not values:
        return dict(n=0, mean=None, lower=None, upper=None)
    rng = Random(seed)
    means = sorted(fmean(rng.choices(values, k=len(values))) for _ in range(10000))

    def percentile(p):
        index = p * (len(means) - 1)
        low = int(index)
        return means[low] + (index - low) * (means[low + 1] - means[low])

    return dict(n=len(values), mean=fmean(values), lower=percentile(.025), upper=percentile(.975))


def disagreement(left, right, dimensions):
    gaps = {name: abs(left[name] - right[name]) for name in dimensions}
    return max(gaps.values()) == 2 or sum(gap == 1 for gap in gaps.values()) >= 2
