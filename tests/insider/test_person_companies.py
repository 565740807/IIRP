"""A person's companies are read from the person indexes, not from every row of the person.

The companies are exactly those of the statement over the GIN index on ``owner_ids`` (kept
here as ``gin_versions``): each company's newest row of a visible filing by acceptance (rows
without one last, then by id), across joint filings that name the person first or later,
hidden filings, rows under review and rows that no longer count, before and after rows and
filings change. With thousands of the person's rows, the companies are read from
``ix_event_first_owner`` and ``ix_event_later_owners`` and transaction_event's rows by those
indexes only, never through the GIN index or a scan of transaction_event or filing.

Uses a disposable iirp_v1_test_* database.
"""

import uuid
from datetime import datetime, timedelta, timezone

from iirp.db import engine, session
from iirp.insider.common import VISIBLE
from iirp.insider.entities import _company_options, _latest_filer_versions
from iirp.models import Filing, FilingVersion, Issuer, SourceObject, TransactionEvent
from iirp.models.insider import SHOWN_ROWS
from sqlalchemy import case, event, select, text, update

from tests.sec.test_sec_facts import clean, isolated_database  # noqa: F401

AT = datetime(2026, 10, 8, 18, tzinfo=timezone.utc)
PERSON, PARTNER, OTHER = "0000000456", "0000000457", "0000000458"


def filing(s, issuer, accepted=AT, visible=True):
    """A filing of ``issuer`` whose version names it after its accession."""
    if s.get(Issuer, issuer) is None:
        s.add(Issuer(id=issuer, name=f"Issuer {issuer}"))
        s.flush()
    accession, digest = uuid.uuid4().hex[:20], uuid.uuid4().hex * 2
    s.add(SourceObject(sha256=digest, relative_path=f"synthetic/{digest}", byte_size=0,
                       media_type="application/xml"))
    s.add(Filing(accession=accession, form="4", issuer_id=issuer, accepted_at=accepted,
                 visible=visible))
    s.flush()
    version = FilingVersion(accession=accession, source_hash=digest, parser_version="synthetic",
                            data={"issuer_name": f"Name {accession}", "issuer_ticker": accession[:4]})
    s.add(version)
    s.flush()
    return version


def rows(s, version, owners=(PERSON,), count=1, status="CURRENT", accepted=AT):
    issuer = s.get(Filing, version.accession).issuer_id
    events = [TransactionEvent(issuer_id=issuer, accession=version.accession, version_id=version.id,
                               row_key=f"I:{uuid.uuid4().hex[:8]}", accepted_at=accepted,
                               owner_ids=list(owners), data={"table": "I", "code": "A"},
                               status=status)
              for _ in range(count)]
    s.add_all(events)
    s.flush()
    return events


def gin_versions(identifier):
    """Each company's newest version of a filer, as read before the person indexes: every row
    of the filer through the GIN index on owner_ids, with its filing."""
    return (
        select(TransactionEvent.issuer_id, TransactionEvent.version_id)
        .join(Filing, Filing.accession == TransactionEvent.accession)
        .where(TransactionEvent.status.in_(VISIBLE), Filing.visible.is_(True),
               TransactionEvent.owner_ids.contains([identifier]))
        .distinct(TransactionEvent.issuer_id)
        .order_by(TransactionEvent.issuer_id, TransactionEvent.accepted_at.desc().nulls_last(),
                  TransactionEvent.id.desc())
    )


def versions(s, identifier):
    latest = _latest_filer_versions(identifier)
    return sorted(s.execute(select(latest.c.issuer_id, latest.c.version_id)).all())


def same_companies(s):
    for identifier in (PERSON, PARTNER, OTHER, "0000000999"):
        assert versions(s, identifier) == sorted(s.execute(gin_versions(identifier)).all()), identifier


