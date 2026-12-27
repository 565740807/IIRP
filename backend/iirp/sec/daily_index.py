"""SEC daily indexes for company facts. Each round keeps its own quarter listings."""

import json
import logging
import re
from datetime import date, datetime, timedelta

import httpx

from iirp.sec import xbrl_facts
from iirp.sec.reconcile import business_days


def closed(day: date) -> bool:
    return not business_days(day, day)


def paused(result: dict | None, at: datetime) -> bool:
    until = (result or {}).get("index_paused_until")
    return bool(until and datetime.fromisoformat(until) > at)


def pause(result: dict | None, at: datetime) -> dict:
    until = at + timedelta(hours=xbrl_facts.config()["fetch"]["index_retry_hours"])
    return {**(result or {}), "index_paused_until": until.isoformat()}


def _listing(url: str, fetch_sec) -> set[date]:
    try:
        payload = fetch_sec(url)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code != 404:
            raise
        # A new quarter's directory may not exist yet.
        return set()
    try:
        items = json.loads(payload)["directory"]["item"]
        days = {date.fromisoformat(match[1]) for item in items
                if (match := re.fullmatch(r"master\.([0-9]{8})\.idx", item["name"]))}
        if days:
            return days
    except (ValueError, TypeError, KeyError):
        pass
    logging.warning("SEC daily index listing unreadable url=%s", url)
    return set()


def read(day: date, today: date, listings: dict[str, set[date]], fetch_sec,
         filers) -> set[str] | None:
    """Filing companies, an empty set for a closure, or None to wait for the next round."""
    if closed(day):
        return set()
    quarter = (day.month - 1) // 3 + 1
    base = f"https://www.sec.gov/Archives/edgar/daily-index/{day.year}/QTR{quarter}/"
    if base not in listings:
        listings[base] = _listing(base + "index.json", fetch_sec)
    days = listings[base]
    if day in days:
        return filers(fetch_sec(base + f"master.{day:%Y%m%d}.idx"))
    wait = xbrl_facts.config()["fetch"]["index_wait_days"]
    if days and (max(days) > day or (today - day).days > wait):
        return set()
    return None
