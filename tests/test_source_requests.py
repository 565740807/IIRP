"""Outbound requests counted per source and US Eastern day through the one HTTP entry."""

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from iirp import source_requests
from iirp.config import ROOT
from iirp.db import session
from iirp.market.http import HttpTiming
from iirp.models import SourceRequestDay, now
from iirp.source_requests import ET, client, prune, recent, record
from sqlalchemy import select

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401


def counts(source):
    with session() as s:
        row = s.get(SourceRequestDay, (source, datetime.now(ET).date()))
        if row is None:
            return None
        return {name: getattr(row, name) for name in source_requests.COUNTERS}


def test_counting_client_adds_every_outcome_to_todays_row(monkeypatch):
    def handler(request):
        path = request.url.path
        if path == "/timeout":
            raise httpx.ReadTimeout("synthetic", request=request)
        if path == "/refused":
            raise httpx.ConnectError("synthetic", request=request)
        status = {"/missing": 404, "/down": 503}.get(path, 200)
        return httpx.Response(status, stream=httpx.ByteStream(b"x" * 1000))

    monkeypatch.setattr(source_requests, "transport", lambda: httpx.MockTransport(handler))
    with client("sec") as http:
        assert http.get("https://www.sec.gov/ok").content == b"x" * 1000
        with http.stream("GET", "https://www.sec.gov/ok") as response:
            assert sum(len(chunk) for chunk in response.iter_bytes()) == 1000
        assert http.get("https://www.sec.gov/missing").status_code == 404
        assert http.get("https://www.sec.gov/down").status_code == 503
        with pytest.raises(httpx.ReadTimeout):
            http.get("https://www.sec.gov/timeout")
        with pytest.raises(httpx.ConnectError):
            http.get("https://www.sec.gov/refused")
    assert counts("sec") == {"requests": 6, "bytes": 4000, "status_2xx": 2, "status_4xx": 1,
                             "status_5xx": 1, "timeouts": 1, "failures": 1}


def test_redirect_hops_count_and_a_mapping_names_the_source(monkeypatch):
    def handler(request):
        if request.url.host == "a.example":
            return httpx.Response(302, headers={"Location": "https://b.example/next"})
        return httpx.Response(200, content=b"ok")

    monkeypatch.setattr(source_requests, "transport", lambda: httpx.MockTransport(handler))
    with client(lambda request: "src_" + request.url.host[0], follow_redirects=True) as http:
        assert http.get("https://a.example/start").content == b"ok"
    assert counts("src_a")["requests"] == 1 and counts("src_a")["status_2xx"] == 0
    assert counts("src_b") == {"requests": 1, "bytes": 2, "status_2xx": 1, "status_4xx": 0,
                                 "status_5xx": 0, "timeouts": 0, "failures": 0}


def test_concurrent_requests_accumulate_without_losing_counts():
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda _: record("yahoo", 200, 10), range(40)))
    assert counts("yahoo")["requests"] == 40 and counts("yahoo")["bytes"] == 400


def test_a_failed_count_never_fails_the_request(monkeypatch):
    def broken():
        raise RuntimeError("synthetic")

    def answer(request):
        return httpx.Response(200, content=b"ok")

    monkeypatch.setattr(source_requests, "session", broken)
    monkeypatch.setattr(source_requests, "transport", lambda: httpx.MockTransport(answer))
    with client("sec") as http:
        assert http.get("https://www.sec.gov/").status_code == 200
    timing = HttpTiming(SimpleNamespace(request=lambda method, url, **kwargs: answer(None)))
    quote = timing.session.request("GET", "https://query1.finance.yahoo.com/quote")
    assert quote.status_code == 200
    monkeypatch.undo()
    assert counts("sec") is None and counts("yahoo") is None


def test_yahoo_session_counts_received_bytes_and_timeouts():
    class Timeout(Exception):
        pass

    def request(method, url, **kwargs):
        if "slow" in url:
            raise Timeout("synthetic")
        if url == "https://fc.yahoo.com":
            return SimpleNamespace(status_code=404, download_size=0)
        return SimpleNamespace(status_code=429, download_size=321)

    timing = HttpTiming(SimpleNamespace(request=request))
    timing.session.request("GET", "https://query1.finance.yahoo.com/quote")
    with pytest.raises(Timeout):
        timing.session.request("GET", "https://query1.finance.yahoo.com/slow")
    # The cookie request for a crumb answers 404 by design: a request, not an error.
    timing.session.request("GET", "https://fc.yahoo.com")
    assert counts("yahoo") == {"requests": 3, "bytes": 321, "status_2xx": 0, "status_4xx": 1,
                               "status_5xx": 0, "timeouts": 1, "failures": 0}
    assert timing.count == 3


