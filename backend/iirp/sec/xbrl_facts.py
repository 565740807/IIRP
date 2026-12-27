"""SEC company facts kept as filed, for reading a company's facts as known on any day.

SEC's company facts (``data.sec.gov/api/xbrl/companyfacts``) list, for each concept and unit,
every value each filing reported, with the filing's accession, form, filing date and fiscal
labels. ``parse`` keeps those of the concepts in ``config/sec-facts.toml``; ``unsaved`` and
``write`` add the ones not kept yet to ``sec_xbrl_fact`` and ``sec_xbrl_filing``
(``iirp.models.sec_facts``). A kept row is never changed or removed: a later filing's value
for the same period is a row of its own, and a value SEC no longer lists stays. Only the rows
of a report read from the report itself (``iirp.sec.xbrl_late``, ``read_at``) give way to company
facts' own once those list the report.

``document`` gives a company's kept facts back in the shape of SEC's file, so a reader of that
file reads them unchanged; with ``filed_before`` it holds only the filings made before that day,
the facts known then. The file's other concepts are not kept; a taxonomy the company uses without
a kept concept is shown by an entry without units (``PRESENT``), so a reader telling taxonomies
apart (a company filing only IFRS values) reads the same. The taxonomies are the company's
current ones, also for an earlier day.
"""

import tomllib
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from functools import cache

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert

from iirp.config import ROOT
from iirp.models import SecXbrlConcept, SecXbrlFact, SecXbrlFiling, SecXbrlIssuer

PRESENT = ""
# Column widths of the tables: a longer value is not a fact SEC files.
WIDTHS = {"accn": 20, "form": 16, "fp": 4, "frame": 16}


@cache
def config() -> dict:
    with (ROOT / "config/sec-facts.toml").open("rb") as source:
        return tomllib.load(source)


def kept() -> tuple[tuple[str, str, str], ...]:
    """The kept concepts as (taxonomy, name, unit)."""
    return tuple(tuple(item) for item in config()["concepts"])


@dataclass(frozen=True)
class Filing:
    form: str
    filed: date
    fiscal_year: int | None
    fiscal_period: str | None


@dataclass(frozen=True)
class Fact:
    concept: tuple[str, str, str]
    end: date
    days: int
    accession: str
    value: Decimal
    frame: str | None


@dataclass(frozen=True)
class Parsed:
    taxonomies: tuple[str, ...]
    filings: dict[str, Filing]
    facts: tuple[Fact, ...]
    skipped: int = 0
    repeated: int = 0

    @property
    def latest_filed(self) -> date | None:
        return max((filing.filed for filing in self.filings.values()), default=None)


def _text(item: dict, key: str, required: bool = True) -> str | None:
    value = item.get(key)
    if value is None and not required:
        return None
    if not isinstance(value, str) or (required and not value) or len(value) > WIDTHS[key]:
        raise ValueError(key)
    return value


def _read(item: dict) -> tuple[date, int, str, Decimal, str | None, Filing]:
    end = date.fromisoformat(item["end"])
    days = (end - date.fromisoformat(item["start"])).days + 1 if item.get("start") else 0
    if days < 0 or (item.get("start") and days == 0):
        raise ValueError("period")
    val = item["val"]
    if isinstance(val, bool) or not isinstance(val, int | float | Decimal):
        raise ValueError("val")
    value = Decimal(str(val))
    if not value.is_finite():
        raise ValueError("val")
    year = item.get("fy")
    if year is not None and (isinstance(year, bool) or not isinstance(year, int)):
        raise ValueError("fy")
    filing = Filing(_text(item, "form"), date.fromisoformat(item["filed"]), year,
                    _text(item, "fp", required=False))
    return end, days, _text(item, "accn"), value, _text(item, "frame", required=False), filing


def parse(doc: dict, cik: str) -> Parsed:
    """The kept concepts' facts of one company's file. Raises ``ValueError`` when the file is not
    this company's or not a company facts file; an unreadable fact is skipped and counted, and a
    period a filing gives twice keeps its first value."""
    if str(doc.get("cik", "")).zfill(10) != cik:
        raise ValueError("sec_facts_cik_conflict")
    facts = doc.get("facts")
    if not isinstance(facts, dict):
        raise ValueError("invalid_sec_facts")
    filings: dict[str, Filing] = {}
    found: dict[tuple, Fact] = {}
    skipped = repeated = 0
    for concept in kept():
        taxonomy, name, unit = concept
        for item in (facts.get(taxonomy) or {}).get(name, {}).get("units", {}).get(unit, []):
            try:
                end, days, accession, value, frame, filing = _read(item)
            except (KeyError, TypeError, ValueError, ArithmeticError):
                skipped += 1
                continue
            key = (concept, end, days, accession)
            if key in found:
                repeated += 1
                continue
            filings.setdefault(accession, filing)
            found[key] = Fact(concept, end, days, accession, value, frame)
    taxonomies = tuple(sorted(name for name, body in facts.items() if body))
    return Parsed(taxonomies, filings, tuple(found.values()), skipped, repeated)


