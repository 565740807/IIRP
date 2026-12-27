"""Incremental earnings discovery through existing SEC/Yahoo task lanes and fences."""
import json
import math
import re
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import column, func, select, true
from sqlalchemy.dialects.postgresql import JSONB, aggregate_order_by

from iirp.config import refresh
from iirp.db import session
from iirp.events.dates import (
    REPORT_FORMS,
    announcement_time,
    drop_uncertain_duplicates,
    merge_dates,
    submission_time,
    submissions,
)
from iirp.jobs.batch_views import linked_jobs
from iirp.jobs.batches import _create, add_job, advisory
from iirp.jobs.scope_locks import try_advisory
from iirp.messages import NotFoundError, UserError, msg
from iirp.models import ACTIVE, Batch, EarningsSource, Job, Security, now
from iirp.sec.clock import ET, acceptance_candidates
from iirp.sec.contact import configured

# A filing's header-only file: a few KB with the acceptance time, instead of the full submission
# text (tens of MB for filings with large exhibits).
HEADER_URL = re.compile(r"https://www\.sec\.gov/Archives/edgar/data/\d{1,10}/\d{18}/\d{10}-\d{2}-\d{6}\.hdr\.sgml")
# The longest look-back an earnings date request accepts.
MAX_YEARS = 30
# Execution units, not a coverage limit; every missing original is scheduled.
HEADER_GROUP_SIZE = 40
# The forms earnings dates are read from: the releases to check, and the reports after them.
READ_FORMS = ("8-K", "8-K/A", *sorted(REPORT_FORMS))


@dataclass(frozen=True)
class SavedPage:
    """A ticker's saved SEC submissions page, with the rows of ``READ_FORMS`` only."""
    key: str
    fetched_at: datetime
    data: dict
    first_filed: str | None  # The earliest filing date of any form.


def saved_pages(s, symbol):
    """The ticker's saved submissions pages, oldest fetch first.

    The other rows stay in the database: a structured-note issuer's pages hold over 100,000,
    nearly all prospectus forms, some 70 MB to send and decode for a few hundred that count.
    """
    element = func.jsonb_array_elements(EarningsSource.data["rows"]).table_valued(
        column("value", JSONB), with_ordinality="n").render_derived()
    filed = element.c.value["filingDate"].astext
    kept = select(
        func.jsonb_agg(aggregate_order_by(element.c.value, element.c.n))
        .filter(element.c.value["form"].astext.in_(READ_FORMS)).label("rows"),
        func.min(filed.collate("C")).filter(filed != "").label("first_filed"),
    ).select_from(element).lateral("kept")
    fields = ("files", "fiscalYearEnd", "page_range")
    pages = s.execute(
        select(EarningsSource.key, EarningsSource.fetched_at, kept.c.rows, kept.c.first_filed,
               *(EarningsSource.data[name].label(name) for name in fields))
        .select_from(EarningsSource).join(kept, true())
        .where(EarningsSource.symbol == symbol, EarningsSource.provider == "sec_page")
        .order_by(EarningsSource.fetched_at, EarningsSource.key))
    return [SavedPage(page.key, page.fetched_at, {
        "rows": page.rows or [], "files": page.files or [], "fiscalYearEnd": page.fiscalYearEnd,
        "page_range": page.page_range}, page.first_filed) for page in pages]


def header_url(url):
    """Address of the header-only file for a filing's full-submission ``.txt`` address."""
    return re.sub(r"\.txt$", ".hdr.sgml", url or "")


