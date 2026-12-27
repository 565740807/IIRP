"""Read-only ticker review from local identities and saved availability evidence."""

import re
from contextlib import nullcontext
from datetime import timedelta

from sqlalchemy import select

from iirp.access import for_guest
from iirp.aliases import code_key
from iirp.db import session
from iirp.insider.tickers import normalized_ticker
from iirp.market.cache import cache_models, fetch_audience
from iirp.market.long_prices import guest_hidden
from iirp.messages import UserError, decode, msg
from iirp.models import (
    IndexConstituent,
    Issuer,
    Job,
    LongPriceBar,
    LongPriceSeries,
    Security,
    SecurityIdentifier,
    now,
)
from iirp.models.insider import MULTI_CLASS

TOKEN = re.compile(r"[^\s,，;；]+")
SYMBOL = re.compile(r"[A-Z0-9^][A-Z0-9.^=\-]{0,19}\Z")
ALLOWED = {"ready", "needs_prices", "unknown"}
RECOGNIZED = {"VERIFIED", "NEEDS_REVIEW", "VERIFIED_MARKET"}
NO_DATA = {"market.identity_fields_missing", "market.no_data", "market.no_data_retry",
           "market.empty_response"}


def review(text, limit=20, db=None):
    tokens = list(TOKEN.finditer(text))
    codes = list(dict.fromkeys(code_key(token.group()) for token in tokens))
    if len(codes) > limit:
        raise UserError("analysis.tickers.limit", limit=limit)
    joins = []
    for i, first in enumerate(tokens):
        joined = first.group().upper()
        for last in tokens[i+1:]:
            # Delimiters explicitly separate stocks; only whitespace may be IME syllables.
            if any(char in ",，;；" for char in text[first.end():last.start()]):
                break
            joined += last.group().upper()
            if len(joined) > 20:
                break
            joins.append((first.start(), last.end(), code_key(joined)))
    candidates = set(codes) | {code for _, _, code in joins}
    variants = candidates | {code.replace("-", ".") for code in candidates}
    current = now()
    with nullcontext(db) if db is not None else session() as s:
        today = current.date()
        aliases = list(s.scalars(select(SecurityIdentifier).where(
            SecurityIdentifier.symbol.in_(variants), SecurityIdentifier.valid_from <= today,
            SecurityIdentifier.valid_to.is_(None) | (SecurityIdentifier.valid_to >= today))))
        alias_ids = [alias.security_id for alias in aliases]
        securities = list(s.scalars(select(Security).where(
            Security.symbol.in_(variants) | Security.id.in_(alias_ids))))
        by_code = {}
        for row in sorted(securities, key=lambda row: (row.status != "VERIFIED", row.id)):
            by_code.setdefault(code_key(row.symbol), row)
        by_id = {row.id: row for row in securities}
        for alias in aliases:
            if alias.security_id in by_id:
                code, candidate = code_key(alias.symbol), by_id[alias.security_id]
                previous = by_code.get(code)
                if previous is None or _verified_over(candidate, previous):
                    by_code[code] = candidate
        constituents = select(IndexConstituent).where(IndexConstituent.ticker.in_(variants))
        known = {code_key(row.ticker): row.name for row in s.scalars(constituents)}
        issuers = select(Issuer).where(
            Issuer.ticker.in_(variants) | Issuer.ticker.op("~")(MULTI_CLASS))
        for row in s.scalars(issuers):
            for token in TOKEN.findall(row.ticker):
                if code_key(token) in candidates:
                    known.setdefault(code_key(token), row.name)
        ids = list(by_id)
        long_bar = select(LongPriceBar.cache_id).where(
            LongPriceBar.cache_id == LongPriceSeries.id, LongPriceBar.status == "VALID",
            LongPriceBar.close.is_not(None))
        series = s.scalars(select(LongPriceSeries).where(
            LongPriceSeries.security_id.in_(ids), long_bar.exists())).all()
        # A guest reads the series kept only for the owner as absent, and their own caches.
        hidden = guest_hidden(s, series)
        priced = {row.security_id for row in series if row.symbol.upper() not in hidden}
        cache, cache_bar = cache_models()
        cached_bar = select(cache_bar.cache_id).where(
            cache_bar.cache_id == cache.id, cache_bar.status == "VALID",
            cache_bar.close.is_not(None))
        priced.update(s.scalars(select(cache.security_id).where(
            cache.security_id.in_(ids), cache.expires_at > current, cached_bar.exists())))
        empty_caches = set(s.scalars(select(cache.security_id).where(
            cache.security_id.in_(ids), cache.expires_at > current))) - priced
        identity = Job.target["security_id"].astext
        # The fetches that fill the reader's caches; the owner's own series' for the owner.
        fetches = ((Job.kind == "market_identity") | ((Job.kind == "market_history")
                                                       & fetch_audience()))
        if not for_guest():
            fetches |= Job.kind == "market_long_history"
        jobs = {row.target.get("security_id"): row for row in s.scalars(select(Job).where(
            fetches, identity.in_(set(ids)-priced), Job.updated_at >= current-timedelta(hours=24))
            .distinct(identity).order_by(identity, Job.updated_at.desc(), Job.id.desc()))}

        def item(code):
            security = by_code.get(code)
            name = known.get(code) or (security.name if security else "")
            job = jobs.get(security.id) if security else None
            unavailable = (security and security.id in empty_caches) or _no_data(job)
            status = "unknown"
            if not SYMBOL.fullmatch(code) or not normalized_ticker(code):
                status = "invalid"
            elif security and security.id not in priced and unavailable:
                status = "no_data"
            elif security and security.status in {"NEEDS_REVIEW", "VERIFIED_MARKET"}:
                status = "unsupported"
            elif security and security.id in priced:
                status = "ready"
            elif code in known or (security and security.status == "VERIFIED"):
                status = "needs_prices"
            canonical = code_key(security.symbol) if security else code
            return {"symbol": canonical, "name": name, "status": status,
                    "message": msg("analysis.tickers." + status, symbol=canonical)}

        items = list({row["symbol"]: row for row in map(item, codes)}.values())
        recognized = set(known) | {code for code, security in by_code.items()
            if security.status in RECOGNIZED or security.id in priced}
        suggestions = [{"parts": text[start:end], "symbol": code,
                        "replacement": text[:start]+code+text[end:],
                        "blocking": any(code_key(part) not in recognized
                                        for part in TOKEN.findall(text[start:end]))}
                       for start, end, code in joins
                       if code in recognized and SYMBOL.fullmatch(code)][:20]
    blocked = any(row["blocking"] for row in suggestions)
    return {"items": items, "suggestions": suggestions,
            "canonical": {code: item(code)["symbol"] for code in codes},
            "valid": bool(items) and not blocked and all(row["status"] in ALLOWED for row in items)}


def _verified_over(candidate, previous):
    """A verified security wins over an unverified one that shares the code."""
    return previous.status != "VERIFIED" and candidate.status == "VERIFIED"


def _no_data(job):
    """A recent identity or history job that saved reliable no-data evidence."""
    if job is None or job.status not in {"FAILED", "PARTIAL"}:
        return False
    return (decode(job.error) or {}).get("code") in NO_DATA
