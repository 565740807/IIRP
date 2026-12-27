"""Pointer repair reads only revisions newer than every pointer and repairs the same groups.

Real PostgreSQL in a disposable iirp_v1_test_* database; all filings are synthetic.
"""

from datetime import date, timedelta

from iirp.db import session
from iirp.insider.feed_index import reconcile
from iirp.models import FeedGroupCurrent, FeedGroupOrder, FeedRevision
from sqlalchemy import delete, select, text, update

from tests.insider.test_feed_watermarks import publish
from tests.sec.test_sec_facts import clean, isolated_database  # noqa: F401

# The repair's former query: every revision with a sequence value, joined to its pointer.
EVERY_REVISION = text("""
    SELECT DISTINCT ON (r.group_key) r.id FROM feed_group_revision r
    LEFT JOIN feed_group_current c ON c.group_key = r.group_key
    WHERE r.seq IS NOT NULL AND (c.group_key IS NULL OR c.seq IS NULL OR r.seq > c.seq)
    ORDER BY r.group_key, r.seq DESC""")


def unpointed_copy(s, group_key):
    """A newer revision of the group written without its pointer, as by older code."""
    return s.scalar(text("""
        INSERT INTO feed_group_revision
            (id, group_key, issuer_id, accepted_at, data, match_kinds, transaction_sort_dates,
             row_count, created_at)
        SELECT gen_random_uuid()::text, group_key, issuer_id, accepted_at, data, match_kinds,
               transaction_sort_dates, row_count, now()
        FROM feed_group_revision WHERE group_key = :key ORDER BY seq DESC LIMIT 1
        RETURNING id"""), {"key": group_key})


def groups():
    first = date(2026, 6, 1)
    with session() as s, s.begin():
        for index in range(4):
            day = first + timedelta(days=index)
            publish(s, index + 1, day=day, transaction=day - timedelta(days=1))
    with session() as s:
        return list(s.scalars(select(FeedGroupCurrent.group_key).order_by(FeedGroupCurrent.seq)))


def test_repairs_missing_null_and_older_pointers_like_the_full_scan():
    missing, unsequenced, older, current = groups()
    with session() as s, s.begin():
        s.execute(delete(FeedGroupOrder).where(FeedGroupOrder.group_key == missing))
        s.execute(delete(FeedGroupCurrent).where(FeedGroupCurrent.group_key == missing))
        s.execute(update(FeedGroupCurrent).where(FeedGroupCurrent.group_key == unsequenced)
                  .values(seq=None))
        newest = {key: unpointed_copy(s, key) for key in (missing, unsequenced, older)}
        # A second unpointed revision: the newest one of the group wins.
        newest[older] = unpointed_copy(s, older)
    with session() as s, s.begin():
        expected = set(s.scalars(EVERY_REVISION))
        assert expected == set(newest.values())
        assert reconcile(s) == 3
    with session() as s:
        pointers = dict(s.execute(
            select(FeedGroupCurrent.group_key, FeedGroupCurrent.revision_id)).tuples().all())
        assert {key: pointers[key] for key in newest} == newest
        assert pointers[current] == s.scalar(
            select(FeedRevision.id).where(FeedRevision.group_key == current)
            .order_by(FeedRevision.seq.desc()).limit(1))
        assert {row.group_key: row.revision_id for row in s.execute(
            select(FeedGroupOrder.group_key, FeedGroupOrder.revision_id))}[missing] == newest[missing]
        assert s.scalars(EVERY_REVISION).all() == []
    with session() as s, s.begin():
        assert reconcile(s) == 0


def test_empty_feed_repairs_nothing():
    with session() as s, s.begin():
        assert reconcile(s) == 0
