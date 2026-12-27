"""Issuers that a reorganization replaced with a new CIK, from saved evidence only.

A reorganized company (a new holding company, a re-domiciled one) files under a new CIK
and SEC's ticker table moves its code there. A pair is a candidate when the table lists
a code for exactly one CIK (the successor, a saved issuer) while another saved issuer,
one the table no longer lists, states that code as its ticker (the predecessor). Codes
compare as in ``iirp.market.issuer_links`` (upper case, "." read as "-"). A candidate is
recorded only with evidence that the two are one company:

- ``succession_filing``: the successor's saved SEC submissions pages (read for its
  earnings dates) list a successor registration, form 8-K12B or 8-K12G3. The earliest
  one's filing date is the effective date.
- ``name``: leaving out punctuation, spaces and corporate words ("Corp", "Holdings"),
  one name contains the other, the shorter having at least five letters ("EXXON MOBIL
  CORP" and "ExxonMobil Holdings Corp"). The successor's name is SEC's, from the table.
  The effective date is the day the successor's earliest saved filing was accepted, else
  the day the pair is found.
  A depositary registrant ("/ADR") is not the company, and an issuer still filing more
  than ``SIDE_BY_SIDE_DAYS`` after the successor's earliest filing was not replaced (a
  REIT's operating partnership files beside the REIT under the same name).

The S&P 500 list names each member's CIK too and is read weekly, and so is SEC's table without a
lookup (``iirp.sec.ticker_table``). A stock linked to another company than theirs is recorded
only when the names match and the other company filed a successor registration
(``record_listed``): nobody looks at that change, so a name alone is not enough.

A code SEC gave to an unrelated company has neither and is not recorded. Nothing is
requested here. A recorded pair is kept, so running again records nothing new.

Once recorded, what still names the replaced company follows its code to the successor
(``follow``): the stock, the saved lists and the open membership intervals.

Reads merge a successor's predecessors one level deep: the successor's pages count the
predecessor's rows dated (by trade, else by acceptance) before the effective date.
"""
import logging
import re
import tomllib
from datetime import date, timedelta
from functools import cache

from sqlalchemy import Date, and_, cast, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert

from iirp.analysis.calendar import ET
from iirp.config import ROOT
from iirp.market.membership import key
from iirp.models import (
    Filing,
    IndexConstituent,
    IndexMembership,
    Issuer,
    IssuerPredecessor,
    Security,
    SourcePoll,
    TransactionEvent,
    now,
)

# The poll whose result keeps the registrations of companies no stock is linked to yet.
REGISTRATIONS = "sec_successor_filings"
SUCCESSION_FORMS = ("8-K12B", "8-K12B/A", "8-K12G3", "8-K12G3/A")
CORPORATE_WORDS = {"CORP", "CORPORATION", "INC", "INCORPORATED", "CO", "COMPANY", "LTD",
                   "LIMITED", "PLC", "LLC", "LP", "NV", "SA", "AG", "SE", "HOLDING", "HOLDINGS",
                   "GROUP", "THE", "NEW", "DE", "DEL"}
SHORTEST_NAME = 5
SIDE_BY_SIDE_DAYS = 30
DEPOSITARY = re.compile(r"/ADR\b", re.I)


def name_key(name):
    """A company name without punctuation, spaces and corporate words."""
    words = re.findall(r"[A-Z0-9]+", (name or "").upper().replace("&", " "))
    return "".join(word for word in words if word not in CORPORATE_WORDS)


def same_name(first, second):
    if bool(DEPOSITARY.search(first or "")) != bool(DEPOSITARY.search(second or "")):
        return False
    shorter, longer = sorted((name_key(first), name_key(second)), key=len)
    return len(shorter) >= SHORTEST_NAME and shorter in longer


