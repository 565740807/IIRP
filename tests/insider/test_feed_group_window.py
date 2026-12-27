"""A company's feed group of one acceptance day reads only the rows that can belong to it:
the day's range of ``accepted_at`` plus the rows with an original acceptance time. The rows
and the published groups are exactly those of the statement that read every row of the
company, whichever of a row's two times is earlier.

Uses a disposable iirp_v1_test_* database.
"""

from datetime import date, datetime, time, timedelta

import pytest
from iirp.db import session
from iirp.insider import views
from iirp.insider.common import ET, FILING_DATE_ONLY
from iirp.insider.records import resolve_amendment
from iirp.models import AmendmentRelation, FeedRevision, TransactionEvent
from sqlalchemy import func, select, text, true
from sqlalchemy.dialects import postgresql

from tests.insider.test_overview import seed
from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401
from tests.sec.test_sec_facts import FIXTURE, save

A, B = "0000000101", "0000000102"
DAY = date(2026, 10, 8)
EARLY = date(2016, 3, 1)


def at(day, hour=0, minute=0, *, microsecond=0):
    return datetime.combine(day, time(hour, minute, microsecond=microsecond), tzinfo=ET)


def original(instant):
    return {"original_accepted_at": instant.isoformat() if instant else None}


def bounds(day):
    return at(day), at(day + timedelta(days=1))


def seed_cases(s):
    """Rows on both sides of every edge of DAY's group, and each kind of original time."""
    end = at(DAY + timedelta(days=1))
    cases = {
        "plain": seed(s, issuer=A, accepted=at(DAY, 10)),
        "at_start": seed(s, issuer=A, accepted=at(DAY)),
        "before_start": seed(s, issuer=A, accepted=at(DAY) - timedelta(microseconds=1)),
        "at_end": seed(s, issuer=A, accepted=end),
        "before_end": seed(s, issuer=A, accepted=end - timedelta(microseconds=1)),
        "early": seed(s, issuer=A, day=EARLY, accepted=at(EARLY, 15)),
        "early_next": seed(s, issuer=A, day=EARLY, accepted=at(EARLY + timedelta(days=1), 9)),
        # A correction accepted five days later, grouped at its original filing.
        "corrected": seed(s, issuer=A, accepted=at(DAY + timedelta(days=5), 11),
                          data=original(at(DAY, 15))),
        # An original time later than the row's own acceptance still decides the group.
        "original_later": seed(s, issuer=A, accepted=at(DAY - timedelta(days=2), 11),
                               data=original(at(DAY, 16))),
        "original_at_end": seed(s, issuer=A, accepted=at(DAY - timedelta(days=1), 12),
                                data=original(end)),
        "original_from_early": seed(s, issuer=A, accepted=at(DAY, 12),
                                    data=original(at(EARLY, 12))),
        "original_null": seed(s, issuer=A, accepted=at(DAY, 13), data=original(None)),
        "original_no_accepted": seed(s, issuer=A, accepted=None, data=original(at(DAY, 14))),
        "no_times": seed(s, issuer=A, accepted=None),
        "review": seed(s, issuer=A, accepted=at(DAY, 9), status="NEEDS_REVIEW",
                       data={"form": "4/A"}),
        "superseded": seed(s, issuer=A, accepted=at(DAY, 9), status="SUPERSEDED"),
        "hidden": seed(s, issuer=A, accepted=at(DAY, 9), visible=False),
        "date_only": seed(s, issuer=A, accepted=at(DAY),
                          data={"accepted_at_basis": FILING_DATE_ONLY}),
        "other_issuer": seed(s, ticker="OTHR", issuer=B, accepted=at(DAY, 10)),
        "other_corrected": seed(s, ticker="OTHR", issuer=B, accepted=at(DAY, 10),
                                data=original(at(DAY - timedelta(days=3), 10))),
    }
    return {name: event.id for name, event in cases.items()}


def grid(s):
    """Every company and every acceptance day the rows name, with the day either side."""
    days = set()
    for accepted, raw in s.execute(select(TransactionEvent.accepted_at,
                                          TransactionEvent.data["original_accepted_at"].astext)):
        for instant in (accepted, raw and datetime.fromisoformat(raw)):
            if instant:
                day = instant.astimezone(ET).date()
                days |= {day - timedelta(days=1), day, day + timedelta(days=1)}
    return [(issuer, day) for issuer in (A, B) for day in sorted(days)]


def read(s, statement):
    return list(s.scalars(statement.with_only_columns(TransactionEvent.id)))


def every_row(monkeypatch):
    """The statements as they were before: every row of the company, then the group time."""
    monkeypatch.setattr(views, "_group_candidates", lambda *_: true())


