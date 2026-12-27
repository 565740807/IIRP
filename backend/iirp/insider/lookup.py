"""Insider lookup: companies by ticker or name, people by name.

Local data answers first. A query not found locally goes to SEC through a
durable job (the API never waits on a source): a ticker is matched in SEC's
company ticker list, a name in EDGAR's company and person search. Choosing a
result fetches that entity's filings of the chosen range (``sec_entity``).
"""

import hashlib
import json
import re
from datetime import date

from dateutil.relativedelta import relativedelta
from sqlalchemy import and_, case, false, func, literal_column, or_, select

from iirp.insider.common import ET, _cik
from iirp.insider.overview import states_any
from iirp.insider.prices import issuer_code_context
from iirp.insider.views import _ticker_read_view
from iirp.messages import NotFoundError, UserError
from iirp.models import (
    Batch,
    IndexConstituent,
    Issuer,
    IssuerPredecessor,
    Job,
    Owner,
    TransactionEvent,
    now,
)

TICKERISH = re.compile(r"[A-Za-z][A-Za-z0-9.\-]{0,9}")
LIMIT = 10


def _words(query: str) -> list[str]:
    return [word for word in re.split(r"[\s,]+", query) if word][:6]


def _like(word: str) -> str:
    return "%" + word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def begins(name, query: str):
    """SQL, never null: the name begins with the query as whole words ("Visa" in VISA INC.)."""
    pattern = "^" + re.escape(" ".join(query.split())) + r"\M"
    return func.coalesce(name.regexp_match(pattern, flags="i"), false())


def issuer_by_code(query: str):
    """SQL, never null: (SEC lists the code for the company, its filed ticker text states it).
    Most former companies have neither text, and a null would sort before every match."""
    code = query.strip().upper().replace(".", "-")
    return (func.coalesce(states_any(Issuer.sec_tickers, [code]), false()),
            func.coalesce(or_(func.upper(Issuer.ticker) == query.strip().upper(),
                              states_any(Issuer.ticker, [code])), false()))


def issuer_order(query: str):
    """Best first: SEC's code, the filed code, a name beginning with the query, any other; in
    each, members of the index lists, then companies SEC still lists, then by name."""
    listed, filed = issuer_by_code(query)
    member = select(IndexConstituent.ticker).where(IndexConstituent.cik == Issuer.id).exists()
    return (case((listed, 0), (filed, 1), (begins(Issuer.name, query), 2), else_=3),
            member.desc(), Issuer.sec_tickers.is_(None), Issuer.name)


def local_lookup(s, query: str) -> dict:
    """Saved companies (a code SEC lists or its filings state, or every word in the name; best
    first, ``issuer_order``) and people (every word; names beginning with the query first).

    A predecessor issuer (``iirp.market.predecessors``) is found by its historical ticker
    and names its successor."""
    query = query.strip()
    if not query:
        return {"companies": [], "people": []}
    if len(query) > 100:
        raise UserError("search.too_long", max=100)
    words = _words(query)
    by_name = [Issuer.name.ilike(_like(word)) for word in words]
    # A code SEC lists for the CIK finds the company too, whatever its filings state.
    conditions = [*issuer_by_code(query), and_(*by_name)]
    if query.isdigit() and len(query) <= 10:
        conditions.append(Issuer.id == query.zfill(10))
    companies = s.scalars(
        select(Issuer).where(or_(*conditions))
        .order_by(*issuer_order(query)).limit(LIMIT)
    ).all()
    contexts = issuer_code_context(s, [(row.id, row.ticker) for row in companies])
    people = s.scalars(
        select(Owner).where(and_(*[Owner.name.ilike(_like(word)) for word in words]))
        .order_by(begins(Owner.name, query).desc(), Owner.name).limit(LIMIT)
    ).all()
    last_company = _last_trades(s, [row.id for row in companies], "issuer")
    successors = {old: {"cik": cik, "name": name} for old, cik, name in s.execute(
        select(IssuerPredecessor.predecessor_id, Issuer.id, Issuer.name)
        .join(Issuer, Issuer.id == IssuerPredecessor.successor_id)
        .where(IssuerPredecessor.predecessor_id.in_([row.id for row in companies])))}
    last_person = _last_trades(s, [row.id for row in people], "owner")
    return {
        "companies": [{"cik": row.id, "name": row.name,
                       **_ticker_read_view({"ticker": row.ticker}, **contexts.get(row.id, {})),
                       "last_trade": last_company.get(row.id),
                       "successor": successors.get(row.id)} for row in companies],
        "people": [{"cik": row.id, "name": row.name, "last_trade": last_person.get(row.id)} for row in people],
    }


