"""Request size limits for state-changing calls (checked by the API middleware).

An optional feature that accepts larger pastes declares ``REQUEST_LIMITS`` in its
``extension`` module: a tuple of (path prefix, bytes) pairs.
"""
import re

# Pasted event JSON and AI answers are at most 512 KB of text; JSON escaping can grow it
# a few times.
PASTE_REQUEST_BYTES = 4 * 1024**2
SMALL_REQUEST_BYTES = 16 * 1024
# Up to 24,000 characters, including JSON Unicode escapes and the limit selector.
TICKER_REQUEST_BYTES = 160 * 1024
# A supplement kind's pasted answer, checked or saved.
SUPPLEMENT_PASTE = re.compile(r"/api/v1/supplements/[a-z0-9_]+/(validate|imports)")


def request_limit(path: str) -> tuple[int, bool]:
    """The most bytes a request to ``path`` may send, and whether it carries pasted text
    (then a request over the limit may hold a duplicated paste). A feature's larger limit
    is for pastes."""
    if path == "/api/v1/tickers/check":
        return TICKER_REQUEST_BYTES, True
    if path.startswith("/api/v1/events/") or SUPPLEMENT_PASTE.fullmatch(path):
        return PASTE_REQUEST_BYTES, True
    from iirp.extensions import provided

    for prefix, limit in provided("REQUEST_LIMITS"):
        if path.startswith(prefix):
            return limit, True
    return SMALL_REQUEST_BYTES, False