def test_group_rows_match_reading_every_row_of_the_company(monkeypatch):
    with session() as s, s.begin():
        ids = seed_cases(s)
        cells = grid(s)
        narrowed = {(issuer, day): (read(s, views._group_rows(issuer, *bounds(day))),
                                    read(s, views._group_updates(issuer, *bounds(day))))
                    for issuer, day in cells}
        every_row(monkeypatch)
        assert narrowed == {(issuer, day): (read(s, views._group_rows(issuer, *bounds(day))),
                                            read(s, views._group_updates(issuer, *bounds(day))))
                            for issuer, day in cells}
    name = {value: key for key, value in ids.items()}
    rows = {cell: sorted(name[i] for i in found[0]) for cell, found in narrowed.items()}
    updates = {cell: sorted(name[i] for i in found[1]) for cell, found in narrowed.items()}
    assert rows[(A, DAY)] == sorted(["plain", "at_start", "before_end", "corrected",
                                     "original_later", "original_no_accepted", "original_null",
                                     "review"])
    assert rows[(A, DAY - timedelta(days=1))] == ["before_start"]
    assert rows[(A, DAY + timedelta(days=1))] == ["at_end", "original_at_end"]
    assert rows[(A, EARLY)] == ["early", "original_from_early"]
    assert rows[(A, EARLY + timedelta(days=1))] == ["early_next"]
    assert rows[(B, DAY)] == ["other_issuer"]
    assert rows[(B, DAY - timedelta(days=3))] == ["other_corrected"]
    assert updates[(A, DAY + timedelta(days=5))] == ["corrected"]
    assert updates[(A, DAY)] == ["original_from_early"]
    assert updates[(B, DAY)] == ["other_corrected"]
    assert sum(len(found) for found in updates.values()) == 3


def test_published_groups_match_reading_every_row_of_the_company(monkeypatch):
    with session() as s, s.begin():
        seed_cases(s)
        cells = set(grid(s))
        with monkeypatch.context() as patch:
            every_row(patch)
            views._refresh_groups(s, cells)
        published = s.scalar(select(func.count()).select_from(FeedRevision))
        assert published >= 8
        views._refresh_groups(s, cells)  # An unchanged group publishes no new revision.
        assert s.scalar(select(func.count()).select_from(FeedRevision)) == published


def test_a_correction_resolved_against_a_later_filing_stays_in_that_filing_group():
    """Resolving a correction does not check which filing came first; the group still holds."""
    amended = (FIXTURE.read_bytes()
               .replace(b"<documentType>4</documentType>", b"<documentType>4/A</documentType>")
               .replace(b"<value>25.25</value>", b"<value>26.00</value>"))
    with session() as s, s.begin():
        save(s, accession="0000000123-26-000003", accepted="2026-09-03T18:00:00-04:00")
        save(s, amended, "0000000123-26-000002", "2026-09-01T18:00:00-04:00")
        purchase = TransactionEvent.data["code"].astext == "P"
        later = s.scalar(select(TransactionEvent).where(
            TransactionEvent.accession == "0000000123-26-000003", purchase))
        correction = s.scalar(select(TransactionEvent).where(
            TransactionEvent.accession == "0000000123-26-000002", purchase))
        relation = s.scalar(select(AmendmentRelation).where(
            AmendmentRelation.amended_event_id == correction.id,
            AmendmentRelation.action == "UNCONFIRMED"))
        resolve_amendment(s, relation.id, "replace", later.id,
                          {"note": "SYNTHETIC correction of a later filing"})
        s.refresh(correction)
        kept = datetime.fromisoformat(correction.data["original_accepted_at"])
        assert kept > correction.accepted_at
        group = s.scalar(select(FeedRevision).where(FeedRevision.issuer_id == later.issuer_id)
                         .order_by(FeedRevision.seq.desc().nulls_last(),
                                   FeedRevision.created_at.desc()).limit(1))
        assert group.data["accepted_date"] == "2026-09-03"
        assert correction.id in {row["id"] for row in group.data["transactions"]}


@pytest.mark.parametrize("statement", [views._group_rows, views._group_updates])
def test_generic_plan_reads_one_range_of_the_company(statement):
    with session() as s, s.begin():
        for index in range(240):
            day = EARLY + timedelta(days=15 * index)
            seed(s, issuer=A if index % 2 else B, day=day, accepted=at(day, 12),
                 data=original(at(day, 9)) if index % 40 == 0 else None)
        s.execute(text("ANALYZE transaction_event"))
    compiled = statement(A, *bounds(DAY)).compile(
        dialect=postgresql.dialect(paramstyle="numeric_dollar"))
    expanded = compiled.construct_expanded_state()
    # The partial index matches only the literal condition, never a bound key.
    assert "data ? 'original_accepted_at'" in expanded.statement
    values = ", ".join(f"'{value}'" for value in expanded.positional_parameters)
    with session() as s, s.begin():
        s.execute(text("SET LOCAL plan_cache_mode = force_generic_plan"))
        s.execute(text("SET LOCAL enable_seqscan = off"))
        connection = s.connection()
        connection.exec_driver_sql("PREPARE group_rows AS " + expanded.statement)
        plan = "\n".join(connection.exec_driver_sql(f"EXPLAIN EXECUTE group_rows({values})")
                         .scalars())
        connection.exec_driver_sql("DEALLOCATE group_rows")
    # The rows with an original time come from the partial index, the others from a range
    # of acceptance times; never every row of the company.
    assert "ix_event_issuer_regrouped" in plan
    if statement is views._group_rows:
        assert "BitmapOr" in plan and any(
            "Index Cond" in line and "(accepted_at >= $2) AND (accepted_at < $3)" in line
            for line in plan.splitlines())
    assert "ix_event_issuer_date" not in plan and "Seq Scan" not in plan
