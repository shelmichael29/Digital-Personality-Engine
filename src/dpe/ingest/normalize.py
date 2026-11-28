import hashlib
import re
import unicodedata

from dpe.errors import DPEError


def digest(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode()).hexdigest()


def read_bytes(path):
    try:
        return path.read_bytes()
    except OSError as exc:
        raise DPEError(f"{path.name}: {exc.strerror}") from exc


def decode(data, name):
    try:
        return data.decode("utf8").removeprefix("\ufeff")
    except UnicodeDecodeError as exc:
        raise DPEError(f"{name}: invalid UTF-8 at byte {exc.start}") from exc


def normalize(text):
    text = unicodedata.normalize("NFC", text.replace("\r\n", "\n").replace("\r", "\n"))
    return re.sub(r"\n{4,}", "\n\n\n", "\n".join(line.rstrip() for line in text.split("\n")))
