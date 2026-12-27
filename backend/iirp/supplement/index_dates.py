"""Announcement dates of index additions and removals, pasted from an AI and matched.

The saved membership (``iirp.market.membership``) dates each change on the day it took
effect (intervals from the public dataset) or on the day a weekly list showing it was
saved, up to a week later. Neither is the announcement. Every addition (an interval
opening after the index's ``known_from``) and every removal (an interval closing) is a
change; a ticker change (one interval closed and another opened on one day in one index
with one CIK) is neither. A change without a saved announcement is ``missing``, one with
a saved row ``filled``.

    {"changes": [{"index": "sp500", "ticker": "ABC", "action": "add",
                  "announced_on": "2024-03-01", "announced_session": "post",
                  "effective_on": "2024-03-18", "source": "Publisher",
                  "url": "https://...", "uncertain": false, "note": "optional"}]}

An entry matches the change of the same index, ticker and action whose date is within
``MATCH_DAYS`` of its ``effective_on``; a list date that is the day a weekly list was
saved may also trail it by up to ``OBSERVED_LAG`` more days. Each entry gets one status.
``new``: no saved announcement for the change, saved. ``same``: the saved one has the
same day, not saved again. ``conflict``: the saved one has another day; saving replaces
it. ``rejected``: a malformed field, no change to match, announced after the effective
day, or a change another entry already matched. Warnings never block saving. Nothing here
changes ``index_membership``.
"""
from collections import defaultdict
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from iirp.analysis.calendar import sessions
from iirp.events.input import EventInputError, _day, _flag, _json
from iirp.market.membership import INDEXES, key, known_from, ticker_changes
from iirp.messages import NotFoundError, UserError, msg
from iirp.models import (
    IndexAnnouncement,
    IndexConstituent,
    IndexMembership,
    Security,
    SupplementImport,
    now,
    uid,
)
from iirp.supplement.dividends import MAX_ITEMS, MAX_TEXT, _common, _reject, _whole
from iirp.supplement.imports import import_view
from iirp.supplement.kinds import used

KIND = "index_dates"
FIELDS = ("index", "ticker", "action", "announced_on", "announced_session", "effective_on",
          "source", "url", "uncertain", "note")
ACTIONS = ("add", "remove")
SESSIONS = ("pre", "intraday", "post", "unknown")
GAP_STATUSES = ("missing", "filled")
STATUSES = ("new", "same", "conflict", "rejected")
# A list date is the effective day (from the public dataset) or the day a weekly list
# showing the change was saved (``observed``).
EFFECTIVE, OBSERVED = "effective", "observed"
# An entry matches a change dated within this many days of its effective day.
MATCH_DAYS = 10
# A weekly list shows a change up to a week after it takes effect, so an observed date
# may also be this many days later than the effective day.
OBSERVED_LAG = 7
# Warnings: announced more than this many days before the effective day; an effective day
# more than this many sessions from the list date (after the observed lag).
EARLY_DAYS = 30
FAR_SESSIONS = 3
# Saved row states: read by ``announcement``, turned off, or its change no longer listed.
USED, DISABLED, NO_CHANGE = "used", "disabled", "no_change"


def _recorded_from(rows):
    """The first day weekly lists were saved: the first day of any observed interval.

    One job saves the lists of both indexes, so either index's first observed interval
    marks the start; None before any."""
    return min((row.joined_on for row in rows if row.source == OBSERVED), default=None)


def _date_kind(row, day, recorded) -> str:
    """Whether a list date is the effective day or the day a list showing it was saved.

    An imported interval's dates come from the dataset, except a removal on or after the
    first saved list: that end was recorded from the lists."""
    if row.source != "imported":
        return OBSERVED
    return EFFECTIVE if recorded is None or day < recorded else OBSERVED


