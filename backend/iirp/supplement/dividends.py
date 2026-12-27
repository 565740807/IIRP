"""Dividends pasted from an AI: checked against Yahoo's, previewed, then saved apart.

    {"dividends": [{"ticker": "ACN", "ex_date": "2025-10-09", "amount": 1.63,
                    "currency": "USD", "pay_date": "2025-11-14", "kind": "regular",
                    "source": "Publisher", "url": "https://...", "uncertain": false,
                    "note": "optional"}],
     "none": [{"ticker": "ACN", "from": "2025-06-01", "to": "2025-12-31",
               "source": "Publisher", "url": "https://...", "note": "optional"}]}

Each dividend gets one status. ``new``: Yahoo has none that day nor within
``WINDOW`` sessions (a special dividend checks the same day only), so it is saved.
``same``: Yahoo has the same amount that day, within 1% or 0.0001 after the split
adjustment, and Yahoo's is kept. ``conflict``: Yahoo differs that day, or has a regular
dividend nearby; both are shown and nothing is saved. ``rejected``: a malformed field,
a code without a long-term series, a date outside the saved range or not a saved valid
session, another currency than the quote's, or the same code and day twice. Warnings
never block saving. The text is parsed as the event page parses its JSON.
"""
import re
import statistics
from collections import defaultdict
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from iirp.events.input import TICKER, EventInputError, _day, _flag, _json, _text
from iirp.market.dividends import WINDOW, judge, neighbours, splits, yahoo_dividends
from iirp.market.splits import split_after
from iirp.market.total_return import key
from iirp.messages import NotFoundError, UserError, msg
from iirp.models import (
    DividendSupplement,
    LongPriceBar,
    LongPriceSeries,
    Security,
    SupplementImport,
    SupplementNone,
    now,
    uid,
)
from iirp.supplement.gaps import find_gaps
from iirp.supplement.imports import import_view
from iirp.supplement.kinds import used

KIND = "dividends"
FIELDS = ("ticker", "ex_date", "amount", "currency", "pay_date", "kind", "source", "url",
          "uncertain", "note")
NONE_FIELDS = ("ticker", "from", "to", "source", "url", "note")
KINDS = ("regular", "special")
STATUSES = ("new", "same", "conflict", "rejected")
MAX_ITEMS = 1000
MAX_TEXT = 512 * 1024
SAME_SHARE, SAME_AMOUNT = Decimal("0.01"), Decimal("0.0001")
# Warnings: a regular amount off the nearby Yahoo median by these factors, or above
# this share of that day's close.
LOW, HIGH, CLOSE_SHARE = Decimal("0.5"), Decimal(2), Decimal("0.15")
URL = re.compile(r"https?://[^\s/$.?#][^\s]*", re.IGNORECASE)
CURRENCY = re.compile(r"[A-Z]{3}")


def _whole(message, field=None):
    return {"index": None, "field": field, "message": message}


def _common(item, fields, issue):
    """Ticker, source, link and note of one pasted entry; problems go to ``issue``."""
    for name in item:
        if name not in fields:
            issue(name, msg("events.input.unknown_field", fields=", ".join(fields)))
    ticker = item.get("ticker")
    if not isinstance(ticker, str) or not ticker.strip():
        issue("ticker", msg("events.input.ticker_missing"))
        ticker = None
    elif not TICKER.fullmatch(ticker.strip().upper()):
        issue("ticker", msg("events.input.ticker_invalid", value=repr(ticker)))
        ticker = None
    source = _text(item.get("source"), issue, "source", 200)
    if source is None:
        issue("source", msg("supplement.input.source_missing"))
    url = _text(item.get("url"), issue, "url", 2000)
    if url is None or not URL.fullmatch(url):
        issue("url", msg("events.input.url_invalid", value=repr((url or "")[:80])))
    note = _text(item.get("note"), issue, "note", 1000)
    return {"ticker": ticker.strip().upper() if ticker else None,
            "symbol": key(ticker) if ticker else None, "source": source, "url": url, "note": note}


