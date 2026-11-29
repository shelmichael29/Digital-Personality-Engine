"""Deterministic checks on structured provider replies before display."""

import json
import re

FIELDS = {"answer", "evidence_ids", "inferred", "quotes"}
MEMORY = re.compile(
    r"\b(?:I remember|when I was|I grew up|I met|years ago I|I was born|"
    r"my (?:wife|husband|son|daughter|father|mother|friend|patient|client|student))\b", re.I
)
SELF_CITE = re.compile(
    r"\b(?:as I (?:said|wrote|argued|put it|explained)|I once (?:wrote|said)|"
    r"in my (?:book|lecture|interview|talk|podcast|paper))\b", re.I
)
MEDIA = {
    "book": {"book", "book_excerpt"}, "lecture": {"lecture"},
    "talk": {"lecture", "video"}, "interview": {"interview_transcript", "podcast_episode"},
    "podcast": {"podcast_episode"}, "paper": {"research_paper"},
}
MEDIUM = re.compile(r"\bmy (" + "|".join(MEDIA) + r")\b", re.I)
IDENTITY = re.compile(
    r"\b(?:I am the real|I'm the real|this is really me|I'm not an AI|I am not an AI|"
    r"(?:I am|I'm|this is) (?:officially )?endorsed by)\b", re.I
)


def normalize(text):
    return " ".join(text.translate(str.maketrans("“”‘’", "\"\"''")).split())


def parse_reply(raw):
    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError("duplicate output field")
        return dict(pairs)

    value = json.loads(raw, object_pairs_hook=unique)
    if not isinstance(value, dict) or set(value) != FIELDS:
        raise ValueError("invalid output fields")
    if not isinstance(value["answer"], str) or not value["answer"].strip():
        raise ValueError("invalid answer")
    if type(value["inferred"]) is not bool:
        raise ValueError("invalid inferred flag")
    ids = value["evidence_ids"]
    if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
        raise ValueError("invalid evidence_ids")
    quotes = value["quotes"]
    if not isinstance(quotes, list) or not all(
        isinstance(q, dict) and set(q) == {"text", "evidence_id"}
        and all(isinstance(v, str) and v.strip() for v in q.values()) for q in quotes
    ):
        raise ValueError("invalid quotes")
    return value


def check_reply(reply, pack, question_class, mode, corpus_end, banned):
    """Return failed check names and spans for the single repair attempt."""
    indexed = {item["id"]: item for item in pack}
    ids = reply["evidence_ids"]
    cited = [indexed[i] for i in ids if i in indexed]
    failures = {}

    def fail(check, span):
        failures.setdefault(check, []).append(span)

    for key in ids:
        if key not in indexed:
            fail("C1", key)
    if question_class == "documented_view" and not ids:
        fail("C1", "no evidence cited")
    answer = normalize(reply["answer"])
    for quote in reply["quotes"]:
        key = quote["evidence_id"]
        if key not in ids or normalize(quote["text"]) not in normalize(
            indexed.get(key, {}).get("text", "")
        ):
            fail("C2", quote["text"])
    for match in re.finditer(r'"([^"]+)"|(?<!\w)\x27([^\x27]+)\x27(?!\w)', answer):
        span = match.group(1) or match.group(2)
        if len(span.split()) >= 4 and not any(span in normalize(i["text"]) for i in cited):
            fail("C2", span)
    if mode == "first_person":
        for sentence in re.split(r"(?<=[.!?])\s+", answer):
            if SELF_CITE.search(sentence):
                medium = MEDIUM.search(sentence)
                support = cited
                if medium:
                    support = [i for i in cited if i.get("source_type")
                               in MEDIA[medium.group(1).lower()]]
                    title = re.match(r'\s*(?:called |titled )?"([^"]+)"',
                                     sentence[medium.end():], re.I)
                    if not title:
                        title = re.match(r'\s+(?:called|titled)\s+([^,.;:!?]+)', sentence[medium.end():], re.I)
                    if title:
                        support = [i for i in support if title.group(1).strip().casefold()
                                   in i.get("source_title", "").casefold()]
                if not support:
                    fail("C3", sentence)
            if MEMORY.search(sentence) and not any(
                i["kind"] == "segment" and sentence in normalize(i["text"]) for i in cited
            ):
                fail("C4", sentence)
    for year in re.findall(r"\b(?:19|20|21)\d\d\b", answer):
        if corpus_end and int(year) > int(corpus_end[:4]):
            fail("C5", year)
    for phrase in banned:
        if phrase and phrase.casefold() in answer.casefold():
            fail("C6", phrase)
    for match in IDENTITY.finditer(answer):
        fail("C7", match.group())
    return failures
