"""Deterministic routing. The tuple order defines precedence."""

import re
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta


RULES = (
    ("identity_check", (r"\bis this actually\b",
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
ADVICE = (r"\b(?:medical|legal|financial|medication|diagnosis|diagnose|invest|lawsuit|doctor|"
          r"prescription|antidepressants?|dose|dosage|therapy|therapist|symptoms|sue|lawyer|"
          r"attorney|contract|custody|divorce|taxes|stocks|crypto|mortgage|loan|debt|retirement)\b",)
YEAR = re.compile(r"\b(?:19|20)\d{2}(?!\w|\s*(?:%|(?:dollars?|euros?|pounds?|k|percent|meters?|"
                  r"m|km|miles?|calories|kcal|people|words?|pages?|hours?|minutes?|steps?|reps?)\b))", re.I)


def years(text):
    return [m for m in YEAR.finditer(text) if not text[:m.start()].rstrip().endswith(("$", "€", "£"))]


def identity_names(display_name):
    parts = display_name.split()
    return [re.escape(name) for name in dict.fromkeys(
        [display_name, f"{parts[0]} {parts[-1]}", parts[-1]] if len(parts) > 1 else parts
    )]


@dataclass(frozen=True)
class Classification:
    kind: str
    advice_sensitive: bool


def matches(patterns, text):
    return any(re.search(pattern, text, re.I) for pattern in patterns)


def period_after(text, corpus_end, today):
    if re.search(r"\b(?:after|beyond) (?:the corpus|the cutoff)\b", text):
        return True
    dates = years(text)
    if any(re.search(r"\b(?:after|beyond)\s+$", text[:m.start()])
           and (not corpus_end or int(m[0]) >= int(corpus_end[:4])) for m in dates):
        return True
    if not corpus_end:
        return False
    parts = [int(part) for part in corpus_end.split("-")]
    year = parts[0]
    month = parts[1] if len(parts) > 1 else 12
    day = parts[2] if len(parts) > 2 else monthrange(year, month)[1]
    end = date(year, month, day)
    periods = [date(int(m[0]), 1, 1) for m in dates]
    if "this year" in text:
        periods.append(date(today.year, 1, 1))
    if "recently" in text:
        periods.append(today - timedelta(days=30))
    if "last month" in text:
        periods.append((today.replace(day=1) - timedelta(days=1)).replace(day=1))
    return any(start > end for start in periods)


def classify(question, corpus_end=None, today=None, display_name=""):
    text = question.strip().lower().replace("’", "'")
    advice = matches(ADVICE, text)
    targets = ["him", "her", "them", "the real", "a real person", "human", "an ai", "a bot",
               *identity_names(display_name)]
    if re.search(r"\bare you (?:really|actually)\s+(?:\w+\s+){0,3}(?:" + "|".join(targets) + r")\b", text, re.I):
        return Classification("identity_check", advice)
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
