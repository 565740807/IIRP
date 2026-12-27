"""Synthetic checkups (no worker runs in the browser suite): DEMO computed with every kind of
item (passing, below the bar, ranked in its sector, a small group), BANK a bank with its four
items not applicable and its financials not read, TEST covered and not computed yet; any other
company is not covered. Twenty quarters of history for DEMO, one of them a loss.

Every date is fixed (``DAY``), not taken from the clock's last session, so the page shows the
same dates on every clock: prices through 2026-10-07, the period to 2026-07-30 filed 2026-09-03,
quarters from 2021-11-13 to 2026-08-08."""
from datetime import date, timedelta

from iirp.checkup.models import CheckupFinancials, StockCheckup
from iirp.models import Issuer

DEMO, TEST = "0000000123", "0000000125"
# The bank is a company of its own, watched by no one and used by no other feature: opening a
# watched company's page marks it seen, which would clear the signals other features' tests read.
BANK = "0000000199"
DAY = date(2026, 10, 8)


def item(key, bar, compared, value, below, percentile=None, size=None, **dates):
    return {"key": key, "bar": bar, "compared": compared, "state": "ok", "value": value,
            "below": below, "percentile": percentile, "group_size": size, "reason": None,
            "end": dates.get("end"), "filed": dates.get("filed"), "session": dates.get("session")}


def missing(key, bar, compared, reason):
    return {"key": key, "bar": bar, "compared": compared, "state": "missing", "reason": reason}


def not_applicable(key, bar, compared):
    return {"key": key, "bar": bar, "compared": compared, "state": "not_applicable"}


def history(day):
    quarters = []
    for index in range(20):
        end = day - timedelta(days=91 * (20 - index) - 30)
        revenue = 9.0e9 + index * 2.5e8
        income = -4.2e8 if index == 6 else 1.1e9 + index * 4e7
        quarters.append({"end": str(end), "revenue": revenue, "net_income": income,
                         "cfo": income * 1.25 + 2e8, "shares": 1.62e9 - index * 4e6,
                         "debt_ratio": 0.58 + index * 0.004})
    return quarters


def seed(s, stamp, cutoff, securities):
    s.merge(Issuer(id=BANK, name="SYNTHETIC Checkup Bank"))
    s.flush()
    session = str(DAY - timedelta(days=1))
    period = {"end": str(DAY - timedelta(days=70)), "filed": str(DAY - timedelta(days=35))}
    demo = {
        "symbol": "DEMO", "sector": "information_technology", "sector_source": "sp500_gics",
        "member": True, "financial": False,
        "financials": {"status": "ok", "fetched_at": stamp.isoformat(),
                       "latest_filed": period["filed"], "shares_source": "cover"},
        "items": [
            item("net_income", "not_positive", None, 4.66e9, False, **period),
            item("cash_flow", "not_positive", None, 6.1e9, False, **period),
            item("accruals", "high", "sp500", -0.034, False, 0.31, 498, **period),
            item("dilution", "above", None, 0.121, True, **period),
            item("leverage", "high", "sector", 0.656, False, 0.62, 67, **period),
            item("gross_profit", "low", "sector", 0.074, True, 0.06, 67, **period),
            item("liquidity", "below", None, 4.82e8, False, session=session),
            item("momentum", "low", "sp500", 0.183, False, 0.64, 501, session=session),
            {**item("volatility", "high", "sp500", 0.0231, None, None, 12, session=session),
             "reason": "small_group"},
        ],
        "below": 2, "judged": 8, "history": history(DAY),
    }
    bank = {
        "symbol": "SYNB", "sector": "financials", "sector_source": "sp500_gics", "member": True,
        "financial": True, "financials": {"status": "new", "fetched_at": None,
                                          "latest_filed": None, "shares_source": None},
        "items": [missing("net_income", "not_positive", None, "not_read"),
                  not_applicable("cash_flow", "not_positive", None),
                  not_applicable("accruals", "high", "sp500"),
                  missing("dilution", "above", None, "not_read"),
                  not_applicable("leverage", "high", "sector"),
                  not_applicable("gross_profit", "low", "sector"),
                  item("liquidity", "below", None, 1.9e7, True, session=session),
                  missing("momentum", "low", "sp500", "short_history"),
                  missing("volatility", "high", "sp500", "short_history")],
        "below": 1, "judged": 1, "history": [],
    }
    for issuer, payload in ((DEMO, demo), (BANK, bank)):
        s.add(StockCheckup(issuer_id=issuer, symbol=payload["symbol"],
                           as_of=DAY - timedelta(days=1), computed_at=stamp,
                           payload={**payload, "as_of": session}))
    for issuer in (DEMO, BANK, TEST):
        s.add(CheckupFinancials(issuer_id=issuer, status="ok" if issuer == DEMO else "new",
                                values={}, attempted_at=stamp, failures=0,
                                due_at=stamp + timedelta(days=100)))
    return {"guest:/api/v1/checkup/{issuer_id}": {"path": {"issuer_id": DEMO}}}