def _number(value: Decimal) -> int | float:
    return int(value) if value == value.to_integral_value() else float(value)


def rebuild(cik: str, taxonomies: Iterable[str], rows: Iterable[Sequence]) -> dict:
    """SEC's file shape from kept rows: (taxonomy, name, unit, end, days, accession, form,
    filed, fiscal year, fiscal period, value, frame), each list in the rows' order."""
    facts: dict[str, dict] = {taxonomy: {} for taxonomy in taxonomies}
    for (taxonomy, name, unit, end, days, accession, form, filed, year, period, value,
         frame) in rows:
        units = facts.setdefault(taxonomy, {}).setdefault(name, {"units": {}})["units"]
        item = {"start": (end - timedelta(days=days - 1)).isoformat()} if days else {}
        item.update(end=end.isoformat(), val=_number(Decimal(value)), accn=accession, fy=year,
                    fp=period, form=form, filed=filed.isoformat())
        if frame:
            item["frame"] = frame
        units.setdefault(unit, []).append(item)
    for body in facts.values():
        if not body:
            body[PRESENT] = {"units": {}}
    return {"cik": int(cik), "facts": facts}


def rows(parsed: Parsed, filed_before: date | None = None) -> list[tuple]:
    """``parsed``'s facts as ``rebuild`` rows, in the order ``document`` reads them."""
    found = []
    for fact in parsed.facts:
        filing = parsed.filings[fact.accession]
        if filed_before is None or filing.filed < filed_before:
            found.append((*fact.concept, fact.end, fact.days, fact.accession, filing.form,
                          filing.filed, filing.fiscal_year, filing.fiscal_period, fact.value,
                          fact.frame))
    return sorted(found, key=_order)


def _order(row: Sequence) -> tuple:
    taxonomy, name, unit, end, days, accession, _form, filed = row[:8]
    return taxonomy, name, unit, end, filed, accession, days


def concept_ids(s) -> dict[tuple[str, str, str], int]:
    """Each kept concept's number, adding the ones not numbered yet."""
    found = {(row.taxonomy, row.name, row.unit): row.id for row in s.execute(select(
        SecXbrlConcept.id, SecXbrlConcept.taxonomy, SecXbrlConcept.name, SecXbrlConcept.unit))}
    missing = [concept for concept in kept() if concept not in found]
    if missing:
        # Only the missing ones: a conflicting insert would still use up a number.
        s.execute(insert(SecXbrlConcept).values([
            {"taxonomy": taxonomy, "name": name, "unit": unit}
            for taxonomy, name, unit in missing]).on_conflict_do_nothing())
        return concept_ids(s)
    return found


def _filing_ids(s, cik: str, filings: dict[str, Filing], read_at=None) -> dict[str, int]:
    def saved():
        return dict(s.execute(select(SecXbrlFiling.accession, SecXbrlFiling.id).where(
            SecXbrlFiling.cik == cik, SecXbrlFiling.accession.in_(sorted(filings)))).all())

    found = saved()
    missing = sorted(set(filings) - set(found))
    if missing:
        s.execute(insert(SecXbrlFiling).values([
            {"cik": cik, "accession": accession, "form": filings[accession].form,
             "filed": filings[accession].filed, "fiscal_year": filings[accession].fiscal_year,
             "fiscal_period": filings[accession].fiscal_period, "read_at": read_at}
            for accession in missing
        ]).on_conflict_do_nothing())
        found = saved()
    return found


def unsaved(s, cik: str, parsed: Parsed) -> list[Fact]:
    """``parsed``'s facts not kept yet from company facts, oldest filing first: a write cut short
    leaves the kept facts complete up to a filing date."""
    ids = {number: concept for concept, number in concept_ids(s).items()}
    saved = set(s.execute(
        select(SecXbrlFact.concept_id, SecXbrlFact.period_end, SecXbrlFact.days,
               SecXbrlFiling.accession)
        .join(SecXbrlFiling, SecXbrlFiling.id == SecXbrlFact.filing_id)
        .where(SecXbrlFact.cik == cik, SecXbrlFiling.read_at.is_(None))).all())
    saved = {(ids.get(number), end, days, accession) for number, end, days, accession in saved}
    new = [fact for fact in parsed.facts
           if (fact.concept, fact.end, fact.days, fact.accession) not in saved]
    return sorted(new, key=lambda fact: (parsed.filings[fact.accession].filed, fact.accession))


