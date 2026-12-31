from pathlib import Path
from uuid import UUID

from .guard import Hold, require
from .workspace import no_queue as no_queue

T3 = Path.home() / ".t3/userdata/statev2.sqlite"


CHANGED = "The conversation changed during inspection. Check it again after the reply."


def identifier(key):
    try:
        require(str(UUID(key)) == key, "Use the permanent Codex conversation ID.")
    except (ValueError, TypeError, AttributeError):
        raise Hold("Use the permanent Codex conversation ID.") from None
    return key


def same_root(a, b):
    """Allow volume-name case differences only when the actual folders agree."""
    try:
        left, right = Path(a), Path(b)
        return (
            left.is_absolute()
            and right.is_absolute()
            and str(left).casefold() == str(right).casefold()
            and left.is_dir()
            and right.is_dir()
            and left.resolve() == left
            and right.resolve() == right
            and left.samefile(right)
        )
    except (OSError, ValueError, TypeError, RuntimeError):
        return False


def pages(client, method, params):
    seen = set()
    params = dict(params)
    for _ in range(1000):
        result = client.call(method, params)
        yield from result["data"]
        cursor = result.get("nextCursor")
        if cursor is None:
            return
        require(cursor and cursor not in seen, "Repeated page in Codex history.")
        seen.add(cursor)
        params["cursor"] = cursor
    raise Hold("Too many pages to verify this conversation.")
