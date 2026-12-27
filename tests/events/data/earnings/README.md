# Earnings source excerpts

Captured on 2026-10-19 from the isolated preview collector:

- SEC submissions: https://data.sec.gov/submissions/CIK0000320193.json (AAPL), https://data.sec.gov/submissions/CIK0001045810.json (NVDA), https://data.sec.gov/submissions/CIK0000789019.json (MSFT).
- Yahoo earnings calendar through the locked yfinance 1.7.0 `get_earnings_dates` interface: https://finance.yahoo.com/calendar/earnings?symbol=AAPL (and NVDA/MSFT).

`captured.json` retains the latest four past Item 2.02 originals and the nearest subsequent 10-Q/K metadata, and Yahoo observations for those dates. Unused submissions columns and unrelated rows are omitted. These are excerpts for offline development tests, not complete source coverage. EPS values are Yahoo's reported basis, which can differ from GAAP figures.

The SEC submissions timestamps for these filers are marked `Z` but run two Eastern UTC offsets ahead of the Eastern acceptance clocks in the original filing headers (+8 hours in daylight time, +10 in standard time); other filers' stamps are exact UTC, so the header decides. The collector subtracts one offset before converting to Eastern time while the original is unread, uses the header clock once it is read, and flags a header that matches neither reading for review. Date and before/after-open classification from the header agree on all twelve checked filings. Tests separately use clearly synthetic boundary cases for DST, holidays, amendments, missing data and pagination.

`0000320193-26-000018.hdr.sgml` and `0000019617-25-000040.hdr.sgml` are the filings' header-only files, saved verbatim on 2026-10-19 from `https://www.sec.gov/Archives/edgar/data/320193/000032019326000018/0000320193-26-000018.hdr.sgml` (AAPL 8-K, daylight time, accepted 16:30:28 EDT) and `https://www.sec.gov/Archives/edgar/data/19617/000001961725000040/0000019617-25-000040.hdr.sgml` (JPM 8-K, standard time, accepted 06:46:01 EST). Each is about 1 KB and carries `<ACCEPTANCE-DATETIME>`; the earnings collector requests only this file, not the full submission text.