def _give_way(s, cik: str, filings: dict[str, Filing]) -> None:
    """Remove the facts read from these reports themselves; the filings become company facts'."""
    for number, accession in s.execute(select(SecXbrlFiling.id, SecXbrlFiling.accession).where(
            SecXbrlFiling.cik == cik, SecXbrlFiling.accession.in_(sorted(filings)),
            SecXbrlFiling.read_at.is_not(None))).all():
        listed = filings[accession]
        s.execute(delete(SecXbrlFact).where(SecXbrlFact.cik == cik,
                                            SecXbrlFact.filing_id == number))
        s.execute(update(SecXbrlFiling).where(SecXbrlFiling.id == number).values(
            form=listed.form, filed=listed.filed, fiscal_year=listed.fiscal_year,
            fiscal_period=listed.fiscal_period, read_at=None))


def write(s, cik: str, parsed: Parsed, facts: Sequence[Fact], read_at=None) -> int:
    """Add ``facts`` (some of ``parsed``'s) and their filings; a row already kept stays as it
    is, but for a report's own (``_give_way``). ``read_at``: the facts are a report's own, read
    then. The caller keeps ``facts`` to a short transaction's worth. Returns the rows added."""
    if not facts:
        return 0
    concepts = concept_ids(s)
    listed = {fact.accession: parsed.filings[fact.accession] for fact in facts}
    if read_at is None:
        _give_way(s, cik, listed)
    filings = _filing_ids(s, cik, listed, read_at)
    added = s.execute(insert(SecXbrlFact).values([
        {"cik": cik, "concept_id": concepts[fact.concept], "period_end": fact.end,
         "days": fact.days, "filing_id": filings[fact.accession], "value": fact.value,
         "frame": fact.frame} for fact in facts]).on_conflict_do_nothing()
        .returning(SecXbrlFact.days))
    return len(added.all())


def _query(cik: str):
    concept, fact, filing = SecXbrlConcept, SecXbrlFact, SecXbrlFiling
    return (select(concept.taxonomy, concept.name, concept.unit, fact.period_end, fact.days,
                   filing.accession, filing.form, filing.filed, filing.fiscal_year,
                   filing.fiscal_period, fact.value, fact.frame)
            .join(concept, concept.id == fact.concept_id)
            .join(filing, filing.id == fact.filing_id)
            .where(fact.cik == cik))


def document(s, cik: str, filed_before: date | None = None, reports: bool = True) -> dict | None:
    """A company's kept facts in SEC's file shape (only filings made before ``filed_before``
    when given); None when they were never read. Facts read once stay readable when SEC later
    has none for the company. Without ``reports`` only those read from company facts."""
    issuer = s.get(SecXbrlIssuer, cik)
    if issuer is None or issuer.fetched_at is None:
        return None
    query = _query(cik)
    if filed_before is not None:
        query = query.where(SecXbrlFiling.filed < filed_before)
    if not reports:
        query = query.where(SecXbrlFiling.read_at.is_(None))
    found = sorted(s.execute(query).all(), key=_order)
    return rebuild(cik, issuer.taxonomies or (), found)


def with_reports(s, cik: str, doc: dict) -> dict:
    """A company facts file with the kept facts of the reports it leaves out."""
    found = sorted(s.execute(_query(cik).where(SecXbrlFiling.read_at.is_not(None))).all(),
                   key=_order)
    if not found:
        return doc
    listed = {item.get("accn") for tags in doc.get("facts", {}).values() for body in tags.values()
              for items in body.get("units", {}).values() for item in items}
    missing = rebuild(cik, (), [row for row in found if row[5] not in listed])
    facts = {taxonomy: dict(tags) for taxonomy, tags in doc.get("facts", {}).items()}
    for taxonomy, tags in missing["facts"].items():
        for tag, body in tags.items():
            held = facts.setdefault(taxonomy, {}).get(tag, {})
            units = dict(held.get("units", {}))
            for unit, items in body["units"].items():
                units[unit] = [*units.get(unit, []), *items]
            facts[taxonomy][tag] = {**held, "units": units}
    return {**doc, "facts": facts}