def _succession_filing(s, cik):
    """The successor's earliest saved 8-K12B or 8-K12G3, or None: from its filing list saved for
    the earnings dates, else from the one read for this alone (``iirp.sec.successor_filings``)."""
    saved = s.execute(text("""
        SELECT row ->> 'form' AS form, row ->> 'filingDate' AS filing_date,
               row ->> 'accessionNumber' AS accession
        FROM earnings_source, jsonb_array_elements(data -> 'rows') AS row
        WHERE provider = 'sec_page' AND key LIKE :pages AND row ->> 'form' = ANY(:forms)
        ORDER BY row ->> 'filingDate', row ->> 'accessionNumber' LIMIT 1"""),
        {"pages": f"https://data.sec.gov/submissions/CIK{cik}%",
         "forms": list(SUCCESSION_FORMS)}).mappings().first()
    row = None if saved else s.get(SourcePoll, REGISTRATIONS)
    return saved or (row and (row.last_result or {}).get(cik))


def _filing_day(s, issuer_id, *, latest: bool) -> date | None:
    """First or last acceptance day in US Eastern time, ignoring hidden and undated filings.

    Read one timestamp from either end of ix_filing_issuer_newest before converting it.
    """
    accepted = Filing.accepted_at
    order = accepted.desc().nulls_last() if latest else accepted.asc().nulls_first()
    at = s.scalar(select(accepted).where(
        Filing.issuer_id == issuer_id, Filing.visible.is_(True), accepted.is_not(None))
        .order_by(order).limit(1))
    return at.astimezone(ET).date() if at is not None else None


def pair(s, code, old, new, name):
    """The relation for a candidate pair, or None without evidence."""
    evidence = {"code": code, "predecessor_name": old.name, "successor_name": name}
    if filing := _succession_filing(s, new.id):
        return {"effective_date": date.fromisoformat(filing["filing_date"]),
                "source": "succession_filing",
                "evidence": {**evidence, **dict(filing)}}
    if not same_name(old.name, name):
        return None
    first = _filing_day(s, new.id, latest=False)
    last = _filing_day(s, old.id, latest=True)
    if first and last and last > first + timedelta(days=SIDE_BY_SIDE_DAYS):
        return None
    return {"effective_date": first or now().astimezone(ET).date(), "source": "name",
            "evidence": evidence}


def find(s, table):
    """{predecessor CIK: relation} for the pairs SEC's ticker table and saved evidence give."""
    named, listed = {}, {}
    for row in table:
        cik = str(row["cik"]).zfill(10)
        named.setdefault(key(row["ticker"]), set()).add(cik)
        listed.setdefault(cik, row.get("name"))
    found = {}
    for old in s.scalars(select(Issuer).where(Issuer.ticker.is_not(None)).order_by(Issuer.id)):
        ciks = named.get(key(old.ticker), ())
        if old.id in listed or len(ciks) != 1:
            continue
        (cik,) = ciks
        new = s.get(Issuer, cik)
        if new is not None and (relation := pair(s, key(old.ticker), old, new, listed[cik])):
            found[old.id] = {"successor_id": cik, **relation}
    return found


def record(s, table):
    """Record the pairs ``find`` gives that are not recorded yet; inside the caller's
    transaction. Returns {predecessor CIK: successor CIK} of the new ones."""
    return _save(s, find(s, table) if table else {})


def record_listed(s, rows):
    """Record the companies that go on under the CIK which ``rows`` (``ticker``, ``cik``) name
    for a stock linked to another one, where that is proven (``_proven``)."""
    listed = {key(row["ticker"]): str(row["cik"]).zfill(10) for row in rows if row.get("cik")}
    code = func.replace(func.upper(Security.symbol), ".", "-")
    linked = s.execute(select(code, Security.issuer_id).where(
        code.in_(sorted(listed)), Security.issuer_id.is_not(None)).order_by(code)).all()
    found = {}
    for ticker, cik in linked:
        if cik == listed[ticker]:
            continue
        old, new = s.get(Issuer, cik), s.get(Issuer, listed[ticker])
        # A list may still name the company that was replaced.
        if new is None or successor(s, new.id):
            continue
        if relation := _proven(s, ticker, old, new):
            found[old.id] = {"successor_id": new.id, **relation}
    return _save(s, found)