def test_recent_lists_fourteen_days_and_prune_keeps_ninety():
    today = datetime.now(ET).date()
    with session() as s, s.begin():
        for age in (0, 13, 14, 89, 90):
            s.add(SourceRequestDay(source="sec", day=today - timedelta(days=age), requests=age + 1,
                                   bytes=0, status_2xx=0, status_4xx=0, status_5xx=0, timeouts=0,
                                   failures=0, updated_at=now()))
    with session() as s:
        listed = recent(s)
    assert listed["days"][0] == today and len(listed["days"]) == 14
    assert [item["requests"] for item in listed["items"]] == [1, 14]
    with session() as s, s.begin():
        assert prune(s) == 1
    with session() as s:
        assert sorted(today - row for row in s.scalars(select(SourceRequestDay.day))) == [
            timedelta(days=age) for age in (0, 13, 14, 89)]


def test_requests_endpoint_reads_the_counts():
    from iirp.api.app import app

    record("sec", 200, 5)
    with TestClient(app, headers={"X-IIRP-Client": "web"}) as http:
        body = http.get("/api/v1/system/requests").json()
    assert len(body["days"]) == 14
    assert body["items"] == [{"source": "sec", "day": body["days"][0], "requests": 1, "bytes": 5,
                              "status_2xx": 1, "status_4xx": 0, "status_5xx": 0, "timeouts": 0,
                              "failures": 0}]


# Calls that would open a connection outside the counting entry: httpx, requests and
# curl_cffi sessions or one-off calls (httpx and requests also when imported by name, and every
# request library imported under another name, whose calls the scan would not recognize),
# yfinance without the counted session, urllib, SMTP.
METHODS = r"(?:get|post|put|patch|delete|head|options|request|stream)"
UNCOUNTED = re.compile(
    rf"httpx\.(?:Client|AsyncClient|{METHODS})\("
    r"|from httpx import .*\b(?:Client|AsyncClient)\b"
    rf"|from (?:httpx|requests) import .*\b(?:Session|{METHODS})\b"
    r"|^\s*import (?:httpx|requests|curl_cffi(?:\.requests)?|urllib\.request|smtplib) as "
    r"|^\s*import yfinance as (?!yf\b)"
    r"|(?<![\w.])(?:Async)?Client\("
    rf"|\brequests\.(?:Session|AsyncSession|{METHODS})\("
    r"|\bcurl_cffi\.(?:requests\.)?(?:Session|AsyncSession|Curl)\("
    r"|from curl_cffi(?:\.requests)? import .*\b(?:Session|AsyncSession|Curl)\b"
    r"|yf\.(?:Ticker|Tickers|download)\((?![^)\n]*session=)"
    r"|urlopen\(|urllib\.request\.|smtplib\.")
ENTRIES = {"backend/iirp/source_requests.py", "backend/iirp/market/http.py"}
# A client of this instance's own API is not an outside source. It must refuse every host but
# a loopback address, and each of its lines the scan would match (the import and the client)
# ends with this marker so the scan passes it.
LOOPBACK = "# loopback: own API"


def uncounted(line):
    return bool(UNCOUNTED.search(line)) and not line.rstrip().endswith(LOOPBACK)


@pytest.mark.parametrize("line", [
    "httpx.Client(timeout=5)", "httpx.get(url)", "requests.get(url)",
    "requests.post(url, json=body)", "requests.Session()",
    "curl_cffi.requests.Session(impersonate='chrome')",
    "curl_cffi.Session()", "from curl_cffi.requests import Session",
    "from curl_cffi import AsyncSession, Curl", "yf.Ticker(symbol)", "yf.Tickers(symbols)",
    "yf.download(symbols)", "urllib.request.Request(url)", "urlopen(url)",
    "from httpx import Client", "from httpx import URL, AsyncClient, HTTPError",
    "http = Client(base_url=url)", "self.http = AsyncClient(timeout=5)",
    "Client(base_url=url)  # loopback: own API, later",
    "import httpx as h", "    import httpx as web", "import requests as r",
    "import curl_cffi.requests as c", "import urllib.request as fetch", "import smtplib as mail",
    "import yfinance as finance", "from httpx import get", "from requests import Session",
])
def test_the_scan_rejects_uncounted_request_code(line):
    assert uncounted(line)


@pytest.mark.parametrize("line", [
    "yf.Ticker(symbol, session=timing.session)", "analysis_requests.get_analysis(analysis_id)",
    "client('sec', timeout=5)", "TestClient(app)", "from httpx import URL, HTTPError",
    "from httpx import BaseTransport, Client  # loopback: own API",
    "self.http = Client(  # loopback: own API",
    "import yfinance as yf", "from iirp.analysis import requests as analysis_requests",
    "from httpx import Request, Response", "import httpx",
])
def test_the_scan_allows_counted_request_code(line):
    assert not uncounted(line)


def test_every_outbound_request_goes_through_the_counting_entry():
    found = [f"{path.relative_to(ROOT)}:{number}"
             for path in sorted(Path(ROOT, "backend/iirp").rglob("*.py"))
             if str(path.relative_to(ROOT)) not in ENTRIES
             for number, line in enumerate(path.read_text().splitlines(), 1)
             if uncounted(line)]
    assert found == []