def test_companies_match_the_reads_through_the_gin_index():
    with session() as s, s.begin():
        # The newest filing hidden: the joint filing before it, the person named second.
        rows(s, filing(s, "0000000321", AT - timedelta(days=30)), accepted=AT - timedelta(days=30))
        rows(s, filing(s, "0000000321", AT - timedelta(days=10)), owners=(PARTNER, PERSON),
             accepted=AT - timedelta(days=10))
        rows(s, filing(s, "0000000321", AT, visible=False))
        # The newest row superseded, the one before under review; another filer's newer row.
        rows(s, filing(s, "0000000322", AT - timedelta(days=5)), status="NEEDS_REVIEW",
             accepted=AT - timedelta(days=5))
        rows(s, filing(s, "0000000322"), status="SUPERSEDED")
        rows(s, filing(s, "0000000322", AT + timedelta(days=1)), owners=(OTHER,),
             accepted=AT + timedelta(days=1))
        # Only rows without an acceptance time; one with and one without.
        for _ in range(3):
            rows(s, filing(s, "0000000323", None), accepted=None)
        rows(s, filing(s, "0000000324", None), accepted=None, count=2)
        rows(s, filing(s, "0000000324", AT - timedelta(days=400)), accepted=AT - timedelta(days=400))
        # Two filings accepted the same second: the larger id decides.
        for _ in range(4):
            rows(s, filing(s, "0000000325"), count=2)
        # Only in a hidden filing; named twice; another filer only.
        rows(s, filing(s, "0000000326", visible=False))
        rows(s, filing(s, "0000000327"), owners=(PERSON, OTHER, PERSON))
        rows(s, filing(s, "0000000328"), owners=(OTHER,))
        same_companies(s)
        assert [issuer for issuer, _ in versions(s, PERSON)] == [
            "0000000321", "0000000322", "0000000323", "0000000324", "0000000325", "0000000327"]
        # Rows change status, filers and acceptance; filings are hidden and shown.
        s.execute(update(Filing).where(Filing.issuer_id == "0000000321").values(
            visible=~Filing.visible))
        s.execute(update(TransactionEvent).where(TransactionEvent.issuer_id == "0000000322")
                  .values(status=case((TransactionEvent.status == "SUPERSEDED", "CURRENT"),
                                      else_="SUPERSEDED")))
        s.execute(update(TransactionEvent).where(TransactionEvent.issuer_id == "0000000324",
                                                 TransactionEvent.accepted_at.is_not(None))
                  .values(accepted_at=None))
        s.execute(update(TransactionEvent).where(TransactionEvent.issuer_id == "0000000328")
                  .values(owner_ids=[OTHER, PERSON]))
        same_companies(s)
        # The page's list names each company after the chosen version.
        companies = s.scalar(select(_company_options("person", PERSON, VISIBLE, None)))
        chosen = dict(versions(s, PERSON))
        assert [company["issuer_id"] for company in companies] == sorted(chosen)
        for company in companies:
            name = s.get(FilingVersion, chosen[company["issuer_id"]]).data["issuer_name"]
            assert company["name"] == name


def nodes(plan):
    yield plan
    for child in plan.get("Plans", []):
        yield from nodes(child)


def test_companies_are_read_from_the_person_indexes_not_every_row():
    """Three thousand rows naming the person first at one company and joint rows naming the
    person second at three others, among other filers' rows: the companies are read from
    ix_event_first_owner (a few entries a company) and ix_event_later_owners (the joint rows),
    never through the GIN index on owner_ids or a scan of transaction_event or filing."""
    with session() as s, s.begin():
        for number in range(3000):
            when = AT - timedelta(hours=number + 2)
            rows(s, filing(s, "0000000321", when), accepted=when)
        rows(s, filing(s, "0000000321", AT - timedelta(hours=1)), owners=(OTHER,), count=500,
             accepted=AT - timedelta(hours=1))
        for issuer in ("0000000322", "0000000323", "0000000324"):
            rows(s, filing(s, issuer), owners=(OTHER, PERSON))
    with engine().connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        for table in ("transaction_event", "filing"):
            connection.execute(text(f"VACUUM (ANALYZE) {table}"))
    statements = []

    def record(conn, cursor, statement, parameters, context, many):
        statements.append((statement, parameters))

    with session() as s:
        companies = select(_company_options("person", PERSON, VISIBLE, None))
        event.listen(engine(), "before_cursor_execute", record)
        try:
            assert len(s.scalar(companies)) == 4
        finally:
            event.remove(engine(), "before_cursor_execute", record)
        plan = s.connection().exec_driver_sql(
            "EXPLAIN (FORMAT JSON) " + statements[-1][0], statements[-1][1]).scalar()[0]
        scans = [(node["Node Type"], node.get("Relation Name"), node.get("Index Name"))
                 for node in nodes(plan["Plan"])]
        indexes = {index for _, _, index in scans if index}
        assert {"ix_event_first_owner", "ix_event_later_owners"} <= indexes, scans
        assert "ix_event_owner_ids" not in indexes, scans
        # filing_version is joined by primary key for the chosen rows, as before.
        assert not [table for kind, table, _ in scans
                    if kind == "Seq Scan" and table in ("transaction_event", "filing")], scans


def test_the_indexes_hold_the_rows_the_pages_show():
    assert SHOWN_ROWS == "status IN ({})".format(", ".join(f"'{status}'" for status in VISIBLE))
