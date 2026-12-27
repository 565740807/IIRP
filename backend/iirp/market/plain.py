"""Provider values as JSON-ready ones, without importing a provider library: an operation
child that only reads SEC (``iirp.jobs.operations``) stays clear of pandas and its calendars."""

import math
from collections.abc import Mapping
from datetime import date, datetime


def plain(value):
    if isinstance(value, Mapping):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(x) for x in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if hasattr(value, "item"):
        return plain(value.item())
    if hasattr(value, "to_dict"):
        return plain(value.to_dict())
    return value
