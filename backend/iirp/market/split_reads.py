"""The splits saved for a set of codes, as ``iirp.market.splits.Saved``: as the bars were adjusted
(``saved_splits``, for prices) or as they changed the shares held (``share_splits``, for counts)."""

from collections import defaultdict
from decimal import Decimal

from sqlalchemy import select

from iirp.market.splits import Saved, as_shares, counted_factor
from iirp.models import (
    LongPriceBar,
    LongPriceSeries,
    Security,
    SecXbrlConcept,
    SecXbrlFact,
    has_split,
    now,
)


def held_factor(s, symbol, day, ratio) -> Decimal:
    """What a split saved on ``day`` did to a count of the code's shares (``counted_factor``).
    The company's cover-page counts either side, from the kept SEC facts, are read only for a
    ratio that does not tell: below 1 and no simple fraction. A guest does not read those facts
    (they name watched companies), so theirs stays the ratio."""
    from iirp.access import for_guest

    if ratio >= 1 or as_shares(ratio) or for_guest():
        return counted_factor(ratio, None, None)
    counts = (select(SecXbrlFact.value)
              .join(SecXbrlConcept, SecXbrlConcept.id == SecXbrlFact.concept_id)
              .join(Security, Security.issuer_id == SecXbrlFact.cik)
              .where(Security.symbol == symbol, SecXbrlConcept.taxonomy == "dei",
                     SecXbrlConcept.name == "EntityCommonStockSharesOutstanding"))
    end = SecXbrlFact.period_end
    before = s.scalar(counts.where(end < day).order_by(end.desc()).limit(1))
    after = s.scalar(counts.where(end >= day).order_by(end).limit(1))
    return counted_factor(ratio, before, after)


def saved_splits(s, symbols) -> dict[str, Saved]:
    """Code (provider form, e.g. BRK-B) → its saved splits: from its long-term series when it has
    bars, else from its unexpired 24-hour cache. A code with neither is left out. Of the bars,
    only those that carry a split are read (``has_split``). A guest reads no series kept only for
    the owner (``long_prices.owner_only``), and the guests' caches (``cache_models``): adjusting
    by either would name a watched code."""
    from iirp.access import for_guest
    from iirp.market.cache import cache_models
    from iirp.market.long_prices import owner_only

    wanted = sorted({symbol for symbol in symbols if symbol})
    series, (cache, cache_bar) = LongPriceSeries, cache_models()
    sources = (
        (LongPriceBar, series.symbol, select(series.id, series.symbol, series.start_date)
         .where(series.start_date.is_not(None))),
        (cache_bar, Security.symbol, select(cache.id, Security.symbol, cache.start_date)
         .join(Security, Security.id == cache.security_id)
         .where(cache.expires_at > now())),
    )
    found: dict[str, Saved] = {}
    for model, symbol_column, statement in sources:
        missing = [symbol for symbol in wanted if symbol not in found]
        if not missing:
            break
        caches = {cache_id: (symbol, since) for cache_id, symbol, since
                  in s.execute(statement.where(symbol_column.in_(missing)))}
        if model is LongPriceBar and caches and for_guest():
            hidden = owner_only(s, [symbol for symbol, _ in caches.values()])
            caches = {key: value for key, value in caches.items()
                      if value[0].upper() not in hidden}
        if not caches:
            continue
        splits = defaultdict(list)
        for cache_id, day, ratio in s.execute(
                select(model.cache_id, model.session_date, model.splits)
                .where(model.cache_id.in_(sorted(caches)), has_split(model))
                .order_by(model.cache_id, model.session_date)):
            splits[cache_id].append((day, Decimal(ratio)))
        for cache_id, (symbol, since) in sorted(caches.items()):
            found.setdefault(symbol, Saved(since, tuple(splits[cache_id])))
    return found


def share_splits(s, symbols) -> dict[str, Saved]:
    """``saved_splits`` with each ratio as it changed a count of shares (``held_factor``): a
    spin-off, which the bars are adjusted by, is 1."""
    return {symbol: Saved(saved.since, tuple(
                (day, held_factor(s, symbol, day, ratio)) for day, ratio in saved.splits))
            for symbol, saved in saved_splits(s, symbols).items()}
