import re

from dpe.errors import DPEError


def expression(query, match):
    tokens = re.findall(r"[^\W_]+", query, flags=re.UNICODE)
    if not tokens:
        raise DPEError("search.query: expected at least one word")
    return (" OR " if match == "any" else " AND ").join(f'"{t}"' for t in tokens)
