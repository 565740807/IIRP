"""The kept concepts' facts of one report, from the XBRL instance SEC extracts from it.

SEC's company facts can leave out a report for months (in 2026 several quarterly reports of
utilities, REITs and banks, most of them filed together with subsidiaries). Beside each report
SEC keeps the instance it extracted from it (``<primary document>_htm.xml``), whose facts are the
ones company facts list for a report they have. ``parse`` reads those of the concepts and units
in ``config/sec-facts.toml`` that are the company's own totals: a context naming the company and
no dimension, as in company facts. A subsidiary's, a share class's or a segment's fact has a
dimension. A fact a report gives twice keeps the most precise value.
"""

import re
from datetime import date
from decimal import Decimal, InvalidOperation
from io import BytesIO
from xml.etree.ElementTree import ParseError

from defusedxml.common import DefusedXmlException
from defusedxml.ElementTree import iterparse

from iirp.sec import xbrl_facts

INSTANCE = "http://www.xbrl.org/2003/instance"
# A concept's namespace: http://fasb.org/us-gaap/2026, http://xbrl.sec.gov/dei/2026.
TAXONOMY = re.compile(r"http://(?:fasb\.org|xbrl\.sec\.gov)/(us-gaap|dei)/\d{4}(?:-\d{2}-\d{2})?")
UNITS = {"USD": "iso4217:USD", "shares": "shares", "USD/shares": "iso4217:USD/shares"}


def _name(tag: str) -> tuple[str, str]:
    space, _, name = tag.rpartition("}")
    return space.lstrip("{"), name


def _measure(text: str | None) -> str:
    prefix, _, name = (text or "").strip().rpartition(":")
    return f"iso4217:{name}" if prefix.lower() == "iso4217" else name


def _unit(element) -> str:
    """A unit as its measures: ``iso4217:USD``, ``shares``, ``iso4217:USD/shares``."""
    divide = element.find(f"{{{INSTANCE}}}divide")
    if divide is None:
        return "*".join(_measure(item.text) for item in element.iter(f"{{{INSTANCE}}}measure"))
    return "/".join("*".join(_measure(item.text) for item in part.iter(f"{{{INSTANCE}}}measure"))
                    for part in divide)


def _context(element, cik: str) -> tuple[date, int] | None:
    """(end, days) of a context of the company as a whole, else None."""
    found = {_name(item.tag)[1]: (item.text or "").strip() for item in element.iter()}
    if {"segment", "scenario"} & set(found) or found.get("identifier", "").zfill(10) != cik:
        return None
    if "instant" in found:
        return date.fromisoformat(found["instant"][:10]), 0
    if "startDate" not in found or "endDate" not in found:
        return None
    end = date.fromisoformat(found["endDate"][:10])
    return end, (end - date.fromisoformat(found["startDate"][:10])).days + 1


def _precision(element) -> float:
    value = element.get("decimals") or ""
    return float("inf") if value == "INF" else float(value or "-inf")


def parse(payload: bytes, cik: str, accession: str) -> tuple[xbrl_facts.Fact, ...]:
    """The report's facts as company facts would list them. Raises ``ValueError`` for a file
    that is no XBRL instance of the company."""
    wanted = {concept[:2]: concept for concept in xbrl_facts.kept()}
    contexts, units, seen, values = {}, {}, set(), []
    depth = 0
    try:
        for event, element in iterparse(BytesIO(payload), events=("start", "end"),
                                        forbid_dtd=True):
            if event == "start":
                if depth == 0:
                    root = element
                    if _name(root.tag) != (INSTANCE, "xbrl"):
                        raise ValueError("sec_report_not_xbrl")
                depth += 1
                continue
            depth -= 1
            if depth != 1:
                continue
            space, name = _name(element.tag)
            if (space, name) == (INSTANCE, "context"):
                seen |= {(item.text or "").strip().zfill(10)
                         for item in element.iter(f"{{{INSTANCE}}}identifier")}
                contexts[element.get("id")] = _context(element, cik)
            elif (space, name) == (INSTANCE, "unit"):
                units[element.get("id")] = _unit(element)
            elif (taxonomy := TAXONOMY.fullmatch(space)) and (taxonomy[1], name) in wanted:
                values.append(((taxonomy[1], name), element.get("contextRef"),
                               element.get("unitRef"), _precision(element),
                               (element.text or "").strip()))
            root.clear()
    except (ParseError, DefusedXmlException) as exc:
        raise ValueError("sec_report_unreadable") from exc
    if cik not in seen:
        raise ValueError("sec_report_cik_conflict")
    kept: dict[tuple, tuple[float, xbrl_facts.Fact]] = {}
    for concept, context, unit, precision, text in values:
        concept, period = wanted[concept], contexts.get(context)
        if not text or period is None or period[1] < 0 or units.get(unit) != UNITS[concept[2]]:
            continue
        try:
            value = Decimal(text)
        except InvalidOperation:
            continue
        key = (concept, *period)
        if value.is_finite() and (key not in kept or precision > kept[key][0]):
            kept[key] = (precision, xbrl_facts.Fact(concept, *period, accession, value, None))
    return tuple(fact for _precision_, fact in kept.values())
