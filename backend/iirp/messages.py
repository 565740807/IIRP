"""User-facing text as message codes plus parameters.

The backend does not return finished sentences in any one language. A message is
``{"code": "...", "params": {...}}`` and the frontend renders it with
``frontend/src/locales/<language>/translation.json`` (i18next keys, ``{{name}}``
placeholders). Messages travel through fields that were plain text before — database
columns, exception text, subprocess results, JSON responses — so ``msg`` returns the
compact JSON of that object as a string. HTTP error responses carry the decoded object
in ``detail``. Text written before messages existed passes through as-is.
"""

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any


def msg(code: str, **params: Any) -> str:
    """Encode one message; parameters are data (numbers, dates, symbols), never prose."""
    return json.dumps({"code": code, "params": params}, ensure_ascii=False,
                      separators=(",", ":"), default=str)


def decode(value: Any) -> dict[str, Any] | None:
    """Return the message object encoded in ``value``, or None for plain text."""
    if not isinstance(value, str) or not value.startswith('{"code":'):
        return None
    try:
        data = json.loads(value)
    except ValueError:
        return None
    return data if isinstance(data, dict) and isinstance(data.get("code"), str) else None


class UserError(ValueError):
    """Rejected input or state the user can act on; ``str()`` is the encoded message."""

    def __init__(self, code: str, **params: Any):
        super().__init__(msg(code, **params))
        self.code, self.params = code, params


class NotFoundError(LookupError):
    """A requested record does not exist; ``str()`` is the encoded message."""

    def __init__(self, code: str, **params: Any):
        super().__init__(msg(code, **params))
        self.code, self.params = code, params


@lru_cache(maxsize=4)
def _texts(files: tuple[tuple[Path, int], ...]) -> dict[str, str]:
    """The merged texts of ``files``, each with when it was last written."""
    found = {}
    for path, _written in files:
        found.update(json.loads(path.read_text()))
    return found


def _catalog(language: str) -> dict[str, str]:
    """The interface's texts in ``language`` with every installed feature's: the file the build
    makes, else the sources. A text is made of several messages and a phone message of a hundred
    or more, so the files (about 1 MB) are read again only when one of them was written."""
    from iirp.extensions import provided

    root = Path(__file__).resolve().parents[2]
    compiled = root / "frontend/catalogs" / f"{language}.json"
    paths = [compiled] if compiled.exists() else [
        root / "frontend/src/locales" / language / "translation.json",
        *(directory / f"{language}.json" for directory in provided("CATALOGS"))]
    return _texts(tuple((path, path.stat().st_mtime_ns) for path in paths))


def saved_name(code: str, *, language: str = "en", **params: Any) -> str:
    """Materialize the initial editable name in the user's language, from i18n."""
    catalog = _catalog("zh" if language == "zh" else "en")
    return re.sub(r"{{(\w+)(?:, list)?}}", lambda match: catalog["format.list_separator"].join(params[match[1]])
                  if isinstance(params[match[1]], list) else str(params[match[1]]), catalog[code])
