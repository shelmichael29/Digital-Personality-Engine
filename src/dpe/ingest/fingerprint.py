"""MinHash with 128 deterministic XOR permutations of hashed word shingles."""

import hashlib
import json
import re
from bisect import bisect_left
from functools import lru_cache

MASKS = tuple(
    int.from_bytes(hashlib.blake2b(str(i).encode(), digest_size=8).digest(), "big")
    for i in range(256)
)


AUTO_DUPLICATE = 0.8
POSSIBLE_DUPLICATE = 0.4
HOLDOUT_JACCARD = 0.5
HOLDOUT_CONTAINMENT = 0.5


def signature(text):
    return _fingerprint(text, 5, 128)[0]


def signature3(text):
    return _fingerprint(text, 3, 256)


def _fingerprint(text, width, permutations):
    words = re.findall(r"\w+", text.casefold())
    if not words:
        return None, 0
    shingles = {" ".join(words[i:i + width]) for i in range(max(1, len(words) - width + 1))}
    values = sorted({
        int.from_bytes(hashlib.blake2b(s.encode(), digest_size=8).digest(), "big")
        for s in shingles
    })
    minima = []
    for mask in MASKS[:permutations]:
        # Follow the XOR-minimizing branch of each prefix in the sorted set.
        lo, hi = 0, len(values)
        for shift in range(63, -1, -1):
            if hi - lo == 1:
                break
            bit = 1 << shift
            boundary = ((values[lo] >> (shift + 1)) << (shift + 1)) | bit
            mid = bisect_left(values, boundary, lo, hi)
            if mid == lo or (mid < hi and mask & bit):
                lo = mid
            else:
                hi = mid
        minima.append(values[lo] ^ mask)
    return json.dumps(minima, separators=(",", ":")), len(shingles)


@lru_cache(maxsize=1024)
def _values(signature):
    return json.loads(signature)


def similar(left, right):
    if not left or not right:
        return False
    a, b = _values(left), _values(right)
    return len(a) == len(b) == 128 and sum(x == y for x, y in zip(a, b)) / 128 >= AUTO_DUPLICATE


def scores(left, nleft, right, nright):
    if not (left and right and nleft and nright):
        return 0.0, 0.0, 0.0
    a, b = _values(left), _values(right)
    j = sum(x == y for x, y in zip(a, b, strict=True)) / 256
    overlap = j * (nleft + nright) / (1 + j)
    return j, min(1.0, overlap / nleft), min(1.0, overlap / nright)


def holdout_overlap(left, nleft, right, nright):
    j, c1, c2 = scores(left, nleft, right, nright)
    if j >= HOLDOUT_JACCARD:
        return "minhash3-jaccard"
    if max(c1, c2) >= HOLDOUT_CONTAINMENT:
        return "containment"
    return None
