"""Each issuer's SIC code, from the header of its newest saved filing.

An EDGAR complete submission (the ``.txt`` a Form 3/4/5 is read from) begins with a header
whose ISSUER part states the company's Standard Industrial Classification code. Saving a
filing keeps the code of the issuer's newest one (``iirp.insider.facts.persist_document``,
``Issuer.sic`` and ``Issuer.sic_accession``). For the issuers saved before the code was kept,
the worker reads it once from the saved file of each one's newest filing: no request to SEC,
``BATCH`` issuers per round in the idle window (``iirp.jobs.idle``; priority in
config/idle.toml), lowest CIK first, until none is left. An issuer whose newest saved file is
not a complete submission for it keeps no code (``sic`` None) and gets one with its next
filing; one without a saved visible filing is marked read with an empty accession.

The code only approximates a sector for a company without a GICS or Yahoo sector
(``iirp.market.sic``).
"""

import logging
from datetime import timedelta

from sqlalchemy import select, update

from iirp.config import settings
from iirp.db import session
from iirp.extensions import PollSpec
from iirp.jobs import idle
from iirp.models import Filing, FilingVersion, Issuer, SourceObject, SourcePoll, now
from iirp.sec.parse import header_sic

KIND = "issuer_sic"
BATCH = 100
# The header is at the start of the file.
HEAD_BYTES = 200_000
ROUND_PAUSE = timedelta(seconds=10)


def _unread(s, limit=BATCH) -> list[str]:
    """The issuers whose code is not read yet, along ``ix_issuer_sic_unread``."""
    return list(s.scalars(select(Issuer.id).where(Issuer.sic_accession.is_(None))
                          .order_by(Issuer.id).limit(limit)))


def _newest(s, cik):
    """The accession and saved file of the issuer's newest visible filing with a version."""
    return s.execute(
        select(Filing.accession, SourceObject.relative_path)
        .join(FilingVersion, FilingVersion.id == Filing.current_version)
        .join(SourceObject, SourceObject.sha256 == FilingVersion.source_hash)
        .where(Filing.issuer_id == cik, Filing.visible.is_(True))
        .order_by(Filing.accepted_at.desc().nulls_last(), Filing.accession.desc()).limit(1)
    ).first()


def read_code(s, cik) -> tuple[str, int | None]:
    """(accession read, SIC code) for one issuer; ("", None) without a saved visible filing."""
    newest = _newest(s, cik)
    if newest is None:
        return "", None
    try:
        with (settings().runtime_dir / newest.relative_path).open("rb") as source:
            payload = source.read(HEAD_BYTES)
    except OSError:
        return newest.accession, None
    _, code = header_sic(payload, cik)
    return newest.accession, code


def due():
    stamp = now()
    if not idle.in_window(stamp):
        return False
    with session() as s:
        poll = s.get(SourcePoll, KIND)
        return (poll is None or poll.next_poll_at <= stamp) and bool(_unread(s, 1))


def release():
    with session() as s, s.begin():
        idle.release(s, KIND)


def run(stopping):
    stamp = now()
    with session() as s, s.begin():
        poll = s.get(SourcePoll, KIND)
        if poll is None:
            poll = SourcePoll(source=KIND, next_poll_at=stamp)
            s.add(poll)
        claim = idle.claim(s, KIND, blocked=idle.rules(s, stamp, idle.busy(s, None)), at=stamp)
        poll.next_poll_at = stamp + timedelta(seconds=claim.wait or 60)
    if not claim.token:
        return
    # The next round follows soon; it asks for the lease again, so others are not kept waiting.
    delay = ROUND_PAUSE
    try:
        with session() as s:
            found = {}
            for cik in _unread(s):
                if stopping():
                    raise idle.LeaseLost
                found[cik] = read_code(s, cik)
        with session() as s, s.begin():
            idle.fence(s, claim.token)
            for cik, (accession, code) in found.items():
                # A filing saved meanwhile has set the code of a newer filing.
                s.execute(update(Issuer).where(Issuer.id == cik, Issuer.sic_accession.is_(None))
                          .values(sic=code, sic_accession=accession))
        logging.info("issuer sic read issuers=%s coded=%s", len(found),
                     sum(code is not None for _, code in found.values()))
    except idle.LeaseLost:
        return
    finally:
        with session() as s, s.begin():
            s.get(SourcePoll, KIND).next_poll_at = now() + delay
            idle.release(s, KIND)


POLL = PollSpec(KIND, "maintenance", due, run, release)