def changes(s) -> list[dict]:
    """Every addition and removal of the saved membership, with its saved announcement."""
    rows = list(s.scalars(select(IndexMembership)))
    starts = {index: known_from(s, index) for index in INDEXES}
    skipped = ticker_changes(rows)
    recorded = _recorded_from(rows)
    saved = {(row.membership_id, row.action): row for row in s.scalars(select(IndexAnnouncement))}
    tickers = {row.ticker for row in rows}
    names = dict(s.execute(select(Security.symbol, Security.name)
                           .where(Security.symbol.in_(tickers))).all())
    names.update({(index, ticker): name for index, ticker, name in s.execute(
        select(IndexConstituent.index_name, IndexConstituent.ticker, IndexConstituent.name))})
    found = []
    for row in rows:
        start = starts.get(row.index_name)
        ends = []
        if start is not None and row.joined_on > start:
            ends.append(("add", row.joined_on))
        if row.removed_on is not None:
            ends.append(("remove", row.removed_on))
        for action, day in ends:
            if (action, row.id) in skipped:
                continue
            announced = saved.get((row.id, action))
            found.append({
                "id": f"{row.id}:{action}", "membership_id": row.id, "index_name": row.index_name,
                "ticker": row.ticker, "action": action, "list_date": day,
                "list_date_kind": _date_kind(row, day, recorded), "year": day.year,
                "name": names.get((row.index_name, row.ticker)) or names.get(row.ticker),
                "status": "filled" if announced else "missing",
                "announced_on": announced.announced_on if announced else None,
                "saved_id": announced.id if announced else None})
    found.sort(key=lambda change: (change["index_name"], change["ticker"], change["action"]))
    found.sort(key=lambda change: change["list_date"], reverse=True)
    found.sort(key=lambda change: GAP_STATUSES.index(change["status"]))
    return found


def summary(found) -> dict:
    """Changes and tickers in all and per status."""
    def count(items):
        return {"changes": len(items), "symbols": len({change["ticker"] for change in items})}

    return {**count(found), "by_status": {
        status: count([change for change in found if change["status"] == status])
        for status in GAP_STATUSES}}


def report(s, index=None, action=None, year=None, symbols=None) -> dict:
    """The changes matching the filters, their summary and the years with any change.

    ``symbols`` keeps only those tickers in their compared form; ``filter`` then lists them
    once each in the given order and the ones without any change listed."""
    found = changes(s)
    years = sorted({change["year"] for change in found}, reverse=True)
    codes = list(dict.fromkeys(key(code) for code in symbols or () if code.strip()))
    found = [change for change in found
             if (index is None or change["index_name"] == index)
             and (action is None or change["action"] == action)
             and (year is None or change["year"] == year)
             and (not codes or change["ticker"] in codes)]
    listed = {change["ticker"] for change in found}
    return {"summary": summary(found), "gaps": found, "years": years,
            "filter": {"symbols": codes, "without_gaps": [c for c in codes if c not in listed]}
            if codes else None}


def _choice(item, field, values, issue, code):
    value = item.get(field)
    if value not in values:
        issue(field, msg(code, values=" / ".join(values), value=repr(value)))
        return None
    return value


def _entry(index, item):
    issues = []

    def issue(field, message):
        issues.append({"field": field, "message": message})

    if not isinstance(item, dict):
        issue(None, msg("events.input.item_not_object"))
        return {"index": index, "status": "rejected", "issues": issues, "warnings": []}
    entry = {"index": index, **_common(item, FIELDS, issue)}
    entry["index_name"] = _choice(item, "index", INDEXES, issue, "supplement.input.index_invalid")
    entry["action"] = _choice(item, "action", ACTIONS, issue, "supplement.input.action_invalid")
    entry["announced_session"] = _choice(item, "announced_session", SESSIONS, issue,
                                         "supplement.input.session_invalid")
    for field in ("announced_on", "effective_on"):
        entry[field], problem = _day(item.get(field))
        if problem:
            issue(field, problem)
    entry.update(uncertain=_flag(item.get("uncertain"), issue, "uncertain"),
                 status="rejected" if issues else None, issues=issues, warnings=[])
    return entry


