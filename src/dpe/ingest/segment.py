import re

from dpe.models import Span


def chunks(text, start, end, limit):
    """Prefer sentence breaks, then whitespace, then a character boundary."""
    while end-start > limit:
        window = text[start:start+limit+1]
        breaks = [m.start() for m in re.finditer(r'(?<=[.!?])\s+', window)]
        spaces = [m.start() for m in re.finditer(r'\s+', window) if m.start()]
        stop = start + (breaks or spaces or [limit])[-1]
        yield start, stop
        start = stop
        while start < end and text[start].isspace():
            start += 1
    if start < end:
        yield start, end


def paragraphs(text, media, limit):
    section = page = None
    number = 0
    pending = None
    start = end = None

    def flush():
        nonlocal start, pending, number
        if start is None:
            return
        number += 1
        locator = f"p. {page}" if page else (
            f"§ {section}, para {number}" if section else f"para {number}")
        for a, b in chunks(text, start, end, limit):
            if pending and b-pending.start <= limit:
                pending.end = b
            else:
                if pending:
                    yield pending
                pending = Span(a, b, locator, section=section, page=page)
        start = None

    for m in re.finditer(r"[^\n]+|\n", text):
        if m[0] == "\n":
            # A blank line terminates a paragraph.
            if m.start() and text[m.start()-1] == "\n":
                yield from flush()
            continue
        heading = re.fullmatch(r" {0,3}#{1,6}\s+(.+)", m[0]) if media == "markdown" else None
        marker = re.fullmatch(r"\s*<!-- page: (\d+) -->\s*", m[0])
        if heading or marker:
            yield from flush()
            if pending:
                yield pending
                pending = None
            if heading:
                section = heading[1].strip()
            else:
                page = int(marker[1])
            number = 0
        else:
            if start is None:
                start = m.start()
            end = m.end()
    yield from flush()
    if pending:
        yield pending
