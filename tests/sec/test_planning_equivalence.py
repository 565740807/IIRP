"""SEC scope planning reads only planning columns and still plans the same work.

Each case builds a scope with generated filings and linked document jobs, plans
it once with the row-by-row reference planner and once with ``plan_sec_scope``
(each in a rolled-back transaction), and compares every job added, in order,
the scope's links, status and checkpoint, and the remaining queue budgets.
"""

import random
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

import pytest
from iirp.db import session
from iirp.insider.common import ET
from iirp.jobs import batches
from iirp.market.yahoo import digest
from iirp.models import Batch, BatchJob, Filing, Job, RequestScope
from iirp.sec.planning import plan_sec_scope
from sqlalchemy import func, insert, select

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401
from tests.sec.planning_reference import reference_plan_sec_scope

MONDAY = datetime(2026, 11, 2, 12, tzinfo=ET)
WEEK = MONDAY.strftime("%G-W%V")
FORMS = ("4", "4/A", "3", "3/A", "5", "144")
GENERATED = "00000000-0000-4000-8000-"
LINKED_STATUSES = (
    ("SUCCEEDED", None, 60), ("QUEUED", None, 10), ("RUNNING", None, 5),
    ("RETRY_WAIT", "database busy", 10), ("FAILED", "document failed", 10),
    ("CANCELLED", None, 5),
)


@dataclass
class Case:
    filings: int = 3000
    links: int = 300
    shared: int = 40
    kind: str = "sec_history"
    trigger: str = "automatic"
    params: dict = field(default_factory=lambda: {"intent": "refresh"})
    parsed_recent: float = 0.7
    parsed_old: float = 0.95
    discovery: str = "done"


CASES = {
    "weekly_refresh": Case(filings=30000, links=3000, shared=120),
    "weekly_discovery_pending": Case(discovery="pending"),
    "weekly_rechecks_only": Case(parsed_recent=1.0, parsed_old=1.0),
    "manual_refresh": Case(trigger="manual", params={"reconcile_documents": True}),
    "history": Case(trigger="manual", params={}),
    "history_all_parsed": Case(trigger="manual", params={}, links=0, shared=0,
                               parsed_recent=1.0, parsed_old=1.0),
    "empty_scope": Case(filings=0, links=0, shared=0, discovery="none"),
    "latest": Case(kind="sec_latest", trigger="manual", params={}, discovery="latest"),
}
BUDGETS = [(0, 0, 100), (8, 8, 100), (40, 8, 5), (300, 8, 100)]


def document_target(filing):
    target = {
        "accession": filing["accession"], "form": filing["form"], "index_url": filing["index_url"],
        "filing_date": filing["filing_date"] and filing["filing_date"].isoformat(),
        "accepted_at": filing["accepted_at"] and filing["accepted_at"].isoformat(),
        "reconcile_round": WEEK,
    }
    if filing["index_url"].endswith("-index.html"):
        target["submission_url"] = filing["index_url"].rsplit("-index.", 1)[0] + ".txt"
    return target


def job_row(rng, kind, target, sequence, status=None, error=None, checkpoint=None):
    if status is None:
        status, error = rng.choices([(value, text) for value, text, _ in LINKED_STATUSES],
                                    [weight for *_, weight in LINKED_STATUSES])[0]
    return {
        "id": f"{GENERATED}{sequence:012d}", "kind": kind, "title": "SYNTHETIC",
        "target": target, "idempotency_key": digest([kind, target]), "status": status,
        "error": error, "priority": 30, "checkpoint": checkpoint or {},
        "created_at": MONDAY + timedelta(seconds=sequence),
    }


def filing_rows(rng, case, start, end):
    days = (end - start).days + 20
    rows = []
    for number in range(case.filings):
        day = start - timedelta(days=10) + timedelta(days=number % days)
        recent = day >= MONDAY.date() - timedelta(days=14)
        accession = f"{1000 + number % 997:010d}-26-{number:06d}"
        accepted = (None if rng.random() < 0.05 else
                    datetime.combine(day, datetime.min.time(), ET) + timedelta(minutes=rng.randrange(1440)))
        index_url = rng.choice((f"{accession}-index.html", f"{accession}-index.htm", f"{accession}.txt"))
        rows.append({
            "accession": accession, "form": rng.choice(FORMS),
            "filing_date": None if rng.random() < 0.01 else day, "accepted_at": accepted,
            "index_url": "https://www.sec.gov/Archives/edgar/data/1/" + index_url,
            "visible": rng.random() >= 0.02,
            "current_version": (f"version-{number}" if rng.random() < (
                case.parsed_recent if recent else case.parsed_old) else None),
        })
    return rows


def scope_with(s, name, case, start, end):
    batch = Batch(request_id=name, scope_key=name, kind=case.kind, title="SYNTHETIC scope",
                  params=case.params, trigger=case.trigger, created_at=MONDAY)
    s.add(batch)
    s.flush()
    scope = RequestScope(batch_id=batch.id, symbol="SEC", start_date=start, end_date=end)
    s.add(scope)
    s.flush()
    return batch, scope