def _dividend(index, item):
    issues = []

    def issue(field, message):
        issues.append({"field": field, "message": message})

    if not isinstance(item, dict):
        issue(None, msg("events.input.item_not_object"))
        return {"index": index, "status": "rejected", "issues": issues, "warnings": []}
    entry = {"index": index, **_common(item, FIELDS, issue)}
    ex_date, problem = _day(item.get("ex_date"))
    if problem:
        issue("ex_date", problem)
    pay_date = None
    if item.get("pay_date") is not None:
        pay_date, problem = _day(item.get("pay_date"))
        if problem:
            issue("pay_date", problem)
    amount = item.get("amount")
    if type(amount) not in (int, float) or not Decimal(str(amount)).is_finite():
        issue("amount", msg("events.input.number_required", value=repr(amount)))
        amount = None
    elif amount <= 0:
        issue("amount", msg("supplement.input.amount_not_positive"))
        amount = None
    currency = item.get("currency")
    if not isinstance(currency, str) or not CURRENCY.fullmatch(currency.strip().upper()):
        issue("currency", msg("supplement.input.currency_invalid", value=repr(currency)))
        currency = None
    kind = item.get("kind")
    if kind not in KINDS:
        issue("kind", msg("supplement.input.kind_invalid", values=" / ".join(KINDS),
                          value=repr(kind)))
    uncertain = _flag(item.get("uncertain"), issue, "uncertain")
    entry.update(ex_date=ex_date, pay_date=pay_date, kind=kind, uncertain=uncertain,
                 amount=Decimal(str(amount)) if amount is not None else None,
                 currency=currency.strip().upper() if currency else None,
                 status="rejected" if issues else None, issues=issues, warnings=[])
    return entry


def _none(index, item):
    issues = []

    def issue(field, message):
        issues.append({"field": field, "message": message})

    if not isinstance(item, dict):
        issue(None, msg("events.input.item_not_object"))
        return {"index": index, "status": "rejected", "issues": issues}
    entry = {"index": index, **_common(item, NONE_FIELDS, issue)}
    start, problem = _day(item.get("from"))
    if problem:
        issue("from", problem)
    end, problem = _day(item.get("to"))
    if problem:
        issue("to", problem)
    if start and end and start > end:
        issue("to", msg("supplement.input.range_reversed"))
    entry.update({"from": start, "to": end, "status": "rejected" if issues else "accepted",
                  "issues": issues})
    return entry


