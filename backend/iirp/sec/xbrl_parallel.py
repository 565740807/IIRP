"""Readers of SEC company facts reading the kept facts (``iirp.sec.xbrl_facts``) beside their own.

A reader that downloads a company's facts file itself has a setting ``source``: ``own`` (the
default) reads its own download and, beside it, the same reading of the kept facts
(``side_by_side``), counting how the two compare (``Tally``); ``table`` reads the kept facts
(``payload``) of the companies they can stand in for (``servable``) and downloads the others.
A difference is ``explained`` when it is only filings one side has not read yet: the side read
later holds filings the other lacks, or the kept facts hold a filing still being written, and
both files cut to their shared filings read the same; else ``unexplained``. ``unread`` is a
company whose facts were never read into the table, ``error`` a failure reading or comparing
them (the reader's own path goes on). A reader writes its tally into its own result, so a week
of tallies shows whether the kept facts read as its own file.
"""

import json
import logging
import time
from collections.abc import Callable
from datetime import date, datetime
from typing import Any

from iirp.db import session
from iirp.models import SecXbrlIssuer
from iirp.sec import xbrl_facts

SOURCES = ("own", "table")
LABELS = ("same", "explained", "unexplained", "unread", "error")


def source(value: str) -> str:
    """A reader's configured source, checked."""
    if value not in SOURCES:
        raise ValueError(f"sec_facts_source:{value}")
    return value


class Tally(dict):
    """Companies by comparison label, and the seconds the kept-facts reads took."""

    def __init__(self, saved: dict | None = None):
        super().__init__({**dict.fromkeys(LABELS, 0), "seconds": 0.0, **(saved or {})})

    def add(self, label: str, seconds: float) -> None:
        self[label] += 1
        self["seconds"] = round(self["seconds"] + seconds, 3)


def reading(cik: str) -> SecXbrlIssuer | None:
    """The company's reading state alone."""
    with session() as s:
        row = s.get(SecXbrlIssuer, cik)
        if row is not None:
            s.expunge(row)
        return row


def state(cik: str, reports: bool = False) -> tuple[SecXbrlIssuer | None, dict | None]:
    """The company's reading state and kept facts in SEC's file shape (None if never read): those
    of company facts, which a download is compared with, or with ``reports`` also those read
    from reports themselves."""
    with session() as s:
        row = s.get(SecXbrlIssuer, cik)
        if row is not None:
            s.expunge(row)
        return row, xbrl_facts.document(s, cik, reports=reports)


def payload(cik: str, filed_before: date | None = None) -> bytes | None:
    """The kept facts as the bytes of SEC's file, None when never read."""
    with session() as s:
        doc = xbrl_facts.document(s, cik, filed_before)
    return None if doc is None else json.dumps(doc).encode()


def _filings(doc: dict) -> dict[str, str]:
    """The filings of the kept concepts in a file of SEC's shape, with their filing dates."""
    facts = doc.get("facts") or {}
    found = {}
    for taxonomy, name, unit in xbrl_facts.kept():
        for item in (facts.get(taxonomy) or {}).get(name, {}).get("units", {}).get(unit, []):
            if isinstance(item, dict) and item.get("accn"):
                found[item["accn"]] = str(item.get("filed", ""))
    return found


def _cut(doc: dict, filings: set[str]) -> dict:
    """The file with only the facts of ``filings``."""
    facts = {}
    for taxonomy, concepts in (doc.get("facts") or {}).items():
        facts[taxonomy] = {
            name: {**body, "units": {unit: [item for item in items if isinstance(item, dict)
                                            and item.get("accn") in filings]
                                     for unit, items in (body.get("units") or {}).items()}}
            for name, body in (concepts or {}).items()}
    return {**doc, "facts": facts}


def _outcome(read: Callable[[bytes], Any], body: bytes) -> Any:
    try:
        return read(body)
    except Exception as exc:  # the same failure on both sides reads the same
        return f"error:{type(exc).__name__}:{exc}"


def _explained(row, doc: dict, own: dict, read: Callable[[bytes], Any],
               read_at: datetime) -> bool:
    """Whether the difference is only filings one side has not read: the side read later may
    have filings the other lacks, and filings after the kept facts' last full read
    (``latest_filed``) may be half written; both files cut to the other filings must read
    the same."""
    mine, kept = _filings(own), _filings(doc)
    last = row.latest_filed.isoformat() if row.latest_filed else None
    unfinished = {accession for accession, filed in kept.items()
                  if last is not None and filed > last}
    table_later = row.fetched_at >= read_at
    if (set(mine) - set(kept) and table_later) or (
            set(kept) - set(mine) - unfinished and not table_later):
        return False
    basis = (set(mine) & set(kept)) - unfinished
    return _outcome(read, json.dumps(_cut(own, basis)).encode()) == _outcome(
        read, json.dumps(_cut(doc, basis)).encode())


def side_by_side(cik: str, own: bytes, own_result: Any, read: Callable[[bytes], Any],
                 read_at: datetime) -> tuple[str, float]:
    """Read the kept facts with ``read`` and compare with ``own_result``, what ``read`` made of
    the reader's own download ``own`` at ``read_at``: (label, seconds taken). Never raises: a
    failure reading or comparing is ``error`` (logged), and the reader's own path goes on."""
    began = time.monotonic()
    try:
        row, doc = state(cik)
        if doc is None:
            return "unread", time.monotonic() - began
        if _outcome(read, json.dumps(doc).encode()) == own_result:
            return "same", time.monotonic() - began
        explained = _explained(row, doc, json.loads(own), read, read_at)
    except Exception as exc:
        logging.warning("sec facts side by side cik=%s label=error type=%s", cik,
                        type(exc).__name__)
        return "error", time.monotonic() - began
    label = "explained" if explained else "unexplained"
    logging.log(logging.INFO if explained else logging.WARNING,
                "sec facts side by side cik=%s label=%s", cik, label)
    return label, time.monotonic() - began


def servable(row, at: datetime) -> bool:
    """Whether the kept facts can stand in for a reader's own download (the ``table`` source):
    the company is covered, its facts were read (or SEC has none for it) and it is not overdue
    (``iirp.sec.xbrl_fetch.overdue_at``). A reader downloads the others itself."""
    from iirp.sec import xbrl_fetch

    return row is not None and row.due_at is not None and (
        row.fetched_at is not None or row.status == "none") and xbrl_fetch.overdue_at(
        row, at) is None