def parse(text):
    """(entries, document warnings), or EventInputError for the document.

    Malformed entries are returned rejected with their problems, not raised."""
    if not isinstance(text, str) or not text.strip():
        raise EventInputError([_whole(msg("events.input.empty"))])
    if len(text.encode()) > MAX_TEXT:
        raise EventInputError([_whole(msg("events.input.too_large", kb=MAX_TEXT // 1024))])
    payload, repaired = _json(text)
    if isinstance(payload, list):
        payload = {"changes": payload}
    if not isinstance(payload, dict):
        raise EventInputError([_whole(msg("events.input.not_object"))])
    errors = [_whole(msg("events.input.unknown_top_field"), name)
              for name in payload if name != "changes"]
    items = payload.get("changes")
    if not isinstance(items, list) or not items:
        errors.append(_whole(msg("supplement.input.changes_empty"), "changes"))
    elif len(items) > MAX_ITEMS:
        errors.append(_whole(msg("events.input.too_many", max=MAX_ITEMS, count=len(items)),
                             "changes"))
    if errors:
        raise EventInputError(errors)
    warnings = [_whole(msg("events.input.escapes_repaired", count=repaired))] if repaired else []
    return [_entry(index, item) for index, item in enumerate(items, 1)], warnings


def _near(change, effective_on) -> bool:
    """Whether the effective day is within ``MATCH_DAYS`` of the change's list date; an
    observed list date may also trail it by up to ``OBSERVED_LAG`` more days."""
    lag = OBSERVED_LAG if change["list_date_kind"] == OBSERVED else 0
    return (change["list_date"] - timedelta(days=MATCH_DAYS + lag) <= effective_on
            <= change["list_date"] + timedelta(days=MATCH_DAYS))


def _distance(change, effective_on) -> int:
    """Sessions between the effective day and the list date, or the observed week before it."""
    lag = OBSERVED_LAG if change["list_date_kind"] == OBSERVED else 0
    first, last = change["list_date"] - timedelta(days=lag), change["list_date"]
    if first <= effective_on <= last:
        return 0
    low, high = sorted((effective_on, first if effective_on < first else last))
    return len(sessions(low + timedelta(days=1), high))


def _match(entry, candidates):
    """The change of the entry's index, ticker and action nearest its effective day."""
    near = [change for change in candidates if _near(change, entry["effective_on"])]
    return min(near, key=lambda change: abs((change["list_date"] - entry["effective_on"]).days),
               default=None)


def _compare(entry, change, saved):
    entry.update(change_id=change["id"], membership_id=change["membership_id"],
                 list_date=change["list_date"], list_date_kind=change["list_date_kind"],
                 name=change["name"])
    row = saved.get((change["membership_id"], change["action"]))
    entry["saved_announced_on"] = row.announced_on if row else None
    if row is None:
        entry["status"] = "new"
    elif row.announced_on == entry["announced_on"]:
        entry["status"] = "same"
    else:
        entry["status"] = "conflict"
        entry["replaces"] = row.id
        entry["conflict"] = msg("supplement.index.conflict", date=row.announced_on)
    warn = entry["warnings"]
    if entry["uncertain"]:
        warn.append({"field": "uncertain", "message": msg("events.input.uncertain")})
    early = (entry["effective_on"] - entry["announced_on"]).days
    if early > EARLY_DAYS:
        warn.append({"field": "announced_on", "message": msg("supplement.index.early",
                                                             days=early, max=EARLY_DAYS)})
    far = _distance(change, entry["effective_on"])
    if far > FAR_SESSIONS:
        warn.append({"field": "effective_on", "message": msg(
            "supplement.index.effective_far", sessions=far, date=change["list_date"],
            kind=msg(f"supplement.index.date_kind.{change['list_date_kind']}"))})


def preview(s, text):
    """The checked entries and counts of a paste; nothing is written."""
    try:
        entries, warnings = parse(text)
    except EventInputError as exc:
        return {"valid": False, "errors": exc.errors, "warnings": [], "items": [],
                "counts": dict.fromkeys(STATUSES, 0)}
    by_change = defaultdict(list)
    for change in changes(s):
        by_change[(change["index_name"], change["ticker"], change["action"])].append(change)
    saved = {(row.membership_id, row.action): row for row in s.scalars(select(IndexAnnouncement))}
    seen = {}
    for entry in entries:
        if entry["status"] is not None:
            continue
        candidates = by_change.get((entry["index_name"], entry["symbol"], entry["action"]), [])
        change = _match(entry, candidates)
        if change is None:
            dates = sorted(str(item["list_date"]) for item in candidates)
            _reject(entry, "effective_on", msg(
                "supplement.index.no_change_dates" if dates else "supplement.index.no_change",
                ticker=entry["ticker"], index=msg(f"supplement.index.name.{entry['index_name']}"),
                action=msg(f"supplement.index.action.{entry['action']}"), days=MATCH_DAYS,
                dates=dates))
        elif entry["announced_on"] > entry["effective_on"]:
            _reject(entry, "announced_on", msg("supplement.index.after_effective"))
        elif (other := seen.get(change["id"])) is not None:
            _reject(entry, "effective_on", msg("supplement.index.duplicate", other=other))
        else:
            seen[change["id"]] = entry["index"]
            _compare(entry, change, saved)
    counts = {status: sum(1 for entry in entries if entry["status"] == status)
              for status in STATUSES}
    return {"valid": True, "errors": [], "warnings": warnings, "items": entries, "counts": counts}


def save(s, text, language):
    """Save the new and conflicting entries of a paste as one import.

    A conflicting entry replaces the saved announcement of its change. Raises UserError
    when the document is malformed or nothing in it can be saved."""
    checked = preview(s, text)
    if not checked["valid"]:
        raise EventInputError(checked["errors"])
    chosen = [entry for entry in checked["items"] if entry["status"] in ("new", "conflict")]
    if not chosen:
        raise UserError("supplement.index.nothing_to_save")
    record = SupplementImport(kind=KIND, language=language, text=text, counts=checked["counts"],
                              created_at=now())
    s.add(record)
    s.flush()
    for entry in chosen:
        values = {"import_id": record.id, "index_name": entry["index_name"],
                  "ticker": entry["symbol"], "action": entry["action"],
                  "membership_id": entry["membership_id"], "announced_on": entry["announced_on"],
                  "announced_session": entry["announced_session"],
                  "effective_on": entry["effective_on"], "source": entry["source"],
                  "url": entry["url"], "uncertain": entry["uncertain"], "note": entry["note"],
                  "enabled": True, "created_at": record.created_at}
        s.execute(insert(IndexAnnouncement).values(id=uid(), **values)
                  .on_conflict_do_update(constraint="uq_index_announcement_change", set_=values))
    s.flush()
    return {"import": import_view(s, record), "saved": len(chosen),
            "replaced": sum(1 for entry in chosen if entry["status"] == "conflict")}


def saved_rows(s):
    """Saved announcements with their change's list date and their state now."""
    listed = {change["id"]: change for change in changes(s)}
    result = []
    for row in s.scalars(select(IndexAnnouncement).order_by(
            IndexAnnouncement.announced_on.desc(), IndexAnnouncement.index_name,
            IndexAnnouncement.ticker)):
        change = listed.get(f"{row.membership_id}:{row.action}")
        result.append({
            "id": row.id, "import_id": row.import_id, "index_name": row.index_name,
            "ticker": row.ticker, "action": row.action, "membership_id": row.membership_id,
            "list_date": change["list_date"] if change else None,
            "list_date_kind": change["list_date_kind"] if change else None,
            "announced_on": row.announced_on, "announced_session": row.announced_session,
            "effective_on": row.effective_on, "source": row.source, "url": row.url,
            "uncertain": row.uncertain, "note": row.note, "enabled": row.enabled,
            "created_at": row.created_at,
            "state": DISABLED if not row.enabled else USED if change else NO_CHANGE})
    counts = defaultdict(int)
    for row in result:
        counts[row["state"]] += 1
    return {"used": used(s, KIND), "rows": result, "counts": dict(counts)}


def _row(s, row_id):
    row = s.get(IndexAnnouncement, row_id, with_for_update=True)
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
    """The index dates template with ``{{gaps}}`` replaced by one line per change of a batch.

    ``choice`` gives the list's filters (``index``, ``action``, ``year``, ``symbols``), the
    statuses shown, ``base`` and ``flipped`` ids (``iirp.supplement.choice``) and the
    ``batch`` number."""
    from iirp.supplement.choice import BATCH_FIELDS, pick
    from iirp.supplement.prompts import (
        CHANGE_LINE,
        DATE_KIND,
        INDEX_DATES,
        INDEX_NAME,
        NAME,
        template_text,
    )

    template = template_text(s, KIND, language)
    listed = report(s, choice.get("index"), choice.get("action"), choice.get("year"),
                    choice.get("symbols"))["gaps"]
    part = pick(listed, choice, "missing", INDEX_DATES.batch)
    lines = [CHANGE_LINE[language][change["action"]].format(
        index=change["index_name"], index_name=INDEX_NAME[language][change["index_name"]],
        ticker=change["ticker"],
        name=NAME[language].format(name=change["name"]) if change["name"] else "",
        date=change["list_date"], kind=DATE_KIND[language][change["list_date_kind"]])
        for change in part["items"]]
    return {"language": language, "text": template.replace("{{gaps}}", "\n".join(lines)),
            "gaps": len(lines), "symbols": len({change["ticker"] for change in part["items"]}),
            "placeholder_missing": "{{gaps}}" not in template,
            **{key: part[key] for key in BATCH_FIELDS}}