def request_dates(symbol, years, since=None):
    if not configured():
        raise UserError("sec.user_agent_required")
    symbol = symbol.strip().upper()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9.\-]{0,19}", symbol):
        raise UserError("probe.ticker_invalid")
    today = now().astimezone(ET).date()
    if since is not None:
        # Checking a list reaches back to its earliest date and no further.
        years = min(MAX_YEARS, max(1, today.year - since.year))
    with session() as s, s.begin():
        # A second tab or reopening the form joins the durable in-flight demand,
        # even across a cooldown boundary. No provider request is made here.
        advisory(s, ["earnings-request", symbol])
        existing = s.scalar(select(Batch).where(
            Batch.kind == "earnings_dates", Batch.params["tickers"][0].astext == symbol,
            Batch.params["start_date"].astext <= f"{today.year - years}-01-01",
            Batch.params["end_date"].astext >= str(today),
            Batch.status.in_(ACTIVE),
        ).order_by(Batch.created_at.desc()).limit(1))
        if existing:
            return {"batch_id": existing.id}
        batch, _ = _create(s, {"kind": "earnings_dates", "tickers": [symbol], "historical_years": years,
                               "start_date": f"{today.year - years}-01-01", "end_date": str(today),
                               "request_id": str(uuid.uuid4()),
                               "fetch_round": int(now().timestamp()) // refresh()["manual_refresh"]["cooldown_seconds"]})
        return {"batch_id": batch.id}


def plan(s, scope, batch, capacity):
    security = s.get(Security, scope.security_id)
    try_advisory(s, ["earnings", scope.symbol])
    start = str(scope.start_date)
    round_key = batch.params["fetch_round"]
    fresh_after = now() - timedelta(seconds=refresh()["manual_refresh"]["cooldown_seconds"])
    deferred = False

    def schedule(kind, target):
        nonlocal deferred
        if capacity[0] <= 0:
            deferred = True
            return None
        capacity[0] -= 1
        return add_job(s, scope, kind, target)

    # The providers are independent: a missing SEC identity must not hide Yahoo.
    # A batch asking for the SEC filings only (``sec_only``) leaves Yahoo out.
    snapshots = s.scalars(select(EarningsSource).where(EarningsSource.symbol == scope.symbol,
                         EarningsSource.provider == "yahoo").order_by(EarningsSource.fetched_at.desc())).all()
    stale = (not snapshots or snapshots[0].fetched_at < fresh_after
             or snapshots[0].data.get("start", "9999") > start)
    if stale and not batch.params.get("sec_only"):
        schedule("market_earnings", {"symbol": scope.symbol,
                 "start": start if not snapshots or snapshots[0].data.get("start", "9999") > start else str(date(now().year - 1, 1, 1)),
                 "coverage_start": min([start, *[p.data.get("start", start) for p in snapshots]]),
                 "end": str(scope.end_date), "round": round_key})
    if not security.issuer_id:
        schedule("sec_identity", {"tickers": [scope.symbol]})
    else:
        pages = saved_pages(s, scope.symbol)
        main_url = f"https://data.sec.gov/submissions/CIK{security.issuer_id.zfill(10)}.json"
        main = next((p for p in pages if p.key == main_url), None)

        def page(url, bounds=None):
            return schedule("sec_earnings", {"symbol": scope.symbol, "url": url,
                            "round": round_key if url == main_url else bounds, "page_range": bounds})

        # Refresh the current page after the existing manual cooldown. Archives
        # are reread only when SEC changes their declared filing-date range.
        if not main or main.fetched_at < fresh_after:
            page(main_url)
        if main:
            for file in main.data.get("files", []):
                if file.get("filingTo", "9999") < start or file.get("filingFrom", "0000") > str(scope.end_date):
                    continue
                url = "https://data.sec.gov/submissions/" + file["name"]
                bounds = [file.get("filingFrom"), file.get("filingTo")]
                if not any(p.key == url and p.data.get("page_range") == bounds for p in pages):
                    page(url, bounds)
            # Wait for the requested list pages before making a stable group.
            # Existing single-document tasks remain subscribed and are not duplicated.
            jobs = linked_jobs(s, scope.id)
            rows = document_targets(pages, start, str(scope.end_date))
            scope.checkpoint = {**scope.checkpoint,
                                "header_accessions": [row["accession"] for row in rows],
                                "header_pending_accessions": [row["accession"] for row in rows if row["timing_pending"]],
                                "header_pages_available": bool(pages)}
            needed = {d["accession"] for d in rows}
            for existing in s.scalars(select(Job).where(Job.kind == "sec_earnings_document",
                                       Job.status.in_(ACTIVE), Job.target["symbol"].astext == scope.symbol)):
                if any(d.get("accession") in needed for d in existing.target.get("documents", [existing.target])):
                    add_job(s, scope, existing.kind, existing.target)
            jobs = linked_jobs(s, scope.id)
            covered = {d["accession"] for j in jobs if j.kind == "sec_earnings_document"
                       for d in j.target.get("documents", [j.target])}
            missing = [d for d in rows if d["accession"] not in covered
                       and not s.get(EarningsSource, (scope.symbol, "sec_document", d["accession"]))]
            if missing and not deferred and not any(j.kind in {"sec_identity", "sec_earnings"}
                                                   and j.status in ACTIVE for j in jobs):
                # Groups run side by side and share the SEC budget, so deal the
                # prioritised list across them: every group starts with unresolved rows.
                count = math.ceil(len(missing) / HEADER_GROUP_SIZE)
                for index in range(count):
                    schedule("sec_earnings_document", {"symbol": scope.symbol,
                             "documents": missing[index::count]})
    jobs = linked_jobs(s, scope.id)
    if deferred or any(j.status in ACTIVE for j in jobs):
        scope.status = "RUNNING"
    else:
        scope.status = "READY" if all(j.status == "SUCCEEDED" for j in jobs) else "PARTIAL"
    scope.wait_reason = next((j.error for j in jobs if j.error), None)
    update_progress(s, scope, jobs)

def operation(kind, target, fetch):
    url = target["url"]
    # URLs are derived from SEC's declared pagination; reject any other origin/path.
    if kind == "sec_earnings":
        if not re.fullmatch(r"https://data\.sec\.gov/submissions/CIK\d{10}(?:-submissions-\d+)?\.json", url):
            raise UserError("sec.document_missing")
    else:
        # Only the header is ever requested, including for tasks queued with the full-text address.
        url = header_url(url)
        if not HEADER_URL.fullmatch(url):
            raise UserError("sec.document_missing")
    from iirp.sec.parse import validate_sec_url
    payload = fetch(validate_sec_url(url))
    documents = [{"url": url, "media_type": "application/json" if kind == "sec_earnings" else "text/plain",
                  "payload": payload.decode("utf-8")}]
    if kind == "sec_earnings_document":
        if not payload.lstrip().startswith(b"<SEC-HEADER>"):
            raise UserError("sec.document_missing")
        match = re.search(rb"<ACCEPTANCE-DATETIME>\s*(\d{14})", payload[:100000], re.I)
        header = datetime.strptime(match[1].decode(), "%Y%m%d%H%M%S").replace(tzinfo=ET).isoformat() if match else None
        return {"source_documents": documents, "accepted_at_header": header}
    data = json.loads(payload)
    cik = re.search(r"CIK(\d{10})", url)[1]
    rows = submissions(data)
    for row in rows:
        accession = row.get("accessionNumber", "")
        if re.fullmatch(r"\d{10}-\d{2}-\d{6}", accession):
            row["url"] = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession.replace('-', '')}/{accession}.txt"
    files = [f for f in data.get("filings", {}).get("files", [])
             if re.fullmatch(rf"CIK{cik}-submissions-\d+\.json", f.get("name", ""))]
    return {"source_documents": documents, "rows": rows, "files": files,
            "fiscalYearEnd": data.get("fiscalYearEnd"), "page_range": target.get("page_range")}


def persist(s, job, response, sources, source):
    if job.target.get("documents"):
        return
    provider = "yahoo" if job.kind == "market_earnings" else "sec_document" if job.kind == "sec_earnings_document" else "sec_page"
    key = now().isoformat() if provider == "yahoo" else job.target.get("accession") or job.target["url"]
    identifier = (job.target["symbol"], provider, key)
    row = s.get(EarningsSource, identifier)
    data = {k: v for k, v in response.items() if k not in {"source_documents", "timing"}}
    # Tasks queued with the full-text address saved the header under its own address.
    url = header_url(job.target.get("url")) if provider == "sec_document" else job.target.get("url")
    content_hash = sources.get(url, source)["sha256"]
    if row:
        if provider == "sec_page":
            previous = {r["accessionNumber"]: r for r in row.data.get("rows", [])}
            previous.update({r["accessionNumber"]: r for r in data.get("rows", [])})
            data["rows"] = list(previous.values())
        row.data, row.source_hash, row.fetched_at = data, content_hash, now()
    else:
        s.add(EarningsSource(symbol=identifier[0], provider=provider, key=key, data=data, source_hash=content_hash, fetched_at=now()))


def apply_headers(rows, headers):
    """Prefer the Eastern acceptance clock in the filing header over the submissions stamp.

    The header is the filing's own record, so it replaces the stamp once read; it is flagged for review
    only when neither reading of the stamp (ahead, or exact UTC) is the header's instant.
    """
    for row in rows:
        header = headers.get(row.get("accessionNumber"))
        if not header:
            continue
        stamp = row.get("acceptanceDateTime")
        if stamp:
            instants = [datetime.fromisoformat(value.replace("Z", "+00:00")) for value in acceptance_candidates(stamp)]
            if datetime.fromisoformat(header) not in instants:
                row["source_warning"] = msg("events.dates.acceptance_conflict",
                                            submissions=announcement_time(stamp)[1], header=header)
        row["acceptanceDateTime"] = header


def get_dates(batch_id):
    with session() as s:
        batch = s.get(Batch, batch_id)
        if not batch or batch.kind != "earnings_dates":
            raise NotFoundError("events.not_found")
        symbol = batch.params["tickers"][0]
        pages = saved_pages(s, symbol)
        sources = s.scalars(select(EarningsSource).where(
            EarningsSource.symbol == symbol, EarningsSource.provider != "sec_page")
            .order_by(EarningsSource.fetched_at)).all()
        rows = [dict(r) for p in pages for r in p.data.get("rows", [])]
        headers = {p.key: p.data.get("accepted_at_header") for p in sources if p.provider == "sec_document"}
        apply_headers(rows, headers)
        yahoo = [dict(r, fetched_at=p.fetched_at.isoformat()) for p in sources if p.provider == "yahoo"
                 for r in p.data.get("records", [])]
        start, end = batch.params["start_date"], batch.params["end_date"]
        fiscal_end = next((p.data.get("fiscalYearEnd") for p in reversed(pages) if p.data.get("fiscalYearEnd")), None)
        events = merge_dates(symbol, rows, yahoo, fiscal_end, str(start), str(end))
        documents = {p.key: p for p in sources if p.provider == "sec_document"}
        for event in events:
            if event.get("accession"):
                document = documents.get(event["accession"])
                if document and not document.data.get("accepted_at_header"):
                    event.update(uncertain=True, source_warning=msg("events.dates.header_clock_missing"))
                event["header_status"] = ("review" if document and not document.data.get("accepted_at_header")
                                          else "verified" if document else "pending")
        from iirp.events.service import _preview_rows
        from iirp.models import RequestScope
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == batch.id))
        jobs = linked_jobs(s, scope.id)
        failed = {key for job in jobs if job.status not in ACTIVE
                  for key in job.checkpoint.get("header_errors", {})}
        waiting = {key for job in jobs if job.status in ACTIVE
                   for key in [job.checkpoint.get("header_waiting"), *job.checkpoint.get("header_errors", {})]}
        value = progress(s, scope, jobs, targets=document_targets(pages, str(start), str(end)))
        for event in events:
            if event["date_source"] == "yahoo" and (value["discovering"] or value["discovery_incomplete"]):
                event.update(session="unknown", announced_at=None, timing_pending=True)
            if event.get("header_status") == "pending" and event.get("accession") in failed:
                event["header_status"] = "failed"
            elif event.get("header_status") == "pending" and event.get("accession") in waiting:
                event["header_status"] = "waiting"
            if batch.status not in ACTIVE and event.get("header_status") in {"pending", "waiting"}:
                event["header_status"] = "unchecked"
        drop_uncertain_duplicates(events)
        return {"batch_id": batch.id, "status": batch.status, "events": _preview_rows(events),
                "progress": value,
                "errors": [] if batch.status in ACTIVE else list(dict.fromkeys(j.error for j in jobs if j.error)),
                "fetched_at": max((p.fetched_at.isoformat() for p in [*pages, *sources]), default=None)}