def _last_trades(s, ids, kind):
    """Most recent transaction date per entity, to tell active results apart; a date misprinted
    in a filing as one still to come does not count."""
    if not ids:
        return {}
    past = TransactionEvent.transaction_date <= now().astimezone(ET).date()
    if kind == "issuer":
        # The end of each company's range in ix_event_issuer_date; one statement grouping their
        # rows reads all of them, seconds from the disk for ten large companies.
        latest = select(func.max(TransactionEvent.transaction_date)).where(
            TransactionEvent.issuer_id == Issuer.id, past).scalar_subquery()
        rows = s.execute(select(Issuer.id, latest).where(Issuer.id.in_(ids)))
        return {key: value.isoformat() if value else None for key, value in rows}
    from iirp.insider.entities import _latest_filer_versions

    result = {}
    for identifier in ids:
        # The trade days of each of the filer's companies' newest filing: reading every row the
        # filer ever filed takes seconds for a prolific one.
        newest = _latest_filer_versions(identifier)
        value = s.scalar(select(func.max(TransactionEvent.transaction_date))
                         .join(newest, newest.c.version_id == TransactionEvent.version_id)
                         .where(past))
        result[identifier] = value.isoformat() if value else None
    return result


def _job_key(kind, target):
    return hashlib.sha256(json.dumps([kind, target], sort_keys=True).encode()).hexdigest()


def start_sec_lookup(query: str) -> Job:
    """One SEC lookup per query and day; the same query again reuses its result."""
    from iirp.db import session
    from iirp.jobs.queue import create_job

    query = " ".join(_words(query.strip()))
    if not query or len(query) > 100:
        raise UserError("search.too_long", max=100)
    mode = "ticker" if TICKERISH.fullmatch(query) else "name"
    target = {"query": query.upper() if mode == "ticker" else query, "mode": mode,
              "round": now().astimezone(ET).date().isoformat()}
    with session() as s:
        done = s.scalar(select(Job).where(Job.idempotency_key == _job_key("sec_identity", target),
                                          Job.status == "SUCCEEDED").limit(1))
        if done is not None:
            s.expunge(done)
            return done
    job, _ = create_job("sec_identity", target)
    return job


def lookup_result(s, job_id: str) -> dict:
    """Status of a SEC lookup and its candidates, marked when already saved locally."""
    job = s.get(Job, job_id)
    if job is None or job.kind != "sec_identity" or not job.target.get("query"):
        raise NotFoundError("job.not_found")
    candidates = (job.result or {}).get("candidates", []) if job.status == "SUCCEEDED" else []
    ciks = [row["cik"] for row in candidates]
    issuers = set(s.scalars(select(Issuer.id).where(Issuer.id.in_(ciks)))) if ciks else set()
    owners = set(s.scalars(select(Owner.id).where(Owner.id.in_(ciks)))) if ciks else set()
    from iirp.market.classification import Memberships

    members = Memberships(s)
    return {
        "job_id": job.id,
        "status": job.status,
        "error": job.error,
        "query": job.target["query"],
        "candidates": [
            {**row, "kind": "company" if row.get("tickers") or row["cik"] in issuers else "person",
             "local": row["cik"] in issuers or row["cik"] in owners,
             "indexes": members.of(row["cik"], tickers=row.get("tickers") or [])}
            for row in candidates
        ],
    }


def fetch_entity(cik: str, kind: str, name: str | None, *, months: int | None = None,
                 start_date: date | None = None) -> dict:
    """Fetch an entity's ownership filings since the chosen start (default 6 months)."""
    from iirp.db import session
    from iirp.jobs.batch_views import batch_view
    from iirp.jobs.batches import _create
    from iirp.jobs.providers import sec_configured

    if not sec_configured():
        raise UserError("sec.user_agent_required")
    cik = _cik(cik)
    if kind not in {"company", "person"}:
        raise UserError("insider.entity_kind_invalid")
    today = now().astimezone(ET).date()
    start = start_date or today - relativedelta(months=months or 6)
    if start > today:
        raise UserError("common.start_after_end")
    params = {"kind": "sec_entity", "cik": cik, "role": kind, "name": (name or "")[:200] or None,
              "start_date": start.isoformat(), "end_date": today.isoformat()}
    params["request_id"] = "sec-entity-" + hashlib.sha256(json.dumps(params, sort_keys=True).encode()).hexdigest()[:40]
    with session() as s, s.begin():
        batch, reused = _create(s, params)
        return {"batch_id": batch.id, "reused": reused, "batch": batch_view(s, batch)}


def entity_fetch_state(s, kind: str, cik: str) -> dict | None:
    """The latest SEC fetch for this entity, for the page's progress line."""
    # The kind and the key written as ix_batch_sec_entity_cik's literals, so a prepared
    # statement's plan can use the index.
    batch = s.scalar(select(Batch).where(Batch.kind == literal_column("'sec_entity'"),
                                         Batch.params.op("->>")(literal_column("'cik'"))
                                         == _cik(cik))
                     .order_by(Batch.created_at.desc()).limit(1))
    if batch is None:
        return None
    from iirp.models import RequestScope

    scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == batch.id).limit(1))
    checkpoint = scope.checkpoint if scope else {}
    return {"batch_id": batch.id, "status": batch.status, "created_at": batch.created_at.isoformat(),
            "start_date": batch.params.get("start_date"),
            "discovered": checkpoint.get("discovered_count"), "parsed": checkpoint.get("parsed_count"),
            "error": scope.wait_reason if scope else None}
