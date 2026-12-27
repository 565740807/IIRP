"""Share splits saved on daily bars, as a factor: how many of today's shares one share of an
earlier day became. Pure: callers read the splits (day, ratio) themselves, or with
``iirp.market.split_reads.saved_splits``.

Yahoo records some spin-offs as splits with a ratio that is not a whole number (GE's 1.253 in
2024). The saved bars are adjusted by those ratios too, so a price shown beside the bars is
divided by the same factor."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

# A quote's previous close and the saved close of that session agree to a fraction of a percent,
# or differ by an ex-dividend day's dividend. The smallest common split moves a price by a fifth.
OTHER_SHARES = Decimal("0.05")


def other_shares(close, previous, price) -> bool:
    """Whether a quote (its ``previous`` close and ``price``) is in other shares than ``close``,
    the saved close of the session before it: on a split's first day the quote is in the new
    shares, while the saved bars are adjusted with the evening's update. A previous close the
    source has not moved on yet is further from the price than the saved close, and is no split."""
    if not close or not previous or not price:
        return False
    close, previous, price = (Decimal(str(value)) for value in (close, previous, price))
    return (abs(previous / close - 1) > OTHER_SHARES
            and abs(price / previous - 1) < abs(price / close - 1))


def start_close(close, previous, price):
    """The close a quote's change starts from: the saved ``close``, or the quote's own
    ``previous`` close without one or when the quote is in other shares."""
    return previous if close is None or other_shares(close, previous, price) else close


def split_after(splits, day: date) -> Decimal:
    """The product of the split ratios saved after ``day``."""
    factor = Decimal(1)
    for split_day, ratio in splits:
        if split_day > day:
            factor *= ratio
    return factor


def as_shares(ratio: Decimal) -> tuple[int, int] | None:
    """A split ratio as new and old share counts (1.5 → 3 for 2, 0.0667 → 1 for 15); None for a
    ratio that is no simple fraction, such as a spin-off adjustment."""
    for old in range(1, 21):
        new = (ratio * old).to_integral_value()
        if new > 0 and abs(new / old - ratio) <= ratio * Decimal("1e-6"):
            return int(new), old
    return None


def share_factor(ratio: Decimal) -> Decimal:
    """What a saved split does to a company's own share count: its ratio, but 1 for a spin-off. A
    spin-off lowers the price and leaves the count, and Yahoo saves it as a split whose ratio is
    above 1 and no simple fraction; one below 1 is a consolidation, with or without a spin-off."""
    return ratio if ratio < 1 or as_shares(ratio) else Decimal(1)


def counted_factor(ratio: Decimal, before, after) -> Decimal:
    """``share_factor``, checked with the company's own share counts ``before`` and ``after`` the
    day (None when not known) where the ratio does not tell: a consolidation on a spin-off's day
    is saved as one ratio (Honeywell's 1 for 2 of 2026-06-29 as 0.9535). It is the whole
    consolidation (1 for 1 to 1 for 10) nearest to the counts, if they fit it within a tenth,
    unless the ratio itself is nearer."""
    factor = share_factor(ratio)
    if ratio >= 1 or as_shares(ratio) or not before or not after:
        return factor
    counted = Decimal(after) / Decimal(before)
    whole = min((Decimal(1) / old for old in range(1, 11)), key=lambda each: abs(counted / each - 1))
    off = abs(counted / whole - 1)
    return whole if off <= Decimal("0.1") and off < abs(counted / ratio - 1) else factor


@dataclass(frozen=True)
class Saved:
    """A code's saved splits, in day order, and the first day its saved bars cover."""
    since: date
    splits: tuple[tuple[date, Decimal], ...] = ()

    def factor(self, day: date) -> Decimal | None:
        """``split_after`` of ``day``; None before the saved bars, where a split is not known."""
        return split_after(self.splits, day) if day >= self.since else None

    def after(self, day: date) -> list[tuple[date, Decimal]]:
        """The splits saved after ``day``."""
        return [(split_day, ratio) for split_day, ratio in self.splits if split_day > day]