def _proven(s, code, old, new):
    """The relation of two companies of one name when the newer one registered as a successor
    and the older one stopped filing then, else None."""
    if not same_name(old.name, new.name) or not _succession_filing(s, new.id):
        return None
    relation = pair(s, code, old, new, new.name)
    last = _filing_day(s, old.id, latest=True)
    side_by_side = last and last > relation["effective_date"] + timedelta(days=SIDE_BY_SIDE_DAYS)
    return None if side_by_side else relation


def _save(s, found):
    added = {}
    for old, relation in found.items():
        row = {"predecessor_id": old, "recorded_at": now(), **relation}
        if s.scalar(insert(IssuerPredecessor).values(row)
                    .on_conflict_do_nothing(index_elements=[IssuerPredecessor.predecessor_id])
                    .returning(IssuerPredecessor.predecessor_id)):
            added[old] = relation["successor_id"]
    if added:
        logging.info("issuer predecessors: %s",
                     " ".join(f"{old}->{new}" for old, new in sorted(added.items())))
    return added


def follow(s) -> int:
    """Move what names a replaced company to its successor; returns the rows changed. A closed
    membership interval keeps the company it had."""
    old, new = IssuerPredecessor.predecessor_id, IssuerPredecessor.successor_id
    changed = 0
    for column, *where in ((Security.issuer_id,), (IndexConstituent.cik,),
                           (IndexMembership.cik, IndexMembership.removed_on.is_(None))):
        changed += s.execute(update(column.class_).where(column == old, *where)
                             .values({column.key: new})
                             .execution_options(synchronize_session="fetch")).rowcount
    if changed:
        logging.info("issuer predecessors: %d rows moved to the successor", changed)
    return changed


@cache
def hand_kept() -> dict[str, tuple[str, date]]:
    """{predecessor CIK: (successor CIK, effective date)} of config/company-successors.toml; none
    without the file."""
    path = ROOT / "config/company-successors.toml"
    rows = tomllib.loads(path.read_text()).get("successors", {}) if path.exists() else {}
    return {old: (row["to"], row["from"]) for old, row in rows.items()}


def replaced(s, issuers):
    """[(predecessor CIK, successor CIK, effective date)] of the companies these replaced, for
    their share counts before: the recorded ones and the hand-kept ones. The hand-kept ones
    change no page, link or insider history."""
    wanted = set(issuers)
    found = {old: (new, day) for old, (new, day) in hand_kept().items() if new in wanted}
    for old, new, day in s.execute(
            select(IssuerPredecessor.predecessor_id, IssuerPredecessor.successor_id,
                   IssuerPredecessor.effective_date)
            .where(IssuerPredecessor.successor_id.in_(sorted(wanted)))):
        found[old] = (new, day)
    return [(old, new, day) for old, (new, day) in sorted(found.items())]


def predecessors(s, issuer_id):
    """[(predecessor CIK, effective date)] merged into the issuer's pages."""
    return s.execute(select(IssuerPredecessor.predecessor_id, IssuerPredecessor.effective_date)
                     .where(IssuerPredecessor.successor_id == issuer_id)
                     .order_by(IssuerPredecessor.predecessor_id)).all()


def successor(s, issuer_id):
    """The issuer that replaced this one, or None."""
    return s.scalar(select(Issuer).join(IssuerPredecessor,
                                        IssuerPredecessor.successor_id == Issuer.id)
                    .where(IssuerPredecessor.predecessor_id == issuer_id))


def event_day():
    """A row's day for the effective date: its trade, else its acceptance (US Eastern)."""
    return func.coalesce(TransactionEvent.transaction_date, cast(
        func.timezone("America/New_York", TransactionEvent.accepted_at), Date))


def issuer_parts(s, issuer_id, issuer=TransactionEvent.issuer_id, day=None):
    """One condition per merged issuer: its own rows, then each predecessor's rows before
    the effective date."""
    day = event_day() if day is None else day
    return [issuer == issuer_id, *[and_(issuer == old, day < effective)
                                   for old, effective in predecessors(s, issuer_id)]]


def issuer_rows(s, issuer_id, issuer=TransactionEvent.issuer_id, day=None):
    """The condition selecting an issuer's rows and its predecessors' rows before the
    effective date; a plain equality for an issuer without predecessors."""
    return or_(*issuer_parts(s, issuer_id, issuer, day))