def document_targets(pages, start, end):
    """Unresolved date/session rows first, newest first within each priority.

    Each filing is checked independently; no issuer/year extrapolation is used.
    """
    rows = {r["accessionNumber"]: r for p in pages for r in p.data.get("rows", [])
            if r.get("form") in {"8-K", "8-K/A"} and r.get("url")
            and start <= r.get("filingDate", "") <= end
            and "2.02" in re.split(r"[,;\s]+", str(r.get("items", "")))}
    return [{"accession": key, "url": header_url(row["url"]), "timing_pending": submission_time(row)[3]}
            for key, row in sorted(rows.items(), key=lambda pair:
                (submission_time(pair[1])[3], pair[1]["filingDate"], pair[0]), reverse=True)]


def progress(s, scope, jobs, *, targets=None):
    # Planning fixes this set before the sequential task starts. Progress writes
    # read only keys, rather than decoding every submissions page per original.
    accessions = ([target["accession"] for target in targets] if targets is not None
                  else scope.checkpoint.get("header_accessions", []))
    saved = set(s.scalars(select(EarningsSource.key).where(EarningsSource.symbol == scope.symbol,
                                                          EarningsSource.provider == "sec_document")))
    checked = sum(accession in saved for accession in accessions)
    # Remaining seconds are measured provider+commit time, independent of task
    # count. Before the first observation use the shared 2/s budget plus overhead.
    samples = [j.checkpoint.get("header_pace_seconds", 0) for j in jobs]
    counts = [j.checkpoint.get("header_pace_count", 0) for j in jobs]
    per_header = sum(samples) / sum(counts) if sum(counts) else 0.8
    # Each group measures its own pace; groups running at once share the budget.
    per_header /= max(1, sum(j.kind == "sec_earnings_document" and j.status == "RUNNING" for j in jobs))
    remaining = len(accessions) - checked
    discovering = not scope.checkpoint.get("header_pages_available") or any(j.kind in {"sec_identity", "sec_earnings"}
                                  and j.status != "SUCCEEDED" for j in jobs)
    # A persisted main page may precede the next planner tick. Its declared
    # in-range archives already make discovery incomplete, even without a job.
    pages = s.execute(select(EarningsSource.key, EarningsSource.data["files"],
                             EarningsSource.data["page_range"]).where(
        EarningsSource.symbol == scope.symbol, EarningsSource.provider == "sec_page")).all()
    saved_pages = {key: bounds for key, _, bounds in pages}
    discovering = discovering or any(
        saved_pages.get("https://data.sec.gov/submissions/" + file["name"])
        != [file.get("filingFrom"), file.get("filingTo")]
        for _, files, _ in pages for file in files or []
        if file.get("filingTo", "9999") >= str(scope.start_date)
        and file.get("filingFrom", "0000") <= str(scope.end_date))
    # Failed discovery has a terminal state and a retry entry, rather than an
    # endless spinner for an archive that exhausted its fetch attempts.
    discovery_incomplete = discovering and scope.status not in ACTIVE
    discovering = discovering and scope.status in ACTIVE
    active = scope.status in ACTIVE and scope.status != "PAUSED" and any(
        j.status in ACTIVE and j.status != "PAUSED" for j in jobs)
    header_jobs = [j for j in jobs if j.kind == "sec_earnings_document" and j.status in ACTIVE
                   and any(d["accession"] not in saved for d in j.target.get("documents", [j.target]))]
    waiting_retry = active and bool(header_jobs) and all(j.status == "RETRY_WAIT" for j in header_jobs)
    estimating = active and not waiting_retry and not discovering
    pending = ([target["accession"] for target in targets if target["timing_pending"]] if targets is not None
               else scope.checkpoint.get("header_pending_accessions", []))
    failures = {key for j in jobs if j.status not in ACTIVE
                for key in j.checkpoint.get("header_errors", {}) if key not in saved}
    return {"checked": checked, "total": len(accessions), "failed": len(failures),
            "discovering": discovering, "discovery_incomplete": discovery_incomplete, "waiting_retry": waiting_retry,
            "remaining_seconds": math.ceil(remaining * max(0.525, per_header)) if estimating else None,
            "pending_remaining_seconds": math.ceil(sum(key not in saved for key in pending)
                                                   * max(0.525, per_header)) if estimating else None}


def update_progress(s, scope, jobs=None):
    value = progress(s, scope, jobs if jobs is not None else linked_jobs(s, scope.id))
    if value["discovering"]:
        message = msg("events.dates.discovering")
    elif value["waiting_retry"]:
        message = msg("events.dates.header_retry", count=value["total"] - value["checked"])
    elif value["remaining_seconds"] is not None:
        message = msg("events.dates.checking_progress", checked=value["checked"],
                      total=value["total"], seconds=value["remaining_seconds"])
    else:
        message = msg("events.dates.checked", checked=value["checked"], total=value["total"])
    scope.checkpoint = {**scope.checkpoint, "discovered_count": value["total"],
                        "parsed_count": value["checked"], "progress_message": message}
