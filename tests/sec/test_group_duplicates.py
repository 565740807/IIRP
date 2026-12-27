"""Split groups retain one amount without suppressing independent owners' trades."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from xml.etree import ElementTree as ET

import pytest
from iirp.db import session
from iirp.insider import facts
from iirp.insider.backfill_duplicates import repair_issuer
from iirp.insider.common import FILING_DATE_ONLY
from iirp.insider.duplicates import flag_duplicates
from iirp.insider.records import resolve_amendment
from iirp.insider.summary import insider_summary
from iirp.models import AmendmentRelation, FeedRevision, TransactionEvent
from sqlalchemy import func, select

from tests.sec.test_sec_facts import (  # noqa: F401
    FIXTURE,
    clean,
    isolated_database,
    save,
)


def split_xml(index, **changes):
    root = ET.fromstring(FIXTURE.read_bytes())
    root.remove(root.find('derivativeTable'))
    table = root.find('nonDerivativeTable')
    table.remove(table.find('nonDerivativeHolding'))
    for offset, owner in enumerate(root.findall('reportingOwner')):
        owner.find('reportingOwnerId/rptOwnerCik').text = str(10000 + index * 2 + offset)
    row = table.find('nonDerivativeTransaction')
    values = {'transactionCoding/transactionCode': 'S',
              'transactionAmounts/transactionAcquiredDisposedCode/value': 'D',
              'transactionAmounts/transactionShares/value': '20000000',
              'transactionAmounts/transactionPricePerShare/value': '30'}
    values.update(changes)
    for path, value in values.items():
        row.find(path).text = value
    return ET.tostring(root)


def save_split(s, index, **changes):
    save(s, split_xml(index, **changes), f'0000000123-26-{index + 1:06}')


def counted_amount(s):
    return s.scalar(select(func.sum(TransactionEvent.reported_amount))
                    .where(TransactionEvent.status == 'CURRENT'))


@pytest.mark.parametrize('holding', ['200000', '0'])
def test_seven_disjoint_filings_keep_one_sale_even_when_arriving_out_of_order(holding):
    with session() as s, s.begin():
        for index in [6, 3, 1, 5, 0, 4, 2]:
            xml = split_xml(index, **{
                'postTransactionAmounts/sharesOwnedFollowingTransaction/value': holding})
            root = ET.fromstring(xml)
            root.find('footnotes/footnote').text = (
                'These securities are held directly by the Synthetic Shared Fund, L.P.; '
                'each reporting owner shares control of the same holding.')
            xml = ET.tostring(root)
            save(s, xml, f'0000000123-26-{index + 1:06}')
        assert counted_amount(s) == Decimal('600000000')
        assert s.scalar(select(func.count()).select_from(TransactionEvent)
                        .where(TransactionEvent.status == 'NEEDS_REVIEW')) == 6
        assert s.scalar(select(TransactionEvent.accession)
                        .where(TransactionEvent.status == 'CURRENT')) == '0000000123-26-000001'
        # Read as of the filing day, inside the summary's six months on any run date.
        summary = insider_summary(s, '123', at=datetime(2026, 9, 2, tzinfo=timezone.utc))
        assert summary['sell']['amount'] == '600000000.00'
        assert summary['trades'] == 1


def test_matched_facts_are_read_a_few_rows_per_statement(monkeypatch):
    """One sale filed by seven owners loads its matches at most LOAD_ROWS ids at a time."""
    from iirp.db import engine
    from iirp.insider import duplicates
    from sqlalchemy import event

    monkeypatch.setattr(duplicates, 'LOAD_ROWS', 2)
    loads = []

    def count(conn, cursor, statement, parameters, context, executemany):
        if (statement.startswith('SELECT transaction_event.id, transaction_event.issuer_id')
                and 'WHERE transaction_event.id IN' in statement):
            loads.append(len(parameters))

    event.listen(engine(), 'before_cursor_execute', count)
    try:
        with session() as s, s.begin():
            for index in [6, 3, 1, 5, 0, 4, 2]:
                xml = split_xml(index, **{
                    'postTransactionAmounts/sharesOwnedFollowingTransaction/value': '0'})
                root = ET.fromstring(xml)
                root.find('footnotes/footnote').text = (
                    'These securities are held directly by the Synthetic Shared Fund, L.P.; '
                    'each reporting owner shares control of the same holding.')
                save(s, ET.tostring(root), f'0000000123-26-{index + 1:06}')
            assert counted_amount(s) == Decimal('600000000')
            assert s.scalar(select(TransactionEvent.accession)
                            .where(TransactionEvent.status == 'CURRENT')) == '0000000123-26-000001'
    finally:
        event.remove(engine(), 'before_cursor_execute', count)
    # The last filing matched all seven, read two ids at a time.
    assert max(loads) == 2 and sum(loads) > 7


@pytest.mark.parametrize('changes', [
    {'postTransactionAmounts/sharesOwnedFollowingTransaction/value': '200001'},
    {'ownershipNature/natureOfOwnership/value': 'Through another trust'},
    {'ownershipNature/natureOfOwnership/value': ''},
    {'transactionCoding/transactionCode': 'A'},
    {'transactionAmounts/transactionPricePerShare/value': '30.001'},
])
def test_different_holdings_or_insufficient_group_evidence_stays_independent(changes):
    with session() as s, s.begin():
        save_split(s, 0)
        save_split(s, 1, **changes)
        assert list(s.scalars(select(TransactionEvent.status))) == ['CURRENT', 'CURRENT']
        assert s.scalar(select(func.count()).select_from(AmendmentRelation)) == 0


HOLDING = 'postTransactionAmounts/sharesOwnedFollowingTransaction/value'
OWNERSHIP = 'ownershipNature/directOrIndirectOwnership/value'
NATURE = 'ownershipNature/natureOfOwnership/value'
BOUGHT = {'transactionCoding/transactionCode': 'P',
          'transactionAmounts/transactionAcquiredDisposedCode/value': 'A'}


@pytest.mark.parametrize('order', [(0, 1), (1, 0)])
@pytest.mark.parametrize('trade', [{HOLDING: '4000000'}, {**BOUGHT, HOLDING: '20000001'}],
                         ids=['sale', 'purchase'])
def test_an_entitys_own_filing_and_its_controllers_count_once(order, trade):
    filings = [{OWNERSHIP: 'D', NATURE: ''}, {NATURE: 'By Synthetic Fund, L.P.'}]
    with session() as s, s.begin():
        for index in order:
            save_split(s, index, **trade, **filings[index])
        assert counted_amount(s) == Decimal('600000000')
        # The earlier accession is the one that counts, whichever arrived first.
        assert s.scalar(select(TransactionEvent.accession)
                        .where(TransactionEvent.status == 'CURRENT')) == '0000000123-26-000001'


@pytest.mark.parametrize(('first', 'second'), [
    # Two people buying the same lot in an offering: neither held shares before.
    ({**BOUGHT, OWNERSHIP: 'D', HOLDING: '20000000'}, {**BOUGHT, HOLDING: '20000000'}),
    ({OWNERSHIP: 'D', HOLDING: '4000000'}, {HOLDING: '4000001'}),
    ({OWNERSHIP: 'D', HOLDING: '0'}, {HOLDING: '0'}),
    ({OWNERSHIP: 'D', HOLDING: '4000000'}, {HOLDING: '4000000', NATURE: ''}),
    ({OWNERSHIP: 'D', HOLDING: '4000000'}, {OWNERSHIP: 'D', HOLDING: '4000000'}),
], ids=['nothing held before', 'other holding', 'sold out', 'no nature', 'both direct'])
def test_direct_and_indirect_trades_without_that_evidence_stay_apart(first, second):
    with session() as s, s.begin():
        save_split(s, 0, **first)
        save_split(s, 1, **second)
        assert counted_amount(s) == Decimal('1200000000')


def test_repair_can_be_limited_to_recent_trades(monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(facts, 'flag_duplicates', lambda *_: set())
        with session() as s, s.begin():
            for index in range(2):
                save_split(s, index)
    with session() as s:
        day = s.scalar(select(func.max(TransactionEvent.transaction_date)))
        assert repair_issuer(s, '0000000123', since=day + timedelta(days=1)) == set()
        assert len(repair_issuer(s, '0000000123', since=day)) == 1


def test_equal_zero_holdings_do_not_identify_a_group():
    with session() as s, s.begin():
        for index in range(2):
            changes = {'postTransactionAmounts/sharesOwnedFollowingTransaction/value': '0'}
            save_split(s, index, **changes)
        assert counted_amount(s) == Decimal('1200000000')


def test_repair_is_silent_and_idempotent_with_a_read_only_preview(monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(facts, 'flag_duplicates', lambda *_: set())
        with session() as s, s.begin():
            for index in range(7):
                save_split(s, index)
    with session() as s, s.begin():
        before_activity = set(s.scalars(
            select(TransactionEvent.id).where(TransactionEvent.status == 'CURRENT')))
        revisions = s.scalar(select(func.count()).select_from(FeedRevision))
        assert len(repair_issuer(s, '0000000123')) == 6
        assert counted_amount(s) == Decimal('4200000000')
        assert s.scalar(select(func.count()).select_from(AmendmentRelation)) == 0
        assert len(repair_issuer(s, '0000000123', apply=True)) == 6
        assert counted_amount(s) == Decimal('600000000')
        assert set(s.scalars(select(TransactionEvent.id)
                             .where(TransactionEvent.status == 'CURRENT'))) <= before_activity
        assert repair_issuer(s, '0000000123', apply=True) == set()
        assert s.scalar(select(func.count()).select_from(AmendmentRelation)) == 6
        assert s.scalar(select(func.count()).select_from(FeedRevision)) == revisions


def test_disjoint_relation_can_be_resolved_and_the_decision_is_not_reopened():
    with session() as s, s.begin():
        save_split(s, 0)
        save_split(s, 1)
        relation = s.scalar(select(AmendmentRelation))
        resolve_amendment(s, relation.id, 'add', relation.original_event_id,
                          {'note': 'Synthetic independent transactions confirmed.'})
        assert counted_amount(s) == Decimal('1200000000')
        assert flag_duplicates(s, list(s.scalars(select(TransactionEvent.id)))) == set()
        assert counted_amount(s) == Decimal('1200000000')


def test_maintenance_preserves_a_current_copy_without_promoting_old_review_cases(monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(facts, 'flag_duplicates', lambda *_: set())
        with session() as s, s.begin():
            save_split(s, 0)
            save_split(s, 1)
            s.scalar(select(TransactionEvent).where(
                TransactionEvent.accession == '0000000123-26-000001')).status = 'NEEDS_REVIEW'
    with session() as s, s.begin():
        assert repair_issuer(s, '0000000123', apply=True) == set()
        assert counted_amount(s) == Decimal('600000000')
        assert s.scalar(select(TransactionEvent.accession)
                        .where(TransactionEvent.status == 'CURRENT')) == '0000000123-26-000002'


def test_identical_lines_within_one_filing_are_not_collapsed_across_filings():
    with session() as s, s.begin():
        root = ET.fromstring(split_xml(0))
        table = root.find('nonDerivativeTable')
        table.append(ET.fromstring(ET.tostring(table.find('nonDerivativeTransaction'))))
        save(s, ET.tostring(root))
        save_split(s, 1)
        assert counted_amount(s) == Decimal('1800000000')
        assert s.scalar(select(func.count()).select_from(AmendmentRelation)) == 0


def test_a_rounded_copy_does_not_bridge_different_precise_documents(monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(facts, 'flag_duplicates', lambda *_: set())
        with session() as s, s.begin():
            for index, price in enumerate(['30.001', '30.004', '30']):
                save_split(s, index, **{'transactionAmounts/transactionPricePerShare/value': price})
            copy = s.scalar(select(TransactionEvent).where(
                TransactionEvent.accession == '0000000123-26-000003'))
            copy.data = {**copy.data, 'accepted_at_basis': FILING_DATE_ONLY}
    with session() as s, s.begin():
        flag_duplicates(s, list(s.scalars(select(TransactionEvent.id))))
        statuses = dict(s.execute(select(TransactionEvent.accession, TransactionEvent.status)).all())
        assert statuses == {'0000000123-26-000001': 'CURRENT',
                            '0000000123-26-000002': 'CURRENT',
                            '0000000123-26-000003': 'NEEDS_REVIEW'}


@pytest.mark.parametrize('phrase', [
    'pro rata portion', 'pro-rata share', 'pro rata interest',
    'proportional portion', 'proportional share', 'proportional interest',
    'one-third interest', 'one half interest', 'one-quarter interest',
])
@pytest.mark.parametrize('shared', [True, False])
def test_separate_proportional_interests_require_a_common_footnote(phrase, shared):
    with session() as s, s.begin():
        for index in range(2):
            root = ET.fromstring(split_xml(index))
            root.find('footnotes/footnote').text = (
                f'The reporting person holds a {phrase} in Synthetic Shared Fund.'
                if shared or index == 0 else 'An unrelated disclosure.')
            save(s, ET.tostring(root), f'0000000123-26-{index + 1:06}')
        assert counted_amount(s) == Decimal('1200000000' if shared else '600000000')


def test_proportional_footnotes_do_not_change_overlapping_owner_matches():
    with session() as s, s.begin():
        root = ET.fromstring(split_xml(0))
        root.find('footnotes/footnote').text = 'The reporting person holds a pro rata portion.'
        for index in range(2):
            save(s, ET.tostring(root), f'0000000123-26-{index + 1:06}')
        assert counted_amount(s) == Decimal('600000000')


def test_restore_prefers_a_countable_copy_and_maintenance_remains_silent(monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(facts, 'flag_duplicates', lambda *_: set())
        with session() as s, s.begin():
            save_split(s, 0)
            save_split(s, 1)
            events = list(s.scalars(select(TransactionEvent).order_by(TransactionEvent.accession)))
            events[0].status = 'NEEDS_REVIEW'
            events[0].data = {**events[0].data, 'action_category': 'needs_review'}
    with session() as s, s.begin():
        revisions = s.scalar(select(func.count()).select_from(FeedRevision))
        assert repair_issuer(s, '0000000123', apply=True, restore=True) == set()
        assert counted_amount(s) == Decimal('600000000')
        # Now recreate the old both-reviewed state, with duplicate evidence only.
        first = s.scalar(select(TransactionEvent).order_by(TransactionEvent.accession))
        first.data = {**first.data, 'action_category': 'sale_market_or_private'}
        for event in s.scalars(select(TransactionEvent)):
            event.status = 'NEEDS_REVIEW'
        s.flush()
        assert len(repair_issuer(s, '0000000123', restore=True)) == 1
        assert counted_amount(s) is None
        assert len(repair_issuer(s, '0000000123', apply=True, restore=True)) == 1
        assert counted_amount(s) == Decimal('600000000')
        assert repair_issuer(s, '0000000123', apply=True, restore=True) == set()
        assert s.scalar(select(func.count()).select_from(FeedRevision)) == revisions


def test_overlapping_document_transactions_keep_one_split_filing():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from iirp.insider.duplicates import lock_issuers
    from iirp.models import Issuer
    from sqlalchemy import event

    attempting = Event()
    def observe(_conn, _cursor, statement, _params, _context, _many):
        if statement.startswith('INSERT INTO issuer'):
            attempting.set()

    with session() as s, s.begin():
        s.add(Issuer(id='0000000123', name='Synthetic issuer'))
    with session() as first, first.begin():
        lock_issuers(first, ['0000000123'])
        # FK checks take KEY SHARE; the writer lock must remain compatible.
        with session() as second, second.begin():
            second.execute(select(Issuer.id).with_for_update(
                read=True, key_share=True, nowait=True))
        save_split(first, 0)
        with ThreadPoolExecutor(max_workers=1) as pool:
            def write_other():
                with session() as second, second.begin():
                    event.listen(second.connection(), 'before_cursor_execute', observe)
                    save_split(second, 1)
            future = pool.submit(write_other)
            assert attempting.wait(2)
            first.commit()
            future.result(timeout=5)
    with session() as s:
        assert counted_amount(s) == Decimal('600000000')


def test_grouped_prefilter_matches_pairwise_oracle_at_both_precisions(monkeypatch):
    from iirp.insider.duplicates import _PAIRS
    from sqlalchemy import text

    with monkeypatch.context() as patch:
        patch.setattr(facts, 'flag_duplicates', lambda *_: set())
        with session() as s, s.begin():
            for index, price in enumerate(['30', '30.001', '30.004', '31', '30', '30']):
                save_split(s, index, **{'transactionAmounts/transactionPricePerShare/value': price})
            events = list(s.scalars(select(TransactionEvent).order_by(TransactionEvent.accession)))
            events[0].data = {**events[0].data, 'accepted_at_basis': FILING_DATE_ONLY}
            # NULL keys and different titles must retain SQL's original null-safe semantics.
            for event in events[4:]:
                event.data = {**event.data, 'security_title': None}
            s.flush()
            start = _PAIRS.text.index('), repeated AS MATERIALIZED')
            end = _PAIRS.text.index('\nSELECT n.id AS left_id', start)
            oracle = (_PAIRS.text[:start] + '\n)' + _PAIRS.text[end:]).replace(
                'FROM repeated g\nCROSS JOIN LATERAL unnest(g.events) n\n'
                'CROSS JOIN LATERAL unnest(g.events) o',
                'FROM facts ln CROSS JOIN facts lo\n'
                'CROSS JOIN LATERAL (SELECT (ln.event).*) n\n'
                'CROSS JOIN LATERAL (SELECT (lo.event).*) o')
            params = {'ids': [e.id for e in events]}
            expected = set(s.execute(text(oracle), params))
            assert len(expected) == 3
            assert set(s.execute(_PAIRS, params)) == expected
