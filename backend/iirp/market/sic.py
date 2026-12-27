"""A sector approximated from a company's SEC SIC code (config/sic-sectors.toml).

Only for a company without a GICS or Yahoo sector (``iirp.market.classification``); the
result is marked as an approximation wherever it is shown. The narrowest range of the table
containing the code gives the sector; a code in no range has none.
"""

import re
import tomllib
from functools import lru_cache

from iirp.config import ROOT

RANGE = re.compile(r"(\d{4})-(\d{4})")


def check_sic_sectors(config: dict, sector_ids) -> list[tuple[int, int, str]]:
    """The ranges, narrowest first; each a known sector, and any two disjoint or nested."""
    problem = "config/sic-sectors.toml: "
    ranges = []
    for key, sector in config["ranges"].items():
        match = RANGE.fullmatch(key)
        if not match or int(match[1]) > int(match[2]):
            raise ValueError(problem + f"range {key!r} must be first-last four-digit codes")
        if sector not in sector_ids:
            raise ValueError(problem + f"{key}: unknown sector {sector!r}")
        ranges.append((int(match[1]), int(match[2]), sector))
    for index, (first, last, _) in enumerate(ranges):
        for other_first, other_last, _ in ranges[index + 1:]:
            disjoint = last < other_first or other_last < first
            nested = (first <= other_first and other_last <= last) or (
                other_first <= first and last <= other_last)
            if not disjoint and (not nested or (first, last) == (other_first, other_last)):
                raise ValueError(problem + f"{first}-{last} and {other_first}-{other_last} "
                                 "must be disjoint or nested")
    return sorted(ranges, key=lambda item: item[1] - item[0])


@lru_cache
def ranges() -> list[tuple[int, int, str]]:
    from iirp.analysis.sectors import sector_ids

    with (ROOT / "config/sic-sectors.toml").open("rb") as source:
        return check_sic_sectors(tomllib.load(source), set(sector_ids()))


def sic_sector(code: int | None) -> str | None:
    """The sector id the code is closest to, else None."""
    if code is None:
        return None
    return next((sector for first, last, sector in ranges() if first <= code <= last), None)
