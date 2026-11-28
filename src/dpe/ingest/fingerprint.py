"""MinHash with 128 deterministic XOR permutations of hashed word shingles."""

import hashlib
import json
import re
from collections import deque
from zlib import crc32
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
ANCHOR_MIN_SHARED = 3
ANCHOR_MIN_SPAN = 301 - 128


def signature(text):
    return _fingerprint(text, 5, 128)[0]


def signature3(text):
    sketch, count = _fingerprint(text, 3, 256)
    if not sketch:
        return None, count
    positions = passage_positions(text)
    return json.dumps({"sketch": json.loads(sketch), "anchors": sorted(positions), "positions": positions},
                      separators=(",", ":")), count


def passage_positions(text):
    """Winnow 128-word rolling hashes over 64 successive positions."""
    block, span = 128, 64
    mask = (1 << 64) - 1
    base = 1000003
    outgoing = pow(base, block, 1 << 64)
    words = deque()
    minima = deque()
    anchors = {}
    rolling = 0
    for i, word in enumerate(re.finditer(r"\w+", text.casefold())):
        token = crc32(word.group().encode())
        words.append(token)
        rolling = (rolling * base + token) & mask
        if len(words) > block:
            rolling = (rolling - outgoing * words.popleft()) & mask
        if len(words) < block:
            continue
        while minima and minima[-1][1] >= rolling:
            minima.pop()
        minima.append((i, rolling))
        if minima[0][0] <= i - span:
            minima.popleft()
        if i >= block + span - 2:
            position, anchor = minima[0]
            anchors.setdefault(anchor, position)
    return anchors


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
    data = json.loads(signature)
    return data["sketch"] if isinstance(data, dict) else data


@lru_cache(maxsize=1024)
def anchor_set(signature):
    if not signature:
        return frozenset()
    data = json.loads(signature)
    return frozenset(data.get("anchors", ())) if isinstance(data, dict) else frozenset()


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


def holdout_overlap(left, nleft, right, nright, boilerplate=lambda anchor: False):
    j, c1, c2 = scores(left, nleft, right, nright)
    if j >= HOLDOUT_JACCARD:
        return "minhash3-jaccard"
    if max(c1, c2) >= HOLDOUT_CONTAINMENT:
        return "containment (minhash3)"
    shared = anchor_set(left) & anchor_set(right)
    if len(shared) >= ANCHOR_MIN_SHARED:
        positions = json.loads(left).get("positions", {})
        offsets = [positions[str(a)] for a in shared if str(a) in positions and not boilerplate(a)]
        if len(offsets) >= ANCHOR_MIN_SHARED and max(offsets) - min(offsets) >= ANCHOR_MIN_SPAN:
            return f"containment (passage anchors: {len(offsets)} shared)"
    return None
