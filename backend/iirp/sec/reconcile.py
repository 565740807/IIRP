"""Durable daily-index reconciliation for dates the live feed cannot prove covered."""
from datetime import date, timedelta

from sqlalchemy import select

from iirp.analysis.calendar import ET
from iirp.models import Batch, CoverageSegment, SourcePoll


def business_days(start, end):
    from pandas.tseries.holiday import USFederalHolidayCalendar

    holidays = {value.date() for value in USFederalHolidayCalendar().holidays(start=start, end=end)}
    return {start + timedelta(days=offset) for offset in range((end - start).days + 1)
            if (start + timedelta(days=offset)).weekday() < 5
            and start + timedelta(days=offset) not in holidays}


def missed_windows(previous, stamp, windows):
    """The poll owner retains outage dates even after its success watermark advances."""
    windows = list(windows)
    if previous and stamp - previous > timedelta(hours=3):
        windows.append([str(previous.astimezone(ET).date()), str(stamp.astimezone(ET).date())])
    merged = []
    for start, end in sorted(windows):
        if merged and date.fromisoformat(start) <= date.fromisoformat(merged[-1][1]) + timedelta(days=1):
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return merged


def missing_days(s, options, preferences, current):
    from iirp.jobs.batches import scope_range

    first, _ = scope_range({"kind": "sec_history", "history_months": preferences["history_months"]})
    last = current.astimezone(ET).date() - timedelta(days=1)
    segments = list(s.scalars(select(CoverageSegment).where(
        CoverageSegment.provider == "sec", CoverageSegment.kind == "ownership_index",
        CoverageSegment.status == "COMPLETE", CoverageSegment.end_date >= first)))
    # Older installations have no durable outage ledger. Prove their unindexed
    # dates once; a healthy live poll does not add a daily-index request forever.
    if "sec_daily_bootstrap_end" not in options and segments:
        options["sec_daily_bootstrap_start"] = str(min(row.start_date for row in segments))
        options["sec_daily_bootstrap_end"] = str(last)
    windows = []
    if options.get("sec_daily_bootstrap_start"):
        windows.append([options["sec_daily_bootstrap_start"], options["sec_daily_bootstrap_end"]])
    poll = s.get(SourcePoll, "sec_latest")
    if poll:
        windows.extend((poll.last_result or {}).get("missed_index_windows", []))
    desired = set()
    for start, end in windows:
        begin, finish = max(first, date.fromisoformat(start)), min(last, date.fromisoformat(end))
        if begin <= finish:
            desired |= business_days(begin, finish)
    for row in segments:
        scan = row.details.get("scan", {})
        if scan.get("mode") == "daily" and scan.get("scanned_indexes"):
            # Explicit non-contiguous daily requests do not prove intervening dates.
            covered = {date.fromisoformat(item["date"]) for item in scan["scanned_indexes"]
                       if item.get("date") and (item.get("as_of") or "") >= item.get("required_through", item["date"])}
            desired -= covered
        else:
            desired = {day for day in desired if not row.start_date <= day <= row.end_date}
    return sorted(desired, reverse=True)


def schedule_missing_days(s, options, preferences, current, request_id):
    """Publish one ordinary bounded history chain; terminal gaps never block history."""
    from iirp.jobs.batches import _create
    from iirp.jobs.schedule import _history_candidates, _history_waiting
    from iirp.messages import msg

    if not preferences.get("automatic_history", True):
        return False
    pending_id = options.pop("sec_daily_pending_batch", None)
    pending = s.get(Batch, pending_id) if pending_id else None
    attempts = dict(options.get("sec_daily_attempts", {}))

    def waiting(batch):
        if _history_waiting(s, batch):
            options["sec_daily_pending_batch"] = batch.id
            return True
        week = batch.created_at.astimezone(ET).strftime("%G-W%V")
        for day in batch.params["index_dates"]:
            attempts[day] = max(attempts.get(day, ""), week)
        options["sec_daily_attempts"] = dict(attempts)
        return False

    if pending and waiting(pending):
        return True
    for batch in _history_candidates(s, options, daily=True):
        if (not pending or batch.id != pending.id) and waiting(batch):
            return True
        options["sec_daily_checked_through"] = [batch.created_at.isoformat(), batch.id]
    missing = missing_days(s, options, preferences, current)
    options["sec_daily_attempts"] = {str(day): attempts[str(day)] for day in missing if str(day) in attempts}
    week = current.astimezone(ET).strftime("%G-W%V")
    dates = [str(day) for day in missing if attempts.get(str(day)) != week]
    if not dates:
        return False
    batch, _ = _create(s, {"kind": "sec_history", "request_id": request_id + ":daily-indexes",
        "purpose": msg("sec.purpose.history"), "start_date": min(dates), "end_date": max(dates),
        "history_months": preferences["history_months"], "daily_indexes": True, "index_dates": dates},
        trigger="automatic", policy_key="sec")
    options["sec_daily_pending_batch"] = batch.id
    return True
