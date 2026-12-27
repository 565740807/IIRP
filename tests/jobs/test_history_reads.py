"""The coordinator round and the status reads pages poll do not read finished history.

Finished jobs keep their subscriptions, settled demands keep their scopes and job links, and
long-term series keep every daily bar; all of these only grow. A statement that answers
"is there live work" or "what is saved" from those rows reads more each day, even through
an index: an index on the state still reads every settled demand when settled ones share
the state it asks for. Here the round runs over a history of such rows, and each statement
it runs is executed with EXPLAIN ANALYZE, for its values and as the generic plan a prepared
statement may get; no step may read a number of rows that grows with that history.
Uses a disposable iirp_v1_test_* database.
"""
import re
from datetime import timedelta

import pytest
from iirp.db import engine, session
from iirp.market.long_prices import history_start
from iirp.models import LongPriceSeries, now
from sqlalchemy import text

from tests.jobs.test_lifecycle import (  # noqa: F401
    clean_lifecycle,
    lifecycle_database,
    seed_security,
)
from tests.jobs.test_probe_scans import (  # noqa: F401
    busy,
    captured,
    core_only,
    label,
    literal,
    nodes,
    round_calls,
)

# Rows of each kind of history; a step reading a tenth of this many is reading the history.
HISTORY = 2000
LIMIT = HISTORY // 10
WATCHED = {"job", "job_subscription", "batch", "request_scope", "batch_job", "long_price_bar"}


def seed_history():
    """Finished quote refreshes with their manual subscriptions, automatic jobs with theirs,
    settled latest-filing demands that ended with gaps, and bars of saved series."""
    long_ago = now() - timedelta(days=20)
    with session() as s, s.begin():
        s.execute(text("""
            INSERT INTO job (id, kind, title, target, idempotency_key, status, trigger, priority,
                             control_version, progress_done, progress_total, checkpoint, attempts,
                             available_at, created_at, updated_at, finished_at)
            SELECT 'hist-' || g, CASE WHEN g % 2 = 0 THEN 'market_stock_quotes'
                                      ELSE 'sec_document' END,
                   'history', '{}'::jsonb, md5('hist-' || g), 'SUCCEEDED',
                   CASE WHEN g % 2 = 0 THEN 'manual' ELSE 'automatic' END, 10, 0, 1, 1,
                   '{}'::jsonb, 1, :at, :at, :at, :at
            FROM generate_series(1, :n) AS g"""), {"n": 2 * HISTORY, "at": long_ago})
        s.execute(text("""
            INSERT INTO job_subscription (job_id, source, active)
            SELECT id, trigger, true FROM job WHERE id LIKE 'hist-%'"""))
        s.execute(text("""
            INSERT INTO batch (id, request_id, scope_key, kind, title, params, trigger, status,
                               control_version, created_at, updated_at)
            SELECT 'hist-batch-' || g, 'hist-batch-' || g, md5('hist-batch-' || g), 'sec_latest',
                   'history', '{}'::jsonb, 'automatic', 'PARTIAL', 0, :at, :at
            FROM generate_series(1, :n) AS g"""), {"n": HISTORY, "at": long_ago})
        s.execute(text("""
            INSERT INTO request_scope (id, batch_id, symbol, status, checkpoint)
            SELECT 'hist-scope-' || g, 'hist-batch-' || g, 'HIST', 'PARTIAL', '{}'::jsonb
            FROM generate_series(1, :n) AS g"""), {"n": HISTORY})
        s.execute(text("""
            INSERT INTO batch_job (scope_id, job_id, active)
            SELECT 'hist-scope-' || g, 'hist-' || (2 * g - 1), true
            FROM generate_series(1, :n) AS g"""), {"n": HISTORY})
    # Two sector funds with a long history among other saved series.
    for number, symbol in enumerate(("XLK", "XLV", *(f"HIST{n}" for n in range(30)))):
        security = seed_security(symbol)
        first = history_start()  # nothing for the round to trim
        days = HISTORY if number < 2 else 100
        with session() as s, s.begin():
            series = LongPriceSeries(symbol=symbol, security_id=security, retain_from=first,
                                     start_date=first, needs_full=False)
            s.add(series)
            s.flush()
            s.execute(text("""
                INSERT INTO long_price_bar (cache_id, session_date, open, high, low, close,
                                            volume, status)
                SELECT :id, CAST(:first AS date) + g, 10, 11, 9, 10, 100, 'VALID'
                FROM generate_series(0, :n - 1) AS g"""),
                {"id": series.id, "first": first, "n": days})
            last = first + timedelta(days=days - 1)
            series.end_date = series.complete_through = last
            series.fetched_at = now()
            series.details = {"records": days, "first_bar": str(first),
                              "last_bar": str(last)}
    with engine().connect() as connection:
        connection.execute(text("ANALYZE"))
        connection.commit()


def read(step):
    """Rows a step read: those it returned and those it read and dropped, over all loops."""
    per_loop = (step.get("Actual Rows", 0) + step.get("Rows Removed by Filter", 0)
                + step.get("Rows Removed by Index Recheck", 0))
    return per_loop * step.get("Actual Loops", 1)


def executed(statement, parameters):
    """Each step of the statement as run for its values and as the generic plan, sequential
    scans off: a scan still chosen, or an index read that walks the history, is counted."""
    names = list(dict.fromkeys(re.findall(r"%\((\w+)\)s", statement)))
    prepared = re.sub(r"%\((\w+)\)s", lambda m: f"${names.index(m.group(1)) + 1}", statement)
    values = ", ".join(literal(parameters[name]) for name in names)
    with engine().connect() as connection:
        # As in test_probe_scans: on the small test tables a scan would be the cheaper plan.
        connection.exec_driver_sql("SET LOCAL enable_seqscan = off")
        custom = connection.exec_driver_sql("EXPLAIN (ANALYZE, FORMAT JSON) " + statement,
                                            parameters).scalar()
        connection.exec_driver_sql("SET LOCAL plan_cache_mode = force_generic_plan")
        connection.exec_driver_sql("PREPARE probe AS " + prepared.replace("%%", "%"))
        generic = connection.exec_driver_sql(
            "EXPLAIN (ANALYZE, FORMAT JSON) EXECUTE probe"
            + (f"({values})" if names else "")).scalar()
        connection.exec_driver_sql("DEALLOCATE probe")
        connection.rollback()
    return [*nodes(custom[0]["Plan"]), *nodes(generic[0]["Plan"])]


def status_calls():
    """The long-term price status and the sector pages, which read saved bars."""
    from iirp.analysis.sectors import performance
    from iirp.market.long_prices import status

    def reads():
        with session() as s:
            status(s)
            performance(s)

    return [reads]


# The claimed jobs' leases must still be live while every statement is explained.
@pytest.mark.alone
def test_round_reads_do_not_grow_with_history():
    busy()
    seed_history()
    statements = captured([*round_calls(), *status_calls()])
    grown = {}
    for statement, parameters in statements:
        for step in executed(statement, parameters or {}):
            if step.get("Relation Name") in WATCHED and read(step) >= LIMIT:
                grown.setdefault(label(statement), set()).add(
                    f"{step['Relation Name']} {step['Node Type']} {round(read(step))}")
    assert grown == {}, "\n".join(f"{key}: {sorted(steps)}" for key, steps in grown.items())
