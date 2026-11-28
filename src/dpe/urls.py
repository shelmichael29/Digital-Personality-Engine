"""Normalize source URLs without contacting their hosts."""

from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


def normalize_url(url: str) -> str:
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if scheme not in {"http", "https"} or not host:
        raise ValueError("url must be an absolute HTTP or HTTPS URL")
    if parts.username is not None or parts.password is not None:
        raise ValueError("url must not contain credentials")

    port = parts.port
    authority = f"[{host}]" if ":" in host else host
    if port is not None:
        authority = f"{authority}:{port}"

    query = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if not key.lower().startswith("utm_")
    ]
    path = parts.path.strip("/").split("/")
    video_id = None
    if host in {"youtu.be", "www.youtu.be"} and len(path) == 1:
        video_id = path[0]
    elif host in {"youtube.com", "www.youtube.com", "m.youtube.com"}:
        if path == ["watch"]:
            video_id = next((value for key, value in query if key == "v"), None)
        elif len(path) == 2 and path[0] == "shorts":
            video_id = path[1]
    if video_id and port in {None, 443 if scheme == "https" else 80}:
        return "https://www.youtube.com/watch?" + urlencode({"v": video_id})
    return urlunsplit((scheme, authority, parts.path, urlencode(query), ""))
