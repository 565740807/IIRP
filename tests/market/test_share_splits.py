"""What the splits saved on the daily bars did to share counts: a spin-off is saved as one too."""
from datetime import date
from decimal import Decimal

import pytest
from iirp.checkup import compute
from iirp.db import session
from iirp.market.split_reads import saved_splits, share_splits
from iirp.models import (
    Issuer,
    LongPriceBar,
    LongPriceSeries,
    Security,
    SecXbrlConcept,
    SecXbrlFact,
    SecXbrlFiling,
)

from tests.market.test_market_lifecycle import clean_market, market_database  # noqa: F401

TODAY = date(2026, 12, 8)
HONEYWELL = "0000773840"


def stock(s, symbol, cik, *splits):
    """A long-term series whose bars carry only the (day, ratio) ``splits``."""
    s.add(Issuer(id=cik, name=symbol))
    security = Security(symbol=symbol, name=symbol, instrument="EQUITY", issuer_id=cik)
    s.add(security)
    s.flush()
    series = LongPriceSeries(symbol=symbol, security_id=security.id, retain_from=date(2016, 1, 4),
                             start_date=date(2016, 1, 4), end_date=TODAY, complete_through=TODAY)
    s.add(series)
    s.flush()
    s.add_all([LongPriceBar(cache_id=series.id, session_date=day, open=10, high=10, low=10, close=10,
                            splits=Decimal(ratio), status="VALID") for day, ratio in splits])


def covers(s, cik, *counts):
    """The company's kept cover-page counts: (day, count)."""
    concept = SecXbrlConcept(taxonomy="dei", name="EntityCommonStockSharesOutstanding", unit="shares")
    s.add(concept)
    s.flush()
    for number, (day, count) in enumerate(counts):
        filing = SecXbrlFiling(cik=cik, accession=f"A-{number}", form="10-Q", filed=day)
        s.add(filing)
        s.flush()
        s.add(SecXbrlFact(cik=cik, concept_id=concept.id, period_end=day, days=0, filing_id=filing.id,
                          value=count))
    s.flush()


def dilution(splits, prior, latest):
    points = [{"value": float(count), "end": str(day), "filed": str(day)} for day, count in (prior, latest)]
    return compute.financial_facts({"ttm": {}, "shares_prior": points[0], "shares": points[1]},
                                   splits, TODAY)["dilution"][0]


def test_a_spin_off_leaves_a_count_and_a_split_multiplies_it():
    with session() as s, s.begin():
        stock(s, "FDX", "0001048911", (date(2026, 6, 1), "1.241"))
        stock(s, "KLAC", "0000319201", (date(2026, 6, 12), "10"))
        found, saved = share_splits(s, ["FDX", "KLAC", "NONE"]), saved_splits(s, ["FDX"])
    before = date(2026, 5, 1)
    assert found["FDX"].factor(before) == 1 and saved["FDX"].factor(before) == Decimal("1.241")
    assert found["KLAC"].factor(before) == 10 and "NONE" not in found
    # FedEx's cover pages a year apart: 0.7% fewer shares, not 20%.
    change = dilution(found["FDX"], (date(2025, 9, 16), 235955461), (date(2026, 10, 26), 234199353))
    assert change == pytest.approx(-0.00744, abs=1e-5)


def test_a_consolidation_on_a_spin_offs_day_is_read_from_the_companys_counts():
    split = (date(2026, 6, 29), "0.9535")
    counts = ((date(2026, 3, 31), 633653119), (date(2026, 6, 30), 316940010), (date(2026, 9, 30), 317358518))
    with session() as s, s.begin():
        stock(s, "HON", HONEYWELL, split)
        assert share_splits(s, ["HON"])["HON"].splits == ((split[0], Decimal(split[1])),)
        covers(s, HONEYWELL, *counts)
        found = share_splits(s, ["HON"])["HON"]
    assert found.splits == ((split[0], Decimal("0.5")),)
    change = dilution(found, (date(2025, 9, 30), 634887208), counts[-1])
    assert change == pytest.approx(317358518 / 317443604 - 1)
