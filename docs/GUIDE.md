# IIRP user guide

**English** · [中文](GUIDE.zh-CN.md) · [Back to the README](../README.md)

How each page works, where its numbers come from, and what to know about the data. The
screenshots show public data of seven large companies through December 24, 2026, as examples, not
recommendations.

- [After the first start](#after-the-first-start)
- [Insider trades](#insider-trades)
- [Stock pages](#stock-pages)
- [Watchlist](#watchlist)
- [Market and sectors](#market-and-sectors)
- [Research](#research)
- [Data supplement](#data-supplement)
- [Data sources and terms](#data-sources-and-terms)
- [Upgrading from 0.5.x or earlier](#upgrading-from-05x-or-earlier)

## After the first start

The worker follows new SEC filings (every minute or two on trading days) and backfills
the last 6 months of Form 3/4/5 filings, about 75,000 filings and 3 GB, which takes
roughly a day at the polite rate IIRP uses (at most 2 requests per second). Home-page
market quotes refresh while the page is open, in one row: S&P 500, Nasdaq 100, Dow
Jones, Russell 2000, VIX, the 10-year Treasury yield (in % with changes in basis
points), gold and WTI crude. The Nasdaq Composite, the US Dollar Index, S&P 500 and
Nasdaq 100 futures (shown outside US stock hours, only while they trade) and bitcoin can
be added. Choose them under **Settings & data → Display**
(the button beside the language at the top right), beside the light or dark appearance, the font and the
colors for up and down. You can switch each automatic update off under
**Settings & data → Automatic updates**.

## Insider trades

![Insider overview: totals of recent open-market trades and the largest sales](images/insider-overview.png)

- **Home** shows on one screen what changed on your watchlist, the new insider filings of
  the whole market, and the sectors. Each filing gives the company, the insider and their
  role, the value, the trade price with the current price compared with it, and the trade
  date. Buys carry `+` and sales `−`; colors follow your settings, green up and red down by
  default. New filings slide in at the top; if you have scrolled down, the list stays put
  and an "↑ N new trades" button appears instead.
- **Insiders → Latest filings** lists every filing, newest first: key trades, buys, sales,
  derivatives or all. The chosen row opens beside the list, with what was done in SEC's
  wording and the price change n trading days before and after the trade and its disclosure.
- **Insiders → Clusters & large trades** is an overview of recent open-market trades (last 30
  days by default): several insiders buying or selling within a few days, the largest
  buys and sales, executive buys, large holdings increases and totals by company, each
  with the current price next to the trade price.
- **Search** a ticker or a person's name on either page. If IIRP has not seen it yet, it asks
  SEC and downloads only that company's or person's filings in range. The default range is
  the last 6 months; switch to the last 10 trades or a custom range.
- **Company and person pages** show the price as a line or daily candles with insider buys (▲)
  and sales (▼) marked, a trade table, and the price change n trading days before and after each
  trade (n = 3, 5, 10, 20 or your own; default 5). Each trade links to its detail page
  and to the original SEC filing. A company page names its sector and sector ETF (and
  its GICS industry group with that group's ETF, when there is one): from the S&P 500
  list's GICS classification, else from Yahoo's sector, else none, with the source.
- **Index marks**: companies on the S&P 500 or Nasdaq-100 list carry a small SPX or NDX
  mark in the feed, the overview, search results and on their page. The lists are
  unofficial weekly copies (the S&P 500 list from GitHub datasets, the Nasdaq-100
  table from Wikipedia), updated every Saturday at 08:00 ET or on demand under
  **Settings & data → Automatic updates → Index lists**; a failed update keeps the previous list.
- **Price check**: each reported price is compared with the close on the trade day (or
  the latest quote). A price about 10× or more away from it, usually a filing error, is
  still shown as filed but marked and left out of every total and ranking. So is a trade
  of the last year worth more than its company while moving no more shares than the company
  has. A price with nothing to compare against yet is marked unchecked.
- **Routine or opportunistic**: open-market trades carry a small grey label, following
  Cohen, Malloy and Pomorski (2012). An insider who traded in each of the three previous
  calendar years is *routine* if one month had a trade in all three years and
  *opportunistic* otherwise; with a year missing there is no label. Form 4 trades are kept
  from 2021, so labels start in 2024. The label describes a filing habit, not a signal.
- **Splits**: trades filed before a split are shown in today's shares, as on the chart,
  marked *adj.*; hover for the filed shares and price.

## Stock pages

- **Overview**: a company page opens on one screen: the price chart, the recent insider
  trades and a ten-year monthly heat table, and beside them a 6-month insider summary
  (bought, sold, trading days, the 10b5-1 share and the top seller), the next known earnings
  date, this month's record over the past ten years with an estimated chance of a rise (the
  stock's own years drawn toward its sector's) and the company's sector. **Insider** and
  **Earnings**, beside **Overview**, change that side of the page and what the chart marks.
  **Open as a page** leads to the saved prices, the checkup, and the monthly, interval and
  earnings studies of that stock. The arrangement follows the window size.
- **Checkup**: for current S&P 500 and Nasdaq-100 members and watched stocks, nine items
  from SEC company facts and daily prices: net income and operating cash flow over the
  last four quarters, accruals, the change in share count over a year, liabilities and
  gross profit relative to assets, median dollar volume, the return from 12 to 1 months
  ago and daily volatility. Each shows its percentile among S&P 500 and same-sector
  companies and whether it clears a lenient bar from the cited studies (Piotroski,
  Sloan, Novy-Marx and others). These nine figures describe the company as it is.
  They are not a filter for buying or selling. Company facts are read while the machine is idle.
- **Overnight trading**: when a stock trades in the overnight session, its header, the
  watchlist and the market strip show the latest overnight trade beside the last close,
  for reference only.

![Stock overview: price chart, insider summary, next earnings, this month's record, recent trades and monthly heat](images/company.png)

![Checkup: nine items with percentiles, lenient bars and five years of quarters](images/checkup.png)

## Watchlist

Press the star beside a stock's name to watch it. The watchlist panel beside every page
shows the latest price and change of the stocks you watch, and the insider lists mark them.
**Settings & data → Watchlist** adds and removes codes, imports a pasted list, copies the whole
list, and sets how large a daily move (1% to 20%) counts as a large one. The daily prices of
watched stocks are kept long-term, like those of index members.

## Market and sectors

The home page lists the 11 S&P 500 sectors, ranked 1–11 by today's change. Switch it to the
Nasdaq 100 for an estimate weighted by current members’ market caps; hover for price
coverage, equal-weight fallbacks, top contributors and update times. The browser remembers
the choice.

**Market → Sector performance** lists the sectors through their SPDR ETFs (XLK, XLV, XLF,
XLY, XLP, XLC, XLI, XLE, XLB, XLU, XLRE; mapping in `config/sector-map.toml`) for today, 1
week, 1 month, 3 months and year to date, each with the close it compares against. Switch
between a sortable table, a heatmap and daily/weekly/monthly candles on one shared range;
select sectors and open them in the monthly or interval analysis. The ETFs cover the S&P 500
sectors, not the whole US market.

![Sector performance: the 11 S&P 500 sectors by period, with one sector's trend beside the list](images/sectors.png)

The chosen sector opens beside the list with its trend, its place in each period and its
GICS industry groups; switch the level to **Industry groups** to see all 25 together. Each
group is ranked by one primary ETF and labelled with how well that ETF covers it: complete,
partial, reference, or pending when no suitable ETF exists (listed last, never ranked).
Related ETFs open as reference rows under their group and are not ranked. Group ETFs are
fetched only when you open this level; the page shows each ETF's progress, and ETFs from
both levels can be selected together for an analysis (up to 20).

**Sector rotation** asks whether a sector tends to lead or lag in a given month. For every
month it shows each sector's median change over the past complete years (10 by default, or 5
or 8; this year is listed separately) and its rank among the sectors, with this month
highlighted. The chosen month opens in full: a sortable ranking with the median, mean, up
years and their 95% interval, the median excess over the S&P 500 and the years ahead of it,
and how many years the sector finished in the top three and the bottom three; a box plot per
sector; and, year by year, each month's first and last sector, so the actual order of
rotation can be read along a row. Rank by the median change or by the excess over the S&P
500, and switch to the industry groups that have a primary ETF. Switch from **By month** to
**Interval** to rank the sectors the same way over any start and end day, across the year
end if needed. A sector with fewer years (XLC from 2018) is counted over the years it has,
and each year ranks only the sectors with a value that year. Everything is computed from the
local long-term daily prices; nothing is fetched, and results are recomputed after 24 hours.
Any sector opens in the monthly analysis in one click. The monthly table can also show the
excess over the S&P 500, the activity (the month's daily moves against those of the year
before it) and the volume ratio (its average daily volume against the year before); click a
cell for that ETF's month in every year.

**Sector calendar events** sets the windows of the calendar events below against the 11
sector ETFs: each cell gives the ETF's median excess over SPY, the number of windows and how
often it beat SPY, with fewer than ten windows marked; click one for the event's years.

![Sector rotation: median change and rank of the 11 sectors in every month](images/sector-rotation.png)

## Research

![Monthly analysis: conclusion, monthly changes by year and January–December distributions](images/monthly.png)

- The monthly and interval pages open on SPY and QQQ; **Restore last conditions** (also on the
  calendar page) brings back the codes and conditions you used last.
- **Monthly**: for up to 20 tickers over the last n years (default 10 plus this year),
  each month's return from the first trading day's open to the last trading day's
  close. You get a year × month heat map, box plots of each month across the years,
  one candle per year, and per month the median, the share of up years with a 95%
  interval, and how often it beat the benchmark (S&P 500 by default). The conclusion
  also counts the months containing each complete year’s daily high and low
  (earliest date on a tie), with dates and prices on expansion. This year is separate;
  prices use split adjustment only, without dividend adjustment.
- **Interval**: the same for any date range, for example Dec 15 → Jan 10, including
  ranges that cross the new year.
- **Earnings**: by default, enter a ticker and **Get earnings dates**. SEC 8-K Item 2.02
  submissions supply the date and Eastern acceptance time; Yahoo adds EPS estimates,
  actuals and surprises. Review the sources, edit or remove rows, then start analysis.
  Fiscal periods are inferred from subsequent 10-Q/K reports when possible. Originals
  and source observations stay locally; a repeat within the update cooldown reuses them.
  An acceptance time can differ from the press-release time. Submissions stamps
  can encode true UTC or run one Eastern offset ahead. Dates and sessions appear
  early only when both readings agree; ambiguous rows await their own filing
  headers. Exact times appear after verification. Yahoo-only rows await SEC
  discovery before showing a session or time. Analysis becomes available once
  discovery ends and every included row has a determined date and session. If
  historical pages remain unavailable, a warning explains that earlier earnings
  may be missing.

  The collapsed **Optional: ask an AI instead** section also offers **Get dates with AI**:
  copy the prompt to an AI assistant with web search, paste its JSON, review it, then
  save and analyze. Dates must be the press release's first public Eastern date;
  unknown sessions stay unknown, and every number needs a source. Switch to
  **AI background (confirmed dates)** to enrich known dates; this is selected when
  8-K dates are confirmed. Each template can be edited, saved and reset independently.
  AI dates show **AI** and **AI supplied**, without inventing a time. They are compared
  with 8-K records already stored locally: more than one trading day apart or a
  different session means **Needs review**, naming the date, the session or a session
  the AI did not give, with the 8-K value shown. If no record is available, **Check
  with 8-K** starts the usual fetch only when clicked, reaching back to the earliest
  AI date (at least one year). Day 0 follows
  the same rule; unknown sessions are excluded from before-open/after-close filters.

  The daily table and daily candles use the publication date as **day 0**, including
  after-close releases; closed dates roll forward with an explanation. Choose ±3, ±5
  (default) or ±10 trading days, hover for open/close/volume and gap/intraday changes,
  filter publication times, expand a release, or open all small charts. Existing
  window statistics keep their original first-eligible-session alignment.
- **Events**: copy a prompt, ask an AI assistant that can search the web, and paste
  back a JSON list:

  1. Enter tickers (and, for events, a description such as "Apple WWDC keynote"),
     choose the background window (default 30 days before to 14 days after; also
     1 week either side, or 3 months before to 1 month after), then **Copy prompt**.
     The prompt templates can be edited and reset; when the built-in template is
     newer than yours, the page says so.
  2. Paste the prompt into the AI assistant. It works in two steps: first it lists
     what it understood (tickers, dates, names, session, fiscal year and quarter)
     and asks about anything unclear, without any JSON; after you answer and
     confirm, it returns the JSON. It is told to leave out anything it cannot cite.
  3. Paste the JSON into IIRP. It is checked as you paste: errors are listed by
     item and field, and warnings (context outside the window, more than 8 context
     items, a missing source or link, entries the AI marked `uncertain`) do not
     block saving. Uncertain entries are highlighted in the preview. Click
     **Save and analyze**; each analysis keeps a frozen copy of the list.

  ```json
  {"events": [
    {"ticker": "AAPL", "date": "2025-10-30", "session": "after_close",
     "name": "FY2025 Q4 earnings", "fiscal_year": 2025, "fiscal_quarter": 4,
     "earnings": {"eps_actual": 1.85, "eps_estimate": 1.77,
                  "revenue_actual": 102466, "revenue_estimate": 102227},
     "context": [
       {"date": "2025-10-29", "category": "macro", "title": "Fed cuts rates by 25 bp",
        "summary": "The FOMC lowered the federal funds target range.",
        "source": "Federal Reserve", "url": "https://www.federalreserve.gov/",
        "major": true}
     ]},
    {"ticker": "AAPL", "date": "2025-06-09", "session": "during",
     "name": "WWDC 2025 keynote", "uncertain": true, "note": "Time not confirmed"}
  ]}
  ```

  Only `ticker`, `date`, `session` and `name` are required. Fiscal year and
  quarter can be left empty when unknown; lists without other fields still work.
  `session` is `before_open`, `during`, `after_close` or `unknown`. `earnings`
  (all optional) holds EPS in USD per share, revenue in USD millions and
  `guidance` (`raised`, `maintained`, `lowered` or `none`). `context` holds up to
  8 dated items, each with a `category` (`company`, `earnings`, `industry`,
  `market`, `macro`, `policy`, `geopolitical`, `other`), a one-line `title`, a
  `summary` of at most 300 characters, a `source` and an http(s) `url`; `major`
  marks events that moved the whole market. Background and expectations
  supplied by AI are not verified; fetched EPS records retain
  their Yahoo source and acquisition time.

  The existing window statistics use the next trading day after an after-close
  release as the first eligible session: the n days before, the reaction day itself (and
  its opening gap), and the n days after, each with median, quartiles and the
  share of ups, plus box plots, one candle per event and the average path.

  With background and expectations, the results also show:
  - a **Background** column in the event table; selecting a row lists the items by
    date (category, title, summary, source link opening in a new window);
  - the event's daily K-line widened to cover its background dates, with a small
    marker on each day that has background (hover to read it);
  - a **timeline** of the ticker's events and all their background in date order;
  - for earnings, a table of EPS and revenue against estimates (surprise =
    (actual − estimate) / |estimate|) and guidance, and **grouped statistics**:
    beat / in line / missed by EPS (in line below 1% by default, configurable) or
    by guidance, each with N, median and ups x/N for the four windows and box
    plots; events without estimates form their own group;
  - **Exclude major macro events**: leaves out events with a background item marked
    `major` of category `macro`, `policy` or `geopolitical` within 2 trading days
    (configurable) of the reaction day, recomputes every statistic and states how
    many were excluded.

  All of it is computed on the server from the frozen analysis; switching groups or
  filters never fetches prices again.
- **Calendar events**: 22 built-in windows for SPY, QQQ and ^GSPC by default (up to four
  codes kept long-term): holidays (3 sessions before → 3 after, with the session before and
  after on its own), seasons and months (Santa Claus rally, first five days of January with
  the January barometer, Sell in May, turn of the month and others) and options expiration
  weeks. A window's change runs from the close before it to its last close. Each group is
  ranked by the volatility ratio (the window's daily moves against the year before it,
  compared with random windows of the same length), the amplitude ratio, the up share or the
  median; windows starting within 40 days are listed at the top. An event opens with every year's
  window, the median path with its middle half and recent daily candles. Prices come from
  the long-term store only (split-adjusted, without dividends; it goes back ten years, so a
  yearly event has about ten windows); historical statistics, not
  trading advice.

![Calendar events: windows around holidays with the share of rises, the median and the volatility ratio](images/calendar.png)

![Earnings analysis: window statistics and daily changes around each release](images/earnings.png)

Each study compares each stock with the market (S&P 500 by default, or Nasdaq-100,
no comparison, or a chosen ETF) and its own sector ETF. Sector mapping uses the
S&P 500 list's GICS classification, then Yahoo's sector, with the source shown.
Choose the industry's primary ETF instead, or another locally available ETF;
missing industry ETFs fall back to the sector with a note. Tables show both excess
returns and how often the stock beat each reference. Distributions switch between
absolute returns and excess over the market or sector; event paths can overlay
both references. Reference switching uses local prices. In the monthly and
interval studies, when a reference has no first open or one equal to its previous close (as
older index data often does), the excess starts at the previous close for both sides, and the
page says so.

Results can be exported as CSV, and charts as PNG. Daily prices for the union of
S&P 500 and Nasdaq-100 members and watched stocks, every sector and industry-group ETF
(including reference ETFs), and ^GSPC, ^IXIC, ^NDX, SPY and QQQ are kept locally. The worker
backfills the past 10 complete years (from January 1 of the first; the start moves
forward each January) at the normal Yahoo rate, behind immediate page requests,
then updates after each trading day's close at 17:30 US Eastern. Stocks that leave an
index keep their history and keep updating, shown with the removal date, so studies
over past members are not limited to today's survivors; a delisted one is retried at
most once a day without warnings. Index membership changes are recorded as dated
intervals from the weekly lists; intervals from 2016 until recording began are
imported once, after the first saved list, from
[unliftedq/index-constitution](https://github.com/unliftedq/index-constitution) (MIT,
pinned to one commit, downloaded at run time from raw.githubusercontent.com). Those past
members' whole histories are first downloaded only while idle (trading days 20:00-04:00
US Eastern, weekends and market holidays). About half of them were delisted or
acquired and Yahoo no longer has their prices, so that part of the survivorship bias
remains: past members' prices are not complete. When a later company took over a code
(ADT, for example), Yahoo's prices for it are not saved for the past member. Stocks
taken off the watchlist (when never an index member within the kept years) stop
updating. Stopped history is kept, unread until the stock returns. Other stocks retain
the 24-hour cache. Studies use local history when it covers their range; results
still expire after 24 hours and are recomputed locally. Requests outside local
coverage use the ordinary 24-hour cache.

You do not have to wait for 17:30. **Update now**, beside every daily stock chart (company,
trade and market pages), fetches that stock's missing daily bars and its latest quote at
once, through the same Yahoo pacing; each stock can be updated once every 2 minutes.
**Settings & data → Daily prices → Update daily prices now** brings every kept series to the
latest completed session, with an estimate and progress. During the session, and after the
close until the daily update has saved the bar, stock charts end with a dashed, faint candle
for today (open, high, low and latest price from the Yahoo quote); it is only drawn and
never used in any calculation. The 17:30 daily update still runs every day and checks recent
sessions for later source corrections.

**Settings & data → Daily prices** also shows progress, bars, dates, space and
the last update. You can delete all history or history older than 1 year, 6 months
or 3 months, with confirmation. Deletion advances the backfill starting date;
**Refill 10 years** explicitly restores it. Automatic updates follow the market
switch in **Settings & data**. Weekly backups keep the long-term bars with their
retention settings: the source keeps only a code's current company, so the history
of a delisted or acquired stock, or one the source truncated, cannot be downloaded
again. After restoring a backup, resume automatic market updates; they fetch only the
sessions after the backup. A backup made before bars were kept restores without them,
and the updates download the retained range again.

## Data supplement

Two things the downloaded data can lack, and that downloading again does not bring back:
dividends Yahoo left out, and the days index changes were announced. **Settings & data → Data
supplement** lists the gaps and writes a prompt for an AI assistant that can search the web.
Paste its answer back: each row is checked and shown first, and needs a source. Saved rows
are kept apart from the downloaded prices, never replace Yahoo's own figures, and can be
switched off or deleted.

## Data sources and terms

- **SEC EDGAR**: insider filings come from SEC's public EDGAR system. Read SEC's [guidance
  on accessing EDGAR
  data](https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data):
  automated access must identify itself, and IIRP stays far below SEC's rate limit.
- **SEC company facts** (XBRL) of past and present S&P 500 and Nasdaq-100 members and
  watched companies are kept as filed and read while the machine is idle; the checkup
  reads them.

- **Prices** come through [yfinance](https://github.com/ranaroussi/yfinance), an
  open-source library that reads Yahoo Finance's public endpoints. yfinance is **not
  an official Yahoo product** and is not affiliated with Yahoo; the data is subject to
  Yahoo's terms, is meant for personal research, and can be delayed, missing or
  corrected.
- **Optional Tiingo history** fills missing daily bars for former index members whose
  Yahoo history is unavailable. [Create a free Tiingo account](https://api.tiingo.com/),
  copy your [API token](https://api.tiingo.com/account/api/token), and set
  `IIRP_TIINGO_API_KEY` in your local `deploy/.env` before running `./iirp restart`.
  Without a token the source stays off. Backfill runs during the normal idle window; IIRP
  stays within the free plan's limits (1,000 requests a day, 500 symbols a month). A member
  is matched only to the one listing of its own code in Tiingo's public catalogue that meets
  its membership, when that listing ended and covers each membership;
  or to the listing named for it in `[tiingo.tickers]` of `config/refresh.toml`, cut at the
  security's last trading day. A history missing a session of its
  membership is not saved. A series whose
  saved bars already hold its membership is not asked for; Tiingo's bars replace saved ones
  only when they add a session, hold every saved one and agree with them. Keep your token
  private and use the data for
  [personal research](https://www.tiingo.com/pricing).
  With a token set, Tiingo also stands in on evenings when Yahoo publishes a stock's latest
  daily bar late: from 20:20 US Eastern, for the stocks you watch, index members and
  sector funds, and only when both sources agree on the sessions before. Yahoo's own bar
  replaces it when it comes. Switch it off with `enabled` in `[tiingo.latest]` of
  `config/refresh.toml`.
- **Index lists** are unofficial copies: today's S&P 500 list from
  [datasets/s-and-p-500-companies](https://github.com/datasets/s-and-p-500-companies) on
  GitHub, the Nasdaq-100 from Wikipedia, and past membership since 2016 from
  [unliftedq/index-constitution](https://github.com/unliftedq/index-constitution) (MIT).
  They are downloaded from GitHub (raw.githubusercontent.com) or Wikipedia; dates can
  differ from the official announcements by a few days.
- IIRP gives no investment advice and no guarantee that any data is accurate,
  complete or timely.

## Upgrading from 0.5.x or earlier

Those versions also kept US politicians' trade disclosures, followed people and
notifications; they are not part of IIRP any more, and their database steps were taken
out. With their database, the new code stops at start (`Can't locate revision`) without
changing anything. Either install afresh (keep a copy of the old Docker volumes), or
upgrade in place, which keeps every insider filing, price and analysis and deletes only
those features' tables. Run once, before the first start of the new code: The code is
taken with `git checkout`, not `git pull`: the public history starts anew with 0.6.0.

```bash
./iirp stop                       # with the old code
docker run --rm -v iirp2_postgres-data:/data:ro -v "$HOME":/out alpine \
  tar czf /out/iirp-db-before-0.6.tgz -C /data .
docker start iirp2-postgres-1
docker exec -i iirp2-postgres-1 psql -U iirp -d iirp_v1 -v ON_ERROR_STOP=1 <<'SQL'
BEGIN;
UPDATE alembic_version SET version_num = '0008_feed_group_issuer'
  WHERE version_num IN ('0009_political_disclosures', '0010_political_accuracy',
                        '0011_notable_people', '0012_notifications');
DROP TABLE IF EXISTS political_transaction, political_page, political_report,
  political_person, notable_person, notification_push, notification;
COMMIT;
SQL
git fetch origin && git checkout -B main origin/main && ./iirp start
```

The names `iirp2` and `iirp_v1` are the defaults; use yours if you changed
`IIRP_COMPOSE_PROJECT` or `IIRP_DB_NAME`. Details are in the
[runbook](RUNBOOK.zh-CN.md) (Chinese).
