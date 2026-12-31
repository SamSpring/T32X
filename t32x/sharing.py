import hashlib
import json

from .guard import PREFIX, require


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def plain(text):
    require(
        isinstance(text, str)
        and text.strip()
        and "\0" not in text
        and len(text.encode()) <= 65536
        and not text.lstrip().startswith(PREFIX),
        "Enter a plain text message of up to 64 KB.",
    )
    return text