def build(name, case):
    """The scope's identifiers once its filings, discovery and document jobs exist."""
    rng = random.Random(name)
    start, end = date(2026, 5, 1), date(2026, 10, 31)
    with session() as s, s.begin():
        batch, scope = scope_with(s, name, case, start, end)
        other_batch, other = scope_with(s, name + "-other", Case(), start, end)
        filings = filing_rows(rng, case, start, end)
        if filings:
            s.execute(insert(Filing), filings)
        if case.discovery in ("done", "pending"):
            # The planner's own discovery jobs, then the state this case needs.
            plan_sec_scope(s, scope, batch, [3])
            discovered = list(s.scalars(select(Job).where(Job.kind == "sec_discover")))
            for index, job in enumerate(discovered):
                job.status = "SUCCEEDED" if case.discovery == "done" or index else "RUNNING"
                job.checkpoint = {"sec_scan": {"complete": job.status == "SUCCEEDED"}}
            # Accessions announced by discovery outside the scope's dates are planned too.
            discovered[0].checkpoint = {**discovered[0].checkpoint, "discovered_accessions": [
                row["accession"] for row in filings if row["filing_date"] and row["filing_date"] < start
            ][:25]}
            s.flush()
        candidates = [row for row in filings if row["visible"]]
        rng.shuffle(candidates)
        jobs, links = [], []
        if case.discovery == "latest":
            jobs.append(job_row(rng, "sec_discover", {"mode": "latest"}, 0, "CANCELLED",
                                checkpoint={"discovered_accessions": [
                                    row["accession"] for row in candidates[-30:]]}))
            links.append({"scope_id": scope.id, "job_id": jobs[-1]["id"], "active": True})
        for number, filing in enumerate(candidates[:case.links], start=1):
            target = document_target(filing)
            if number % 9 == 0:
                target["reconcile_round"] = "2026-W44"
            jobs.append(job_row(rng, "sec_document", target, number))
            links.append({"scope_id": scope.id, "job_id": jobs[-1]["id"],
                          "active": number % 50 != 0})
        for number, filing in enumerate(candidates[case.links:case.links + case.shared],
                                        start=case.links + 1):
            target = document_target(filing)
            if number % 4 == 0:
                target["reconcile_round"] = "2026-W44"
            jobs.append(job_row(rng, "sec_document", target, number))
            links.append({"scope_id": other.id, "job_id": jobs[-1]["id"], "active": True})
        if jobs:
            s.execute(insert(Job), jobs)
            s.execute(insert(BatchJob), links)
        return batch.id, scope.id


def planned(planner, identifiers, budget, monkeypatch):
    batch_id, scope_id = identifiers
    calls = []
    add_job = batches.add_job

    def recorded(s, scope, kind, target, priority=10, **options):
        job = add_job(s, scope, kind, target, priority, **options)
        existing = job.id.startswith(GENERATED)
        calls.append((kind, target, priority, job.idempotency_key, existing and job.id))
        return job

    capacity, latest, link = ([value] for value in budget)
    with monkeypatch.context() as patched, session() as s:
        patched.setattr(batches, "add_job", recorded)
        try:
            batch, scope = s.get(Batch, batch_id), s.get(RequestScope, scope_id)
            planner(s, scope, batch, capacity, latest_capacity=latest, document_link_capacity=link)
            s.flush()
            linked = sorted(s.execute(
                select(Job.idempotency_key, Job.kind, Job.status, Job.priority, BatchJob.active)
                .join(BatchJob, BatchJob.job_id == Job.id).where(BatchJob.scope_id == scope_id)
            ).all())
            return {
                "calls": calls, "linked": linked,
                "jobs": s.scalar(select(func.count()).select_from(Job)),
                "status": scope.status, "wait_reason": scope.wait_reason,
                "checkpoint": scope.checkpoint, "budgets": (capacity, latest, link),
            }
        finally:
            s.rollback()


@pytest.mark.parametrize("name", CASES)
def test_column_planning_matches_row_planning(name, monkeypatch):
    identifiers = build(name, CASES[name])
    for budget in BUDGETS:
        expected = planned(reference_plan_sec_scope, identifiers, budget, monkeypatch)
        actual = planned(plan_sec_scope, identifiers, budget, monkeypatch)
        assert actual == expected, budget
    if name == "weekly_refresh":
        # The large weekly case exercises every path being compared.
        checkpoint = expected["checkpoint"]
        assert checkpoint["discovered_count"] > 25000
        assert 0 < checkpoint["remaining_rechecks"] and 0 < checkpoint["remaining_documents"]
        assert checkpoint["unscheduled_documents"] and expected["calls"]
        assert any(call[4] for call in expected["calls"])  # Shared with another scope.
