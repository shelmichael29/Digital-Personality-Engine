"""Batch catalog format from intake specification v1.1."""

from collections import Counter
from collections.abc import Sequence


CATALOG_COLUMNS = (
    "source_key",
    "title",
    "publisher",
    "url",
    "alt_urls",
    "date_value",
    "recording_date",
    "source_type",
    "duration_min",
    "word_count",
    "subject_word_share",
    "speakers_count",
    "transcript_method",
    "asr_tool",
    "completeness",
    "has_timestamps",
    "uncertain_turns",
    "topics",
    "obtained_on",
    "obtained_from",
    "rights_terms_seen",
    "sha256",
    "notes",
)


def catalog_header_errors(columns: Sequence[str]) -> list[str]:
    """Describe each header problem independently of column order."""
    counts = Counter(columns)
    expected = set(CATALOG_COLUMNS)
    errors = [f"missing column {name}" for name in CATALOG_COLUMNS if name not in counts]
    errors.extend(f"unexpected column {name!r}" for name in sorted(counts.keys() - expected))
    errors.extend(f"duplicate column {name!r}" for name, count in counts.items() if count > 1)
    return errors
