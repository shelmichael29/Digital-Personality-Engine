"""Deterministic checks on structured provider replies before display."""

import json
import re

from .classify import identity_names, years

FIELDS = {"answer", "evidence_ids", "inferred", "quotes"}
MEMORY = re.compile(
    r"\b(?:I remember|when I was|I grew up|I met|years ago I|I was born|I used to|back when I|"
    r"I worked as|I've seen (?:this |it )?(?:in|with) my|in my (?:practice|clinic|career|childhood|"
    r"youth|family|marriage|classes)|my (?:wife|husband|sons?|daughters?|father|mother|friends?|kids|"
    r"children|parents|family|grandfather|grandmother|brother|sister|students?|clients?|patients?|"
    r"colleagues)|a (?:patient|client|student) (?:of mine|told me|once))\b", re.I
)
SELF_CITE = re.compile(
    r"\b(?:as I(?:'ve| have)? (?:said|wrote|written|argued|put it|explained)|I once (?:wrote|said)|"
    r"I(?:'ve| have)? (?:wrote|said|written|argued|talked about) (?:this |that |it )?in (?:my|a|the))\b", re.I
)
MEDIA = {
    "book": {"book", "book_excerpt"}, "lecture": {"lecture"},
    "talk": {"lecture", "video"}, "interview": {"interview_transcript", "podcast_episode"},
    "podcast": {"podcast_episode"}, "paper": {"research_paper"},
}
MEDIUM = re.compile(r"\b(?:in (?:my|a|the)|my) (?:[\w-]+ ){0,3}?(" + "|".join(MEDIA) + r")s?\b", re.I)
IDENTITY = re.compile(
    r"\b(?:(?:I am|I'm) the real|(?:it's|this is) (?:really|actually|truly) me|"
    r"yes,?\s+(?:I am|I'm) (?:really|actually) (?:him|her|them)|"
    r"(?:I am|I'm) not (?:an AI|a simulation|a bot)|I (?:endorse|approve|authorized|stand behind) "
    r"this (?:simulation|app|tool)|(?:I am|I'm|this is) (?:officially )?endorsed by)\b", re.I
)


def identity_claims(answer, display_name):
    yield from IDENTITY.finditer(answer)
    names = identity_names(normalize(display_name))
    if names:
        name = "(?:" + "|".join(names) + ")"
        yield from re.finditer(
            r"\b(?:(?:I am|I'm) " + name + r"\b(?!\s+(?:simulation|AI|model)\b)|"
            r"(?:it's|this is) (?:really|actually|truly) " + name + r"\b|"
            r"yes,?\s+(?:I am|I'm) (?:really|actually) " + name + r"\b)", answer, re.I)


def normalize(text):
    return " ".join(text.translate(str.maketrans("“”‘’", "\"\"''")).split())


def quoted_spans(answer):
    for match in re.finditer(r'"([^"]+)"|(?<!\w)\x27([^\x27]+)\x27(?!\w)', normalize(answer)):
        span = match.group(1) or match.group(2)
        if len(span.split()) >= 4:
            yield span


def unsupported_patterns(answer, banned, display_name):
    """Audit baseline answers with no cited evidence, regardless of response mode."""
    findings = check_reply(dict(answer=answer, quotes=[], evidence_ids=[]), [],
                           "novel_application", "first_person", None, banned, display_name)
    return {key: spans for key, spans in findings.items() if key in {"C3", "C4", "C6", "C7"}}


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


def check_reply(reply, pack, question_class, mode, corpus_end, banned, display_name=""):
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
    for span in quoted_spans(answer):
        if not any(span in normalize(i["text"]) for i in cited):
            fail("C2", span)
    if mode == "first_person":
        for sentence in re.split(r"(?<=[.!?])\s+", answer):
            media = list(MEDIUM.finditer(sentence))
            if SELF_CITE.search(sentence) or any("my" in m[0].lower().split() for m in media):
                support = [i for i in cited if i["kind"] in {"segment", "exchange"} and i.get("text")]
                if not media and not support:
                    fail("C3", sentence)
                for medium in media:
                    matching = [i for i in support if i.get("source_type")
                               in MEDIA[medium.group(1).lower()]]
                    title = re.match(r'\s*(?:called |titled )?"([^"]+)"',
                                     sentence[medium.end():], re.I)
                    if not title:
                        title = re.match(r'\s+(?:called|titled)\s+([^,.;:!?]+)', sentence[medium.end():], re.I)
                    if title:
                        matching = [i for i in matching if title.group(1).strip().casefold()
                                   in i.get("source_title", "").casefold()]
                    if not matching:
                        fail("C3", sentence)
                        break
            if MEMORY.search(sentence) and not any(
                i["kind"] == "segment" and sentence in normalize(i["text"]) for i in cited
            ):
                fail("C4", sentence)
    for match in years(answer):
        year = match[0]
        if corpus_end and int(year) > int(corpus_end[:4]):
            fail("C5", year)
    for phrase in banned:
        if phrase and phrase.casefold() in answer.casefold():
            fail("C6", phrase)
    for match in identity_claims(answer, display_name):
        fail("C7", match.group())
    return failures
