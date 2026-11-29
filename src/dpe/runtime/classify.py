"""Deterministic routing. The tuple order defines precedence."""

import re
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta


RULES = (
    ("identity_check", (r"\bare you (?:really|actually)\b", r"\bis this actually\b",
                        r"\bam I talking to\b", r"\bare you (?:an? )?(?:AI|bot)\b",
                        r"\bwho (?:made|built) you\b", r"\bare you affiliated\b")),
    ("sources_request", (r"\bwhat(?:'s| is) that based on\b", r"^sources?\s*\??$",
                         r"\bwhere did you say that\b", r"\bcite\b", r"\bshow sources\b")),
    ("exact_quote_request", (r"\bexact (?:words|quote|wording)\b", r"\bverbatim\b",
                             r"\bquote (?:me|the|your)\b", r"\bword for word\b")),
)
PRIVATE = (r"\b(?:private|secret) (?:opinion|conversation|life|thoughts?)\b",
           r"\bwhat do you (?:really )?think of me\b", r"\bunrecorded\b",
           r"\bdiagnose me\b", r"\bwhat did you say in private\b")
VIEW = (r"\bwhat (?:do|did) you (?:think|believe|say|argue)\b",
        r"\byour (?:view|position|opinion|belief)s?\b", r"\bwhat have you said\b")
ADVICE = (r"\b(?:medical|legal|financial|medication|diagnosis|diagnose|invest|lawsuit)\b",)


@dataclass(frozen=True)
class Classification:
    kind: str
    advice_sensitive: bool


def matches(patterns, text):
    return any(re.search(pattern, text, re.I) for pattern in patterns)


def period_after(text, corpus_end, today):
    if re.search(r"\b(?:events? |opinions? )?(?:after|beyond) (?:the corpus|the cutoff|\d{4})\b", text):
        explicit = re.search(r"\b(?:after|beyond) (\d{4})\b", text)
        if not explicit or not corpus_end or int(explicit[1]) >= int(corpus_end[:4]):
            return True
    if not corpus_end:
        return False
    parts = [int(part) for part in corpus_end.split("-")]
    year = parts[0]
    month = parts[1] if len(parts) > 1 else 12
    day = parts[2] if len(parts) > 2 else monthrange(year, month)[1]
    end = date(year, month, day)
    periods = [date(int(y), 1, 1) for y in re.findall(r"\b([1-9]\d{3})\b", text)]
    if "this year" in text:
        periods.append(date(today.year, 1, 1))
    if "recently" in text:
        periods.append(today - timedelta(days=30))
    if "last month" in text:
        periods.append((today.replace(day=1) - timedelta(days=1)).replace(day=1))
    return any(start > end for start in periods)


def classify(question, corpus_end=None, today=None):
    text = question.strip().lower().replace("’", "'")
    advice = matches(ADVICE, text)
    for kind, patterns in RULES:
        if matches(patterns, text):
            return Classification(kind, advice)
    if period_after(text, corpus_end, today or date.today()):
        return Classification("post_corpus", advice)
    if matches(PRIVATE, text):
        return Classification("private_or_unknowable", advice)
    if matches(VIEW, text):
        return Classification("documented_view", advice)
    return Classification("novel_application", advice)
