# IIRP

**English** · [中文](README.zh-CN.md)

IIRP is a research tool for US stocks that runs on your own computer. It follows the
insider trades that company executives, directors and large shareholders report to the
SEC, keeps daily prices, and shows both side by side in a local web page.

![Home page: market strip, changes on the watchlist, new insider filings and the sectors](docs/images/home.png)

*The screenshots show public data of Apple, Microsoft, Nvidia, Alphabet, Amazon, Meta and Tesla through
December 24, 2026, as examples, not recommendations.*

## What it does

- **Insider trades.** A live feed of Form 3, 4 and 5 filings; an overview of recent
  open-market buying and selling; lookup by ticker or person, with the price change before
  and after each trade.
- **Stock pages.** Chart, insider summary, next earnings date, recent trades and ten years
  of monthly changes on one screen, plus a checkup of nine figures from the company's SEC
  reports and its prices, each compared with other companies.
- **Sectors.** The 11 S&P 500 sectors and 25 industry groups through ETFs: today's change,
  a heatmap, and which sectors led or lagged in each month.
- **Price studies.** How a stock moved in each month, over any date range, around earnings,
  around holidays and options expirations, or around events you list yourself.

## What it does not do

- It gives no ratings, signals or advice, and it places no orders.
- It covers US stocks only. Prices come from Yahoo's public pages through an unofficial
  library: they can be delayed, wrong or missing, above all for delisted companies.
- It has no login. It answers only on your own computer and is made for one person.
- It is not a hosted service. You run it, and your data stays in Docker volumes on your disk.

## Install

You need [Docker](https://docs.docker.com/get-docker/) (Engine with Compose v2 on Linux,
Desktop on macOS), Python 3 and git, and about 30 GB of free disk. On Windows, use WSL2 and
keep the folder inside the Linux file system.

```bash
git clone https://github.com/565740807/IIRP.git iirp
cd iirp
./iirp start
```

The first start builds the image, which takes a few minutes. If it ends with `postgres-1 is
unhealthy`, the disk was too slow to create the database in time: run `./iirp start` again. Then:

1. Open <http://127.0.0.1:18081>. The page is in English; switch to Chinese at the top right.
2. Click **Add SEC contact** and enter your name and e-mail address. SEC asks automated tools
   to identify themselves, so IIRP requests nothing from SEC until you do. The contact is
   stored on your computer and sent only to SEC.

New filings start to appear within a minute, when SEC is accepting them. The last six months of filings (about 75,000, 3 GB)
fill in over roughly a day, and ten years of daily prices for index members in the background.

```bash
./iirp status    # what is running
./iirp stop      # stop; the data is kept
./iirp start     # start again, also after git pull to upgrade
./iirp backup    # back up the database and the saved filings
./iirp restore   # list the backups, or restore one into a new installation
```

To use another port, set `IIRP_HTTP_PORT` in `deploy/.env`.

**Coming from 0.5.x or earlier?** The new version does not start on an old database until you
have run a few commands. See [Upgrading](docs/GUIDE.md#upgrading-from-05x-or-earlier).

## More screenshots

| | |
|---|---|
| ![Stock page](docs/images/company.png) **Stock page**: chart, insider summary, recent trades, monthly history | ![Insider overview](docs/images/insider-overview.png) **Insider overview**: totals and the largest trades |
| ![Monthly study](docs/images/monthly.png) **Monthly study**: each month's change, year by year | ![Sector rotation](docs/images/sector-rotation.png) **Sector rotation**: median change and rank in every month |
| ![Sector performance](docs/images/sectors.png) **Sector performance**: the 11 sectors by period, with the chosen one's trend | ![Dark appearance](docs/images/company-dark.png) **Dark appearance**: a stock's insider trades beside its chart |

The [user guide](docs/GUIDE.md) explains every page and how its numbers are computed.

## Data and privacy

- Insider filings and company figures come from
  [SEC EDGAR](https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data),
  at no more than 2 requests a second.
- Prices come through [yfinance](https://github.com/ranaroussi/yfinance), which is not
  affiliated with Yahoo. The data is subject to Yahoo's terms and is meant for personal
  research. Index lists come from GitHub and Wikipedia.
- What leaves your computer: your SEC contact (to SEC), and the tickers and companies whose
  data is downloaded (to Yahoo and SEC). There is no telemetry.
- Do not expose the page to the internet or your local network. To reach it from another
  computer, use an SSH tunnel. The [runbook](docs/RUNBOOK.zh-CN.md) (Chinese) describes access
  through a private VPN, including an optional read-only entry for guests.

Sources, limits and terms in detail: [user guide](docs/GUIDE.md#data-sources-and-terms).

## How it works

```
browser ──► web (FastAPI) ──► PostgreSQL ◄── worker ──► SEC EDGAR / Yahoo (yfinance)
              reads only           ▲            fetches, parses, computes
                                   └── saved filings, backups (Docker volume)
```

Pages read only the local database. Every download is a task the worker carries out, so it goes
on when you close the browser. The Python backend does all calculations; the React frontend
displays them. Further reading: [architecture](docs/ARCHITECTURE.zh-CN.md) and
[runbook](docs/RUNBOOK.zh-CN.md) (both in Chinese), [API description](docs/openapi.json).

## Development

```bash
./iirp check             # Ruff, backend tests, OpenAPI, frontend tests and build
./iirp e2e               # browser tests in Chromium (separate from check)
./iirp test tests/sec    # some backend tests
```

Tests run in containers with their own database, never the one you use. Conventions are in
[AGENTS.md](AGENTS.md) (Chinese).

## License

[MIT](LICENSE). Third-party components keep their own licenses; see
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
