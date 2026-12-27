"""The requests a page made on its own before, recorded as a person's, become automatic once.

Uses a disposable iirp_v1_test_* database.
"""
import importlib.util
from datetime import timedelta

from alembic import command
from iirp.config import ROOT
from iirp.db import engine, session
from iirp.extensions import alembic_config
from iirp.models import Batch, BatchJob, Job, RequestScope, Subscription, now
from sqlalchemy import inspect, select, text

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401

REVISION = "0040_page_requests_automatic"


def migration():
    path = ROOT / "migrations/versions" / f"{REVISION}.py"
    spec = importlib.util.spec_from_file_location(REVISION, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def legacy(s, name, kind, target, *, priority, subscriptions=("manual",)):
    """A job as the earlier code recorded it: the default (manual) trigger."""
    stamp = now() - timedelta(days=45)
    s.add(Job(id=name, kind=kind, title=name, target=target, idempotency_key=name,
              status="SUCCEEDED", trigger="manual", priority=priority, created_at=stamp,
              updated_at=stamp, finished_at=stamp))
    s.flush()
    for source in subscriptions:
        s.add(Subscription(job_id=name, source=source, active=True))


def recorded():
    with session() as s:
        return {job.id: (job.trigger, sorted(s.scalars(select(Subscription.source).where(
                    Subscription.job_id == job.id))))
                for job in s.scalars(select(Job))}


def batch_indexes():
    return ({item["name"] for item in inspect(engine()).get_indexes("batch")}
            | {item["name"] for item in inspect(engine()).get_indexes("request_receipt")})


def test_page_requests_recorded_before_become_automatic_and_nothing_else_changes():
    config = alembic_config()
    new = {"ix_batch_automatic_settled", "ix_batch_parent", "ix_request_receipt_batch_id"}
    command.downgrade(config, migration().down_revision)
    assert not new & batch_indexes()
    with session() as s, s.begin():
        legacy(s, "quotes", "market_stock_quotes", {"symbols": ["AAPL"]}, priority=-20)
        legacy(s, "session-quote", "market_quote",
               {"symbol": "^GSPC", "round": "provisional:2026-11-03T17:05"}, priority=-20)
        legacy(s, "identity", "market_identity", {"symbol": "ARM", "security_id": "s1"},
               priority=-10)
        # "Update now" links its quote refresh to its batch; a person's search; a retried
        # identity with more in its target; a quote refresh a schedule also waits for.
        legacy(s, "update-now", "market_stock_quotes", {"symbols": ["MSFT"]}, priority=10,
               subscriptions=())
        s.add(Batch(id="update", request_id="update", scope_key="update",
                    kind="market_history", title="update", params={}))
        s.flush()
        s.add(RequestScope(id="update", batch_id="update", symbol="MSFT"))
        s.flush()
        s.add(BatchJob(scope_id="update", job_id="update-now", active=True))
        legacy(s, "search", "sec_identity", {"query": "ARM"}, priority=10)
        legacy(s, "linked-identity", "market_identity",
               {"symbol": "ARM", "security_id": "s1", "round": "x"}, priority=-10)
        legacy(s, "shared", "market_stock_quotes", {"symbols": ["NVDA"]}, priority=-20,
               subscriptions=("manual", "automatic"))
    before = recorded()

    command.upgrade(config, "heads")

    assert new <= batch_indexes()
    after = recorded()
    page = {"quotes", "session-quote", "identity"}
    assert {name: after[name] for name in page} == {
        name: ("automatic", ["page"]) for name in page}
    assert {name: after[name] for name in after if name not in page} == {
        name: before[name] for name in before if name not in page}
    # Running it again changes nothing.
    with session() as s, s.begin():
        assert s.execute(text(migration().MARK_PAGE_REQUESTS)).rowcount == 0
    assert recorded() == after