def parse(text):
    """(dividends, none ranges, document warnings), or EventInputError for the document.

    Malformed entries are returned rejected with their problems, not raised."""
    if not isinstance(text, str) or not text.strip():
        raise EventInputError([_whole(msg("events.input.empty"))])
    if len(text.encode()) > MAX_TEXT:
        raise EventInputError([_whole(msg("events.input.too_large", kb=MAX_TEXT // 1024))])
    payload, repaired = _json(text)
    if isinstance(payload, list):
        payload = {"dividends": payload}
    if not isinstance(payload, dict):
        raise EventInputError([_whole(msg("events.input.not_object"))])
    errors = [_whole(msg("events.input.unknown_top_field"), name)
              for name in payload if name not in ("dividends", "none")]
    items, ranges = payload.get("dividends", []), payload.get("none", [])
    if not isinstance(items, list) or not isinstance(ranges, list) or not (items or ranges):
        errors.append(_whole(msg("supplement.input.dividends_empty"), "dividends"))
    elif len(items) + len(ranges) > MAX_ITEMS:
        errors.append(_whole(msg("events.input.too_many", max=MAX_ITEMS,
                                 count=len(items) + len(ranges)), "dividends"))
    if errors:
        raise EventInputError(errors)
    warnings = [_whole(msg("events.input.escapes_repaired", count=repaired))] if repaired else []
    return ([_dividend(index, item) for index, item in enumerate(items, 1)],
            [_none(index, item) for index, item in enumerate(ranges, 1)], warnings)


class _Series:
    """What a preview compares one code's entries with, read once."""

    def __init__(self, s, item, security):
        self.item, self.calendar = item, security.calendar or "XNYS"
        self.currency = (security.currency or "").upper() or None
        self.yahoo = yahoo_dividends(s, item.id)
        self.splits = splits(s, item.id)
        self.first, self.last = s.execute(
            select(func.min(LongPriceBar.session_date), func.max(LongPriceBar.session_date))
            .where(LongPriceBar.cache_id == item.id, LongPriceBar.status == "VALID")).one()
        self.gaps = find_gaps(sorted(self.yahoo.items()))

    def closes(self, s, days):
        return dict(s.execute(
            select(LongPriceBar.session_date, LongPriceBar.close)
            .where(LongPriceBar.cache_id == self.item.id, LongPriceBar.status == "VALID",
                   LongPriceBar.close > 0, LongPriceBar.session_date.in_(days))).all())

    def typical(self, day):
        """Median of the two Yahoo dividends before ``day`` and the two after it."""
        earlier = [amount for d, amount in sorted(self.yahoo.items()) if d < day][-2:]
        later = [amount for d, amount in sorted(self.yahoo.items()) if d > day][:2]
        return statistics.median(earlier + later) if earlier or later else None


def _reject(entry, field, message):
    entry["issues"].append({"field": field, "message": message})
    entry["status"] = "rejected"


def _plain(value):
    """A saved decimal as written in messages: 0.3, not 0.300000000000."""
    return format(Decimal(str(value)).normalize(), "f")


def _compare(entry, data, close):
    """Status and warnings of one well-formed entry of a saved series."""
    day = entry["ex_date"]
    factor = split_after(data.splits, day)
    adjusted = entry["amount"] / factor
    window = neighbours(day, data.calendar) or []
    nearby = [{"date": d, "amount": data.yahoo[d]} for d in window if d in data.yahoo and d != day]
    same_day = data.yahoo.get(day)
    entry.update(adjusted_amount=adjusted, split_factor=factor, yahoo_amount=same_day,
                 yahoo_nearby=nearby, close=close)
    if same_day:
        close_enough = abs(adjusted - same_day) <= max(same_day * SAME_SHARE, SAME_AMOUNT)
        entry["status"] = "same" if close_enough else "conflict"
        if not close_enough:
            entry["conflict"] = msg("supplement.conflict.same_day", amount=_plain(same_day))
    elif entry["kind"] == "regular" and nearby:
        entry["status"] = "conflict"
        entry["conflict"] = msg("supplement.conflict.nearby", sessions=WINDOW,
                                dates=[str(item["date"]) for item in nearby])
    else:
        entry["status"] = "new"
    warn = entry["warnings"]
    if entry["uncertain"]:
        warn.append({"field": "uncertain", "message": msg("events.input.uncertain")})
    typical = data.typical(day) if entry["kind"] == "regular" else None
    if typical and not LOW * typical <= adjusted <= HIGH * typical:
        warn.append({"field": "amount", "message": msg("supplement.warning.amount_unusual",
                                                       typical=_plain(typical))})
    if close and adjusted > CLOSE_SHARE * close:
        warn.append({"field": "amount", "message": msg("supplement.warning.above_close",
                                                       close=_plain(close))})
    if factor != 1:
        warn.append({"field": "amount", "message": msg("supplement.warning.split_after",
                                                       factor=_plain(factor))})
    entry["in_gap"] = any(gap["after"] < day < gap["before"] for gap in data.gaps)
    if not entry["in_gap"]:
        warn.append({"field": "ex_date", "message": msg("supplement.warning.outside_gap")})


def preview(s, text):
    """The checked entries and counts of a paste; nothing is written."""
    try:
        entries, ranges, warnings = parse(text)
    except EventInputError as exc:
        return {"valid": False, "errors": exc.errors, "warnings": [], "items": [], "none": [],
                "counts": dict.fromkeys((*STATUSES, "none"), 0)}
    symbols = {entry["symbol"] for entry in (*entries, *ranges) if entry.get("symbol")}
    series = {item.symbol: _Series(s, item, security) for item, security in s.execute(
        select(LongPriceSeries, Security).join(Security, Security.id == LongPriceSeries.security_id)
        .where(LongPriceSeries.symbol.in_(symbols)))}
    saved = {(row.symbol, row.ex_date): row.id for row in s.scalars(
        select(DividendSupplement).where(DividendSupplement.symbol.in_(symbols)))}
    wanted = defaultdict(set)
    for entry in entries:
        if entry["status"] is None and entry["symbol"] in series:
            wanted[entry["symbol"]].add(entry["ex_date"])
    closes = {symbol: series[symbol].closes(s, days) for symbol, days in wanted.items()}
    seen = {}
    for entry in entries:
        if entry["status"] is not None:
            continue
        data, day = series.get(entry["symbol"]), entry["ex_date"]
        if data is None:
            _reject(entry, "ticker", msg("supplement.input.not_saved", ticker=entry["ticker"]))
        elif data.first is None or not data.first <= day <= data.last:
            _reject(entry, "ex_date", msg("supplement.input.outside_saved",
                                          first=data.first, last=data.last))
        elif day not in closes[entry["symbol"]] or neighbours(day, data.calendar) is None:
            _reject(entry, "ex_date", msg("supplement.input.not_a_session", date=day))
        elif data.currency and entry["currency"] != data.currency:
            _reject(entry, "currency", msg("supplement.input.currency_differs",
                                           currency=data.currency))
        elif (other := seen.get((entry["symbol"], day))) is not None:
            _reject(entry, "ex_date", msg("supplement.input.duplicate", other=other))
        else:
            seen[(entry["symbol"], day)] = entry["index"]
            _compare(entry, data, closes[entry["symbol"]].get(day))
            entry["replaces"] = saved.get((entry["symbol"], day))
    for entry in ranges:
        if entry["status"] == "accepted" and entry["symbol"] not in series:
            _reject(entry, "ticker", msg("supplement.input.not_saved", ticker=entry["ticker"]))
    counts = {status: sum(1 for entry in entries if entry["status"] == status)
              for status in STATUSES}
    counts["none"] = sum(1 for entry in ranges if entry["status"] == "accepted")
    return {"valid": True, "errors": [], "warnings": warnings, "items": entries, "none": ranges,
            "counts": counts}


def save(s, text, language):
    """Save the new entries and accepted none ranges of a paste as one import.

    A new entry replaces a saved row of the same code and day. Raises UserError when
    the document is malformed or nothing in it can be saved."""
    checked = preview(s, text)
    if not checked["valid"]:
        raise EventInputError(checked["errors"])
    new = [entry for entry in checked["items"] if entry["status"] == "new"]
    ranges = [entry for entry in checked["none"] if entry["status"] == "accepted"]
    if not new and not ranges:
        raise UserError("supplement.nothing_to_save")
    record = SupplementImport(kind=KIND, language=language, text=text, counts=checked["counts"],
                              created_at=now())
    s.add(record)
    s.flush()
    for entry in new:
        values = {"import_id": record.id, "symbol": entry["symbol"], "ex_date": entry["ex_date"],
                  "amount": entry["amount"], "currency": entry["currency"],
                  "pay_date": entry["pay_date"], "kind": entry["kind"], "source": entry["source"],
                  "url": entry["url"], "uncertain": entry["uncertain"], "note": entry["note"],
                  "enabled": True, "created_at": record.created_at}
        s.execute(insert(DividendSupplement).values(id=uid(), **values)
                  .on_conflict_do_update(constraint="uq_dividend_supplement_day", set_=values))
    for entry in ranges:
        s.add(SupplementNone(import_id=record.id, kind=KIND, symbol=entry["symbol"],
                             from_date=entry["from"], to_date=entry["to"],
                             source=entry["source"], url=entry["url"], note=entry["note"]))
    s.flush()
    return {"import": import_view(s, record), "saved": len(new),
            "replaced": sum(1 for entry in new if entry.get("replaces")), "none": len(ranges)}


def _row_view(row, verdict):
    return {"id": row.id, "import_id": row.import_id, "symbol": row.symbol,
            "ex_date": row.ex_date, "amount": row.amount, "currency": row.currency,
            "adjusted_amount": verdict["amount"] if verdict else None,
            "pay_date": row.pay_date, "kind": row.kind, "source": row.source, "url": row.url,
            "uncertain": row.uncertain, "note": row.note, "enabled": row.enabled,
            "created_at": row.created_at,
            "state": "disabled" if not row.enabled else verdict["state"] if verdict
            else "not_a_session"}


def saved_rows(s, symbol=None):
    """Saved rows with their state now: used, covered by Yahoo, not a session or disabled."""
    query = select(DividendSupplement).order_by(DividendSupplement.symbol,
                                                DividendSupplement.ex_date)
    if symbol:
        query = query.where(DividendSupplement.symbol == key(symbol))
    by_symbol = defaultdict(list)
    for row in s.scalars(query):
        by_symbol[row.symbol].append(row)
    series = {item.symbol: item for item in s.scalars(
        select(LongPriceSeries).where(LongPriceSeries.symbol.in_(by_symbol)))}
    result = []
    for code, rows in by_symbol.items():
        verdicts = judge(s, series[code], rows) if code in series else {}
        result.extend(_row_view(row, verdicts.get(row.id)) for row in rows)
    counts = defaultdict(int)
    for row in result:
        counts[row["state"]] += 1
    return {"used": used(s, KIND), "rows": result, "counts": dict(counts)}


def _row(s, row_id):
    row = s.get(DividendSupplement, row_id, with_for_update=True)
    if row is None:
        raise NotFoundError("supplement.row_not_found")
    return row


def set_row_enabled(s, row_id, enabled):
    row = _row(s, row_id)
    row.enabled = enabled
    s.flush()
    return {"id": row.id, "enabled": row.enabled}


def delete_row(s, row_id):
    s.delete(_row(s, row_id))
    s.flush()
    return {"id": row_id, "deleted": True}


def filled_prompt(s, language, choice):
    """The dividends template with ``{{gaps}}`` replaced by one line per gap of one batch.

    ``choice`` gives the codes the list is narrowed to (``symbols``), the statuses shown,
    ``base`` and ``flipped`` ids (``iirp.supplement.choice``) and the ``batch`` number."""
    from iirp.supplement.choice import BATCH_FIELDS, pick
    from iirp.supplement.gaps import report
    from iirp.supplement.prompts import DIVIDENDS, GAP_LINE, GAP_SEPARATOR, template_text

    template = template_text(s, KIND, language)
    part = pick(report(s, choice.get("symbols"))["gaps"], choice, "suspected_missing",
                DIVIDENDS.batch)
    separator = GAP_SEPARATOR[language]
    lines = [GAP_LINE[language].format(
        symbol=gap["symbol"], name=gap["name"], after=gap["after"], before=gap["before"],
        cadence=round(gap["cadence_days"]), missing=gap["missing"],
        expected=separator.join(day.strftime("%Y-%m") for day in gap["expected"]))
        for gap in part["items"]]
    return {"language": language, "text": template.replace("{{gaps}}", "\n".join(lines)),
            "gaps": len(lines), "missing": sum(gap["missing"] for gap in part["items"]),
            "symbols": len({gap["symbol"] for gap in part["items"]}),
            "placeholder_missing": "{{gaps}}" not in template,
            **{key: part[key] for key in BATCH_FIELDS}}
