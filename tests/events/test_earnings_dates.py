"""Offline source parsing and task integration; no network calls execute here."""
import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest
from freezegun import freeze_time
from iirp.db import session
from iirp.events import collection
from iirp.events.dates import (
    announcement_time,
    fiscal_period,
    merge_dates,
    submissions,
    yahoo_records,
)
from iirp.events.input import parse_events
from iirp.jobs import planner
from iirp.jobs.handlers import execute_business
from iirp.jobs.queue import claim
from iirp.messages import UserError
from iirp.models import EarningsSource, Issuer, Job, Security, SourceObservation
from iirp.sec.clock import ET, sec_clock
from sqlalchemy import func, select

from tests.jobs.test_lifecycle import clean_lifecycle, lifecycle_database  # noqa: F401
from tests.zh import zh


def submissions_stamp(day, clock):
    """The submissions encoding of an Eastern acceptance clock: two Eastern offsets ahead, marked Z."""
    wall = datetime.fromisoformat(f'{day}T{clock}').replace(tzinfo=ET)
    return (wall.astimezone(timezone.utc) - wall.utcoffset()).strftime('%Y-%m-%dT%H:%M:%S.000Z')


# SEC submissions array format (data.sec.gov/submissions/CIK0000320193.json).
# Synthetic clock variants exercise boundaries independently of real filing dates.
def filing(day='2024-05-02', clock='16:05:00', **change):
    return {'accessionNumber': '0000320193-24-000069', 'form': '8-K', 'items': '2.02,9.01',
            'filingDate': day, 'acceptanceDateTime': submissions_stamp(day, clock), **change}


# Pairs read from data.sec.gov submissions and the matching original filing
# headers on 2026-10-19 (JPM 0000019617-25-000040 and 0001628280-26-048078,
# AAPL 0000320193-25-000007 and 0000320193-26-000018).
@pytest.mark.parametrize('stamp,header,session', [
    ('2025-01-15T16:46:01.000Z', '2025-01-15T06:46:01-05:00', 'before_open'),
    ('2026-07-14T14:30:38.000Z', '2026-07-14T06:30:38-04:00', 'before_open'),
    ('2025-01-31T02:30:23.000Z', '2025-01-30T16:30:23-05:00', 'after_close'),
    ('2026-07-31T00:30:28.000Z', '2026-07-30T16:30:28-04:00', 'after_close'),
])
def test_submissions_stamp_matches_the_header_clock(stamp, header, session):
    assert sec_clock(stamp) == header
    assert announcement_time(sec_clock(stamp)) == (header[:10], header, session)
    assert sec_clock(header) == header
    rows = merge_dates('AAPL', [filing(acceptanceDateTime=stamp, filingDate=header[:10])], [], None, '2025-01-01', '2026-12-31')
    raw = rows[0]
    assert raw['announced_at'] is None
    collection.apply_headers((source := [filing(acceptanceDateTime=stamp)]), {source[0]['accessionNumber']: header})
    checked = merge_dates('AAPL', source, [], None, '2025-01-01', '2026-12-31')[0]
    assert (checked['date'], checked['announced_at'], checked['session']) == (header[:10], header, session)


@pytest.mark.parametrize('value,day,session,offset', [
    ('2024-05-02T11:00:00Z','2024-05-02','before_open','-04:00'),
    ('2024-01-25T12:00:00Z','2024-01-25','before_open','-05:00'),
    ('2024-05-02T13:30:00Z','2024-05-02','during','-04:00'),
    ('2024-01-25T21:05:00Z','2024-01-25','after_close','-05:00'),
    ('2024-05-02T20:00:00Z','2024-05-02','after_close','-04:00'),
    ('2024-05-03T00:05:00Z','2024-05-02','after_close','-04:00'),
])
def test_acceptance_eastern_with_dst(value, day, session, offset):
    d, stamp, part = announcement_time(value)
    assert (d, part) == (day, session)
    assert stamp.endswith(offset)


def test_items_amendments_merge_and_fiscal_period():
    original = filing()
    report = filing(form='10-Q', reportDate='2024-03-30', acceptanceDateTime='2024-05-03T10:00:00Z')
    sec = [original, filing(form='8-K/A'), filing(items='9.01'), report]
    yahoo = [{'announced_at':'2024-05-03T16:05:00-04:00','earnings':{'eps_actual':1.53,'eps_estimate':1.5},'fetched_at':'2024-05-04'}]
    result = merge_dates('AAPL',sec,yahoo,'0930','2024-01-01','2024-12-31')
    assert len(result) == 1
    assert result[0]['date'] == '2024-05-02'
    assert result[0]['date_source'] == 'sec_yahoo'
    assert result[0]['fiscal_year'] == 2024
    assert result[0]['fiscal_quarter'] == 2
    assert result[0]['earnings']['eps_actual'] == 1.53
    assert fiscal_period(original,[],None) == (None,None)
    assert len(parse_events(json.dumps({'events': [{k: v for k, v in row.items() if k not in {'timing_pending', 'date_pending', 'source_keys'}} for row in result]}),'earnings')) == 1


def test_unmatched_sources_and_holiday_distance():
    sec = [filing('2024-07-03')]
    yahoo = [{'announced_at':'2024-07-05T07:00:00-04:00'}]
    assert merge_dates('AAPL',sec,yahoo,None,'2024-01-01','2024-12-31')[0]['date_source'] == 'sec_yahoo'
    yahoo[0]['announced_at'] = '2024-07-12T07:00:00-04:00'
    rows = merge_dates('AAPL',sec,yahoo,None,'2024-01-01','2024-12-31')
    assert len(rows) == 2 and all(r['uncertain'] for r in rows)
    assert len(merge_dates('AAPL',sec,[],None,'2024-01-01','2024-12-31')) == 1
    assert merge_dates('AAPL',[],yahoo,None,'2024-01-01','2024-12-31')[0]['date_source'] == 'yahoo'


def test_yahoo_missing_values_and_old_submissions_format():
    frame=pd.DataFrame([{'EPS Estimate':1.5,'Reported EPS':float('nan'),'Surprise(%)':float('nan')}],index=pd.DatetimeIndex(['2024-05-02T16:05:00-04:00']))
    row=yahoo_records(frame,'2024-05-03')[0]
    assert row['earnings'] == {'eps_estimate':1.5,'eps_actual':None}
    assert row['eps_surprise'] is None
    columns={k:[v] for k,v in filing().items()}
    assert submissions(columns) == submissions({'filings':{'recent':columns}}) == [filing()]


def test_incremental_tasks_preserve_sources_and_do_not_refetch(monkeypatch):
    monkeypatch.setattr(collection,'configured',lambda:True)
    with session() as s,s.begin():
        s.add(Issuer(id='0000320193',name='Example'))
        s.flush()
        s.add(Security(symbol='AAPL',issuer_id='0000320193'))
    # From 2023, the older filing's year, whatever year the test runs in.
    years=collection.now().astimezone(ET).year-2023
    created=collection.request_dates('AAPL',years)
    calls=[]
    requested=[]
    def runner(kind,target):
        calls.append((kind,target))
        if kind=='sec_earnings':
            old='-submissions-' in target['url']
            rows=[filing('2023-05-04' if old else '2024-05-02', accessionNumber='0000320193-23-000069' if old else '0000320193-24-000069')]
            columns={k:[v] for k,v in rows[0].items()}
            data=columns if old else {'fiscalYearEnd':'0930','filings':{'recent':columns,'files':[{'name':'CIK0000320193-submissions-001.json','filingFrom':'2023-01-01','filingTo':'2023-12-31'}]}}
            return collection.operation(kind,target,lambda url:json.dumps(data).encode())
        if kind=='sec_earnings_document':
            def fetch(url):
                requested.append(url)
                return b'<SEC-HEADER>'+target['accession'].encode()+b'.hdr.sgml : 20240502\n<ACCEPTANCE-DATETIME>20240502160500\n'
            return collection.operation(kind,target,fetch)
        if kind=='market_earnings':
            return {'records':[],'start':target.get('coverage_start',target['start'])}
        raise AssertionError(kind)
    class Runner:
        def run(self, kind, target, checkpoint):
            return {"ok": True, "data": runner(kind, target)}
    for _ in range(8):
        planner.plan_tick()
        while job:=claim(allowed_kinds={'sec_earnings','sec_earnings_document','market_earnings'}):
            execute_business(job,runner=Runner())
    assert collection.get_dates(created['batch_id'])['status']=='SUCCEEDED'
    count=len(calls)
    assert count == 5  # current page, old page, two filing headers, one Yahoo request
    # Each filing costs one request, for the header-only file; the full submission text is never requested.
    assert sorted(requested)==['https://www.sec.gov/Archives/edgar/data/320193/000032019323000069/0000320193-23-000069.hdr.sgml',
                               'https://www.sec.gov/Archives/edgar/data/320193/000032019324000069/0000320193-24-000069.hdr.sgml']
    assert all(target['url'].endswith('.hdr.sgml') for kind,target in calls if kind=='sec_earnings_document')
    collection.request_dates('AAPL',years)
    for _ in range(3):
        planner.plan_tick()
    with session() as s:
        assert s.scalar(select(func.count()).select_from(Job)) == count - 1
        assert s.scalar(select(func.count()).select_from(EarningsSource)) == 5
        assert all(p.source_hash for p in s.scalars(select(EarningsSource)))
    # A new release later the same day must be discoverable. Only the current
    # submissions page and recent Yahoo observations are refreshed, no originals.
    stamp=collection.now()+timedelta(minutes=3)
    monkeypatch.setattr(collection,'now',lambda:stamp)
    collection.request_dates('AAPL',years)
    for _ in range(5):
        planner.plan_tick()
        while job:=claim(allowed_kinds={'sec_earnings','sec_earnings_document','market_earnings'}):
            execute_business(job,runner=Runner())
    assert len(calls)==count+2
    assert {kind for kind,_ in calls[-2:]}=={'sec_earnings','market_earnings'}



def test_yahoo_pagination_uses_same_channel_without_repeating_pages(monkeypatch):
    from types import SimpleNamespace

    import yfinance
    from iirp.market import http, yahoo

    calls=[]
    records=pd.DataFrame({'EPS Estimate':[1.0]*130,'Reported EPS':[1.1]*130,'Surprise(%)':[10.0]*130},
                         index=pd.date_range(end='2026-09-30',periods=130,freq='90D',tz='America/New_York')[::-1])
    class Ticker:
        def __init__(self,symbol,session):
            assert symbol=='TEST' and session=='same-channel'
        def get_earnings_dates(self,limit,offset=0):
            calls.append((limit,offset))
            return records.iloc[offset:offset+100]
    monkeypatch.setattr(yfinance,'Ticker',Ticker)
    monkeypatch.setattr(http,'timed_session',lambda:SimpleNamespace(session='same-channel',reset=lambda:None,snapshot=lambda:{}))
    output=yahoo.fetch_market('market_earnings',{'symbol':'TEST','start':'1996-01-01'})
    assert calls==[(100,0),(100,100)]
    assert len(output['records'])==130


def test_original_clock_conflict_is_visible_in_the_merged_row():
    original=filing(source_warning='source clock conflict')
    rows=merge_dates('AAPL',[original],[],'0930','2024-01-01','2024-12-31')
    assert rows[0]['uncertain'] and rows[0]['source_warning']=='source clock conflict'
    assert rows[0]['announced_at'] is None
    assert rows[0]['session'] == 'after_close'
    response=collection.operation('sec_earnings_document',{'url':'https://www.sec.gov/Archives/edgar/data/320193/000032019324000069/0000320193-24-000069.txt'},lambda url:b'<SEC-HEADER>0000320193-24-000069.hdr.sgml : 20240502\n<ACCEPTANCE-DATETIME>20240502160500\n')
    assert response['accepted_at_header']=='2024-05-02T16:05:00-04:00'


def test_captured_submissions_yahoo_dates_and_fiscal_periods():
    from pathlib import Path

    samples=json.loads((Path(__file__).parent/'data/earnings/captured.json').read_text())
    for sample in samples:
        rows=merge_dates(sample['symbol'],sample['sec_rows'],sample['yahoo_rows'],sample['fiscalYearEnd'],
                         '2025-01-01','2026-10-19')
        # Stored headers, rather than a guessed submissions encoding, supply
        # exact dates/sessions. The captured sample predates header storage.
        expected = sample['expected']
        for row, want in zip(rows, expected, strict=True):
            assert row['date'] == want['date'] or row['date_pending']
            assert row['session'] == want['session'] or row['timing_pending']
            assert (row['fiscal_year'], row['fiscal_quarter']) == (want['fiscal_year'], want['fiscal_quarter'])
        # Lock the old captured expectation to its explicitly chosen encoding.
        known = [{**r, 'acceptanceDateTime': sec_clock(r.get('acceptanceDateTime'))} for r in sample['sec_rows']]
        verified = merge_dates(sample['symbol'], known, sample['yahoo_rows'], sample['fiscalYearEnd'],
                               '2025-01-01', '2026-10-19')
        assert [{k:r.get(k) for k in ('date','session','fiscal_year','fiscal_quarter')} for r in verified] == expected
        assert all(r['date_source']=='sec_yahoo' for r in rows)


def test_yahoo_records_survive_an_unavailable_sec_identity(monkeypatch):
    from types import SimpleNamespace

    from iirp.jobs.queue import fenced
    from iirp.messages import msg

    monkeypatch.setattr(collection,'configured',lambda:True)
    created=collection.request_dates('NOSEC',3)
    planner.plan_tick()
    market=claim(allowed_kinds={'market_earnings'})
    assert market is not None
    runner=SimpleNamespace(run=lambda kind,target,checkpoint:{'ok':True,'data':{
        'records':[{'announced_at':'2024-05-02T16:05:00-04:00','earnings':{'eps_actual':1.53}}],
        'start':target['start']}})
    execute_business(market,runner=runner)
    identity=claim(allowed_kinds={'sec_identity'})
    assert identity is not None
    fenced(identity,status='FAILED',error=msg('sec.document_missing'))
    planner.plan_tick()
    data=collection.get_dates(created['batch_id'])
    assert data['events'][0]['date_source']=='yahoo'
    assert data['events'][0]['date']=='2024-05-02'
    assert data['errors']


def test_header_clock_replaces_shifted_submissions_stamp():
    # A shifted 07:00 stamp also permits 11:00 ET until its header is read.
    shifted=filing(clock='07:00:00')
    rows=[dict(shifted)]
    collection.apply_headers(rows,{shifted['accessionNumber']:'2024-05-02T07:00:00-04:00'})
    assert 'source_warning' not in rows[0]
    merged=merge_dates('AAPL',rows,[],'0930','2024-01-01','2024-12-31')
    assert (merged[0]['date'],merged[0]['session'],merged[0]['announced_at'])==('2024-05-02','before_open','2024-05-02T07:00:00-04:00')
    # Without its own header, do not infer the encoding from another filing.
    untouched=[dict(shifted)]
    collection.apply_headers(untouched,{})
    assert untouched[0]['acceptanceDateTime']==shifted['acceptanceDateTime']
    merged=merge_dates('AAPL',untouched,[],'0930','2024-01-01','2024-12-31')
    assert (merged[0]['date'],merged[0]['session'],merged[0]['announced_at'])==('2024-05-02','unknown',None)
    assert merged[0]['timing_pending']
    # A filer whose stamps are exact UTC (not ahead) is not flagged either: the header agrees with that reading.
    exact=dict(shifted,acceptanceDateTime='2024-05-02T11:00:00.000Z')
    rows=[exact]
    collection.apply_headers(rows,{exact['accessionNumber']:'2024-05-02T07:00:00-04:00'})
    assert 'source_warning' not in rows[0] and rows[0]['acceptanceDateTime']=='2024-05-02T07:00:00-04:00'
    # A header that neither reading of the stamp gives is flagged.
    session=[filing(clock='09:00:00')]
    collection.apply_headers(session,{session[0]['accessionNumber']:'2024-05-02T09:45:00-04:00'})
    assert session[0]['source_warning']
    late=[filing(clock='01:00:00')]
    collection.apply_headers(late,{late[0]['accessionNumber']:'2024-05-01T22:30:00-04:00'})
    assert late[0]['source_warning']


HEADERS=Path(__file__).parent/'data/earnings'


# Header-only files read on 2026-10-19 from
# https://www.sec.gov/Archives/edgar/data/<cik>/<accession without dashes>/<accession>.hdr.sgml
# (AAPL 0000320193-26-000018 in daylight time, JPM 0000019617-25-000040 in standard time).
@pytest.mark.parametrize('accession,cik,header,session',[
    ('0000320193-26-000018','320193','2026-07-30T16:30:28-04:00','after_close'),
    ('0000019617-25-000040','19617','2025-01-15T06:46:01-05:00','before_open'),
])
def test_header_file_gives_the_acceptance_clock_and_is_the_only_request(accession,cik,header,session):
    base=f'https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace("-","")}/{accession}'
    body=(HEADERS/f'{accession}.hdr.sgml').read_bytes()
    assert len(body)<5000 and body.startswith(b'<SEC-HEADER>')
    requested=[]
    def fetch(url):
        requested.append(url)
        return body
    # A task queued with the full-text address still reads only the header.
    for url in (base+'.txt',base+'.hdr.sgml'):
        requested.clear()
        result=collection.operation('sec_earnings_document',{'url':url,'accession':accession},fetch)
        assert requested==[base+'.hdr.sgml']
        assert result['accepted_at_header']==header
        assert [d['url'] for d in result['source_documents']]==[base+'.hdr.sgml']
        assert result['source_documents'][0]['payload'].encode()==body
    assert announcement_time(header)[2]==session
    row=filing(accessionNumber=accession,acceptanceDateTime=submissions_stamp(header[:10],header[11:19]))
    collection.apply_headers([row],{accession:header})
    assert row['acceptanceDateTime']==header and 'source_warning' not in row


def test_a_task_queued_with_the_full_text_address_keeps_the_header_hash():
    base='https://www.sec.gov/Archives/edgar/data/320193/000032019324000069/0000320193-24-000069'
    body=b'<SEC-HEADER>0000320193-24-000069.hdr.sgml : 20240502\n<ACCEPTANCE-DATETIME>20240502160500\n'
    with session() as s,s.begin():
        s.add(Job(kind='sec_earnings_document',title='x',idempotency_key='k',
                  target={'symbol':'AAPL','url':base+'.txt','accession':'0000320193-24-000069'}))
    class Runner:
        def run(self, kind, target, checkpoint):
            return {'ok':True,'data':collection.operation(kind,target,lambda url:body)}
    execute_business(claim(allowed_kinds={'sec_earnings_document'}),runner=Runner())
    with session() as s:
        row=s.get(EarningsSource,('AAPL','sec_document','0000320193-24-000069'))
        assert row.source_hash==hashlib.sha256(body).hexdigest()
        assert row.data['accepted_at_header']=='2024-05-02T16:05:00-04:00'


def test_header_request_rejects_other_addresses_and_non_header_bodies():
    good='https://www.sec.gov/Archives/edgar/data/320193/000032019324000069/0000320193-24-000069.hdr.sgml'
    for url in ('https://www.sec.gov/Archives/edgar/data/320193/000032019324000069/0000320193-24-000069-index.htm',
                'https://www.sec.gov/Archives/edgar/data/320193/000032019324000069/ex99.htm',
                'https://www.sec.gov/Archives/edgar/data/320193/0000320193-24-000069.hdr.sgml',
                'https://example.com/Archives/edgar/data/320193/000032019324000069/0000320193-24-000069.hdr.sgml'):
        with pytest.raises(UserError):
            collection.operation('sec_earnings_document',{'url':url},lambda url:b'<SEC-HEADER>')
    with pytest.raises(UserError):
        collection.operation('sec_earnings_document',{'url':good},lambda url:b'<html>not found</html>')
    assert collection.operation('sec_earnings_document',{'url':good},lambda url:b'<SEC-HEADER>x\n')['accepted_at_header'] is None


# Early-close sessions end at 13:00 Eastern: 2024-07-03, 2024-11-29 (day after Thanksgiving), 2024-12-24.
@pytest.mark.parametrize('stamp,session',[
    ('2024-11-29T12:59:59-05:00','during'),
    ('2024-11-29T13:00:00-05:00','after_close'),
    ('2024-11-29T15:30:00-05:00','after_close'),
    ('2024-07-03T12:30:00-04:00','during'),
    ('2024-07-03T14:00:00-04:00','after_close'),
    ('2024-12-24T13:00:00-05:00','after_close'),
    ('2024-11-29T09:29:00-05:00','before_open'),
    # A regular day keeps the 16:00 close, and weekends and holidays have no early close.
    ('2024-11-27T14:00:00-05:00','during'),
    ('2024-11-27T16:00:00-05:00','after_close'),
    ('2024-11-28T14:00:00-05:00','during'),
    ('2024-11-30T14:00:00-05:00','during'),
])
def test_early_close_days_end_the_session_at_one_oclock(stamp,session):
    assert announcement_time(stamp)[2]==session


def seed_collection(monkeypatch, count=3, pending=()):
    monkeypatch.setattr(collection, 'configured', lambda: True)
    with session() as s, s.begin():
        s.add(Issuer(id='0000320193', name='Synthetic issuer'))
        s.add(Security(symbol='AAPL', issuer_id='0000320193'))
    created = collection.request_dates('AAPL', 3)
    rows = []
    for i in range(count):
        accession = f'0000320193-24-{i:06}'
        day = str((datetime(2024, 5, 2) + timedelta(days=i * 10)).date())
        # 14:30Z is mid-session as true UTC but before the open one offset ahead, all year.
        stamp = {'acceptanceDateTime': f'{day}T14:30:00.000Z'} if i in pending else {}
        rows.append(filing(day=day, accessionNumber=accession, **stamp,
                          url=f'https://www.sec.gov/Archives/edgar/data/320193/{accession.replace("-", "")}/{accession}.txt'))
    with session() as s, s.begin():
        s.add(EarningsSource(symbol='AAPL', provider='sec_page',
                            key='https://data.sec.gov/submissions/CIK0000320193.json',
                            data={'rows': rows, 'files': [], 'fiscalYearEnd': '1231'}))
        s.add(EarningsSource(symbol='AAPL', provider='yahoo', key='snapshot',
                            data={'start': '2023-01-01', 'records': [
                                {'announced_at': '2024-05-02T16:05:00-04:00', 'earnings': {'eps_actual': 1.53}}]}))
    planner.plan_tick()
    return created['batch_id']


class HeaderRunner:
    def __init__(self, fail=None):
        self.calls = []
        self.fail = fail

    def run(self, kind, target, checkpoint):
        assert checkpoint()
        self.calls.append(target['accession'])
        if target['accession'] == self.fail:
            return {'ok': False, 'error': 'synthetic source failure'}
        return {'ok': True, 'data': collection.operation(kind, target, lambda url:
            b'<SEC-HEADER>\n<ACCEPTANCE-DATETIME>20240502160500\n')}


# Keep the cooldown increment on the same Eastern day.
@freeze_time("2026-10-20 12:00:00-04:00", tick=True)
def test_consensus_dates_and_eps_are_visible_before_originals_are_checked(monkeypatch):
    batch_id = seed_collection(monkeypatch)
    result = collection.get_dates(batch_id)
    assert result['status'] == 'RUNNING'
    assert len(result['events']) == 3
    assert result['events'][-1]['earnings']['eps_actual'] == 1.53
    assert all(e['header_status'] == 'pending' for e in result['events'])
    assert result['progress'] == {'checked': 0, 'total': 3, 'failed': 0,
                                  'discovering': False, 'discovery_incomplete': False, 'waiting_retry': False, 'remaining_seconds': 3, 'pending_remaining_seconds': 0}
    # Reopening, another tab and a cooldown boundary join the durable demand.
    assert collection.request_dates('AAPL', 3)['batch_id'] == batch_id
    stamp = collection.now() + timedelta(minutes=3)
    monkeypatch.setattr(collection, 'now', lambda: stamp)
    assert collection.request_dates('AAPL', 1)['batch_id'] == batch_id
    with session() as s:
        jobs = s.scalars(select(Job).where(Job.kind == 'sec_earnings_document')).all()
        assert len(jobs) == 1 and len(jobs[0].target['documents']) == 3


def test_group_commits_each_original_and_resumes_without_downloads(monkeypatch):
    from iirp.jobs.queue import fenced
    from iirp.models import Batch, RequestScope, SourceObject

    batch_id = seed_collection(monkeypatch)
    runner = HeaderRunner()
    original = collection.persist
    stop = False

    def persist_and_stop(*args):
        nonlocal stop
        original(*args)
        stop = True
    import iirp.events.collection_worker as worker
    monkeypatch.setattr(worker, 'persist', persist_and_stop)
    # Stop after an individual fenced publication, before the next request.
    job = claim(allowed_kinds={'sec_earnings_document'})
    execute_business(job, stopping=lambda: stop, runner=runner)
    midway = collection.get_dates(batch_id)
    assert midway['progress']['checked'] == 1
    assert sum(e.get('header_status') == 'verified' for e in midway['events']) == 1
    with session() as s:
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == batch_id))
        assert scope.checkpoint['parsed_count'] == 1
        assert 'events.dates.checking_progress' in scope.checkpoint['progress_message']
        from iirp.jobs.batch_views import batch_view
        from iirp.messages import decode
        stage = decode(batch_view(s, s.get(Batch, batch_id))['items'][0]['progress']['stage'])
        assert stage['params']['checked'] == 1 and stage['params']['total'] == 3
        assert s.get(Job, job.id).lease_until > job.lease_until
        assert s.scalar(select(SourceObject)).expires_at is None
    # A stopped coordinator leaves its durable unit recoverable. Reclaiming it
    # must skip the already saved original and retain its observation.
    assert fenced(job, status='QUEUED')
    stop = False
    monkeypatch.setattr(worker, 'persist', original)
    resumed = claim(allowed_kinds={'sec_earnings_document'})
    execute_business(resumed, runner=runner)
    planner.plan_tick()
    result = collection.get_dates(batch_id)
    assert result['status'] == 'SUCCEEDED'
    assert result['progress']['checked'] == 3
    assert len(runner.calls) == len(set(runner.calls)) == 3
    with session() as s:
        assert s.get(Batch, batch_id).status == 'SUCCEEDED'
        assert s.get(Job, job.id).progress_done == 3
        # A finished scope reports completion, not the last remaining-time estimate.
        from iirp.jobs.batch_views import linked_jobs, scope_progress
        from iirp.messages import msg
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == batch_id))
        assert scope_progress(scope, linked_jobs(s, scope.id))['stage'] == msg('batch.scope_done')


def test_partial_group_retry_fetches_only_failed_originals(monkeypatch):
    from iirp.jobs.batches import control_batch

    batch_id = seed_collection(monkeypatch)
    failed = '0000320193-24-000001'
    runner = HeaderRunner(fail=failed)
    for attempt in range(3):
        job = claim(allowed_kinds={'sec_earnings_document'})
        execute_business(job, runner=runner)
        planner.plan_tick()
        result = collection.get_dates(batch_id)
        if attempt < 2:
            assert result['status'] == 'RUNNING'
            assert not result['errors'] and result['progress']['failed'] == 0
            assert next(e for e in result['events'] if e['accession'] == failed)['header_status'] == 'waiting'
            with session() as s, s.begin():
                current = s.get(Job, job.id)
                assert current.status == 'RETRY_WAIT' and current.attempts == attempt + 1
                assert current.available_at > collection.now() + timedelta(seconds=59)
                current.available_at = collection.now() - timedelta(seconds=1)
    assert result['status'] == 'PARTIAL'
    assert result['errors'] and result['progress']['checked'] == 2
    assert result['progress']['failed'] == 1
    assert result['progress']['remaining_seconds'] is None
    control_batch(batch_id, 'retry_failed')
    runner.fail = None
    execute_business(claim(allowed_kinds={'sec_earnings_document'}), runner=runner)
    planner.plan_tick()
    assert collection.get_dates(batch_id)['status'] == 'SUCCEEDED'
    assert len(runner.calls) == 6 and runner.calls.count(failed) == 4


def test_explicit_stop_preserves_results_and_continuation_skips_saved(monkeypatch):
    from iirp.jobs.batches import control_batch

    batch_id = seed_collection(monkeypatch)
    control_batch(batch_id, 'cancel')
    assert claim(allowed_kinds={'sec_earnings_document'}) is None
    stopped = collection.get_dates(batch_id)
    assert stopped['status'] == 'CANCELLED' and len(stopped['events']) == 3
    continued = control_batch(batch_id, 'continue_remaining')['batch_id']
    planner.plan_tick()
    runner = HeaderRunner()
    execute_business(claim(allowed_kinds={'sec_earnings_document'}), runner=runner)
    planner.plan_tick()
    assert collection.get_dates(continued)['status'] == 'SUCCEEDED'
    assert len(runner.calls) == 3


def test_lost_lease_discards_in_flight_header_and_stops_the_group(monkeypatch):
    from iirp.models import now

    batch_id = seed_collection(monkeypatch)
    job = claim(allowed_kinds={'sec_earnings_document'})
    runner = HeaderRunner()
    original = runner.run
    def lose_lease(kind, target, checkpoint):
        response = original(kind, target, checkpoint)
        with session() as s, s.begin():
            current = s.get(Job, job.id)
            current.lease_until = now() - timedelta(seconds=1)
        return response
    runner.run = lose_lease
    execute_business(job, runner=runner)
    assert collection.get_dates(batch_id)['progress']['checked'] == 0
    assert len(runner.calls) == 1


def test_shared_cooldown_stops_remaining_headers_without_extra_requests(monkeypatch):
    batch_id = seed_collection(monkeypatch)
    runner = HeaderRunner()
    def cooldown(kind, target, checkpoint):
        assert checkpoint()
        runner.calls.append(target['accession'])
        return {'ok': False, 'error': 'synthetic cooldown', 'source_wait': True, 'retry_seconds': 60}
    runner.run = cooldown
    job = claim(allowed_kinds={'sec_earnings_document'})
    execute_business(job, runner=runner)
    assert len(runner.calls) == 1
    with session() as s:
        assert s.get(Job, job.id).status == 'RETRY_WAIT'
    result = collection.get_dates(batch_id)
    assert result['progress']['checked'] == result['progress']['failed'] == 0
    assert sum(e['header_status'] == 'waiting' for e in result['events']) == 1
    assert all(e['header_status'] != 'failed' for e in result['events'])
    with session() as s:
        assert not s.get(Job, job.id).checkpoint.get('header_errors')


def test_group_uses_shared_two_per_second_transport_and_contact(monkeypatch):
    import time

    import httpx
    from iirp.jobs import operations
    from iirp.sec import contact

    seed_collection(monkeypatch, count=4)
    requests = []
    real_client = httpx.Client
    contact_value = 'Synthetic research ops@iirp-research.dev'
    monkeypatch.setattr(contact, 'configured', lambda: True)
    monkeypatch.setattr(contact, 'user_agent', lambda: contact_value)
    def transport(request):
        requests.append((time.monotonic(), request))
        return httpx.Response(200, content=b'<SEC-HEADER>\n<ACCEPTANCE-DATETIME>20240502160500\n')
    clients = []
    def client():
        value = real_client(transport=httpx.MockTransport(transport))
        clients.append(value)
        return value
    monkeypatch.setattr(operations, 'sec_client', client)
    monkeypatch.setattr(operations, '_SERVING', True)
    monkeypatch.setattr(operations, '_SEC_CLIENT', None)
    class Runner:
        def run(self, kind, target, checkpoint):
            assert checkpoint()
            return operations.run_request({'kind': kind, 'target': target})
    try:
        execute_business(claim(allowed_kinds={'sec_earnings_document'}), runner=Runner())
    finally:
        for value in clients:
            value.close()
    assert len(clients) == 1
    starts = [stamp for stamp, _ in requests]
    assert len(starts) == 4
    assert max(sum(start <= stamp < start + 1 for stamp in starts) for start in starts) <= 2
    assert all(request.headers['User-Agent'] == contact_value and request.url.path.endswith('.hdr.sgml')
               for _, request in requests)


def test_cancel_during_group_discards_in_flight_result(monkeypatch):
    from iirp.jobs.batches import control_batch

    batch_id = seed_collection(monkeypatch)
    runner = HeaderRunner()
    original = runner.run
    def cancel(kind, target, checkpoint):
        result = original(kind, target, checkpoint)
        control_batch(batch_id, 'cancel')
        assert not checkpoint()
        return result
    runner.run = cancel
    job = claim(allowed_kinds={'sec_earnings_document'})
    execute_business(job, runner=runner)
    with session() as s:
        assert s.get(Job, job.id).status == 'CANCELLED'
    assert collection.get_dates(batch_id)['progress']['checked'] == 0
    assert len(runner.calls) == 1


def test_overlapping_ranges_share_headers_and_keep_independent_stop(monkeypatch):
    from iirp.jobs.batches import control_batch

    first = seed_collection(monkeypatch)
    second = collection.request_dates('AAPL', 4)['batch_id']
    assert second != first
    planner.plan_tick()
    with session() as s:
        assert s.scalar(select(func.count()).select_from(Job).where(Job.kind == 'sec_earnings_document')) == 1
    control_batch(first, 'cancel')
    runner = HeaderRunner()
    execute_business(claim(allowed_kinds={'sec_earnings_document'}), runner=runner)
    assert collection.get_dates(first)['status'] == 'CANCELLED'
    assert collection.get_dates(second)['progress']['checked'] == 3
    assert len(runner.calls) == len(set(runner.calls)) == 3


def test_overlapping_retry_groups_wait_and_skip_the_saved_original(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from iirp.jobs.batches import add_job
    from iirp.models import RequestScope

    seed_collection(monkeypatch)
    second = collection.request_dates('AAPL', 4)['batch_id']
    with session() as s, s.begin():
        first = s.scalar(select(Job).where(Job.kind == 'sec_earnings_document'))
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == second))
        # A retry can overlap a newer request containing only the missing file.
        add_job(s, scope, 'sec_earnings_document', {'symbol': 'AAPL', 'documents': first.target['documents'][:1]})
    first, second_job = sorted([claim(allowed_kinds={'sec_earnings_document'}),
                                claim(allowed_kinds={'sec_earnings_document'})],
                               key=lambda job: len(job.target['documents']), reverse=True)
    entered, release = Event(), Event()
    runner = HeaderRunner()
    original = runner.run
    def block(kind, target, checkpoint):
        entered.set()
        assert release.wait(5)
        return original(kind, target, checkpoint)
    runner.run = block
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(execute_business, first, runner=runner)
        assert entered.wait(5)
        other = HeaderRunner()
        try:
            execute_business(second_job, runner=other)
            assert not other.calls
            with session() as s:
                waiting = s.get(Job, second_job.id)
                assert waiting.status == 'QUEUED' and waiting.available_at > collection.now()
                assert not s.scalars(select(SourceObservation).where(
                    SourceObservation.job_id == second_job.id)).all()
        finally:
            release.set()
        future.result(timeout=5)
    with session() as s, s.begin():
        s.get(Job, second_job.id).available_at = collection.now()
    execute_business(claim(allowed_kinds={'sec_earnings_document'}), runner=other)
    assert not other.calls
    with session() as s:
        saved = s.get(Job, second_job.id)
        assert saved.status == 'SUCCEEDED' and saved.progress_done == saved.progress_total == 1
    assert len(runner.calls) == len(set(runner.calls)) == 3


def test_long_group_renews_the_same_lease_and_read_checks_do_not_extend_it(monkeypatch):
    from types import SimpleNamespace

    import iirp.events.collection_worker as worker
    from iirp.jobs import queue

    seed_collection(monkeypatch, count=1)
    job = claim(allowed_kinds={'sec_earnings_document'})
    assert queue.lease_valid(job)
    with session() as s:
        assert s.get(Job, job.id).lease_until == job.lease_until
    clock = [queue.now()]
    elapsed = [0.0]
    monkeypatch.setattr(queue, 'now', lambda: clock[0])
    monkeypatch.setattr(worker, 'time', SimpleNamespace(monotonic=lambda: elapsed[0]))
    runner = HeaderRunner()
    original = runner.run
    def slow(kind, target, checkpoint):
        for _ in range(8):
            clock[0] += timedelta(seconds=5)
            elapsed[0] += 5
            assert checkpoint()
            with session() as s:
                current = s.get(Job, job.id)
                assert current.lease_token == job.lease_token
                assert current.lease_until == clock[0] + timedelta(seconds=30)
        return original(kind, target, checkpoint)
    runner.run = slow
    execute_business(job, runner=runner)
    with session() as s:
        assert s.get(Job, job.id).status == 'SUCCEEDED'


def test_parallel_groups_each_start_with_unresolved_rows(monkeypatch):
    # The oldest 30 filings await headers; one group holding all of them would
    # check them at half the shared budget while the other group checks settled rows.
    seed_collection(monkeypatch, count=73, pending=range(30))
    unresolved = {f'0000320193-24-{i:06}' for i in range(30)}
    with session() as s:
        groups = s.scalars(select(Job).where(Job.kind == 'sec_earnings_document')).all()
        assert all(len(job.target['documents']) <= collection.HEADER_GROUP_SIZE for job in groups)
        for job in groups:
            accessions = [target['accession'] for target in job.target['documents']]
            assert set(accessions[:15]) <= unresolved and not unresolved & set(accessions[15:])


def test_large_lookback_uses_disjoint_groups_in_the_existing_sec_lanes(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    batch_id = seed_collection(monkeypatch, count=73)
    with session() as s:
        groups = s.scalars(select(Job).where(Job.kind == 'sec_earnings_document')).all()
        assert sorted(len(job.target['documents']) for job in groups) == [36, 37]
        assert len({target['accession'] for job in groups for target in job.target['documents']}) == 73
    first = claim(allowed_kinds={'sec_earnings_document'})
    second = claim(allowed_kinds={'sec_earnings_document'})
    entered, release = Event(), Event()
    first_runner, second_runner = HeaderRunner(), HeaderRunner()
    original = first_runner.run
    def block(kind, target, checkpoint):
        entered.set()
        assert release.wait(10)
        return original(kind, target, checkpoint)
    first_runner.run = block
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(execute_business, first, runner=first_runner)
        assert entered.wait(5)
        try:
            execute_business(second, runner=second_runner)
            assert len(second_runner.calls) == len(second.target['documents'])
            assert collection.get_dates(batch_id)['progress']['checked'] == len(second_runner.calls)
        finally:
            release.set()
        future.result(timeout=10)
    planner.plan_tick()
    assert collection.get_dates(batch_id)['status'] == 'SUCCEEDED'
    calls = first_runner.calls + second_runner.calls
    assert len(calls) == len(set(calls)) == 73


@pytest.mark.parametrize('stamp,day,part,pending,date_pending', [
    ('2026-07-16T20:01:00.000Z', '2026-07-16', 'unknown', True, False),
    ('2026-01-20T21:01:00.000Z', '2026-01-20', 'unknown', True, False),
    ('2026-07-31T00:30:00.000Z', '2026-07-30', 'after_close', False, False),
    ('2026-07-16T07:00:00.000Z', '2026-07-16', 'unknown', True, True),
    ('2026-11-27T18:05:00.000Z', '2026-11-27', 'unknown', True, False),
    (None, '2026-07-16', 'unknown', True, True),
])
def test_dual_clock_consensus_never_guesses_a_time(stamp, day, part, pending, date_pending):
    row = filing(day, acceptanceDateTime=stamp)
    result = merge_dates('TEST', [row], [], None, '2026-01-01', '2026-12-31')[0]
    assert (result['date'], result['session'], result['timing_pending'], result['date_pending']) == (
        day, part, pending, date_pending)
    assert result['announced_at'] is None
    if stamp:
        from iirp.sec.clock import acceptance_candidates
        for reading in acceptance_candidates(stamp):
            checked = merge_dates('TEST', [dict(row, acceptanceDateTime=announcement_time(reading)[1])],
                                  [], None, '2026-01-01', '2026-12-31')[0]
            if not pending:
                assert (checked['date'], checked['session']) == (result['date'], result['session'])
            assert not checked['timing_pending']


def test_headers_do_not_extrapolate_across_issuer_years_or_mixed_stamps():
    rows = [filing('2026-07-16', acceptanceDateTime='2026-07-16T20:01:00Z'),
            filing('2026-07-17', accessionNumber='0000320193-26-000002',
                   acceptanceDateTime='2026-07-17T20:01:00Z')]
    collection.apply_headers(rows, {rows[0]['accessionNumber']: '2026-07-16T16:01:00-04:00'})
    result = merge_dates('TEST', rows, [], None, '2026-01-01', '2026-12-31')
    assert result[0]['timing_pending'] and result[0]['session'] == 'unknown'
    assert not result[1]['timing_pending'] and result[1]['session'] == 'after_close'


def test_unresolved_headers_precede_consensus_headers_newest_first():
    from types import SimpleNamespace
    rows = [filing('2024-05-02', accessionNumber='a', url='a.txt'),
            filing('2024-05-01', accessionNumber='b', url='b.txt', acceptanceDateTime='2024-05-01T20:01:00Z'),
            filing('2024-04-30', accessionNumber='c', url='c.txt', acceptanceDateTime='2024-04-30T20:01:00Z')]
    targets = collection.document_targets([SimpleNamespace(data={'rows': rows})], '2024-01-01', '2024-12-31')
    assert [target['accession'] for target in targets] == ['b', 'c', 'a']


def test_unscheduled_in_range_archive_keeps_discovering_true(monkeypatch):
    batch = seed_collection(monkeypatch)
    with session() as s, s.begin():
        page = s.get(EarningsSource, ('AAPL', 'sec_page', 'https://data.sec.gov/submissions/CIK0000320193.json'))
        page.data = {**page.data, 'files': [{'name': 'CIK0000320193-submissions-001.json',
                                         'filingFrom': '2024-01-01', 'filingTo': '2024-12-31'}]}
    assert collection.get_dates(batch)['progress']['discovering']
    with session() as s, s.begin():
        s.add(EarningsSource(symbol='AAPL', provider='sec_page',
                            key='https://data.sec.gov/submissions/CIK0000320193-submissions-001.json',
                            data={'rows': [], 'page_range': ['2024-01-01', '2024-12-31']}))
    assert not collection.get_dates(batch)['progress']['discovering']


def test_remaining_estimate_excludes_child_startup_for_each_claim(monkeypatch):
    from types import SimpleNamespace

    import iirp.events.collection_worker as worker
    batch = seed_collection(monkeypatch)
    elapsed = 0
    monkeypatch.setattr(worker, 'time', SimpleNamespace(monotonic=lambda: elapsed))
    runner = HeaderRunner()
    original = runner.run
    estimates = []
    def slow_start(kind, target, checkpoint):
        nonlocal elapsed
        if runner.calls:
            estimates.append(collection.get_dates(batch)['progress']['remaining_seconds'])
        elapsed += 20 if not runner.calls else 1
        return original(kind, target, checkpoint)
    runner.run = slow_start
    job = claim(allowed_kinds={'sec_earnings_document'})
    execute_business(job, runner=runner)
    with session() as s:
        point = s.get(Job, job.id).checkpoint
        assert point['header_count'] == 3 and point['header_seconds'] == 22
        assert point['header_pace_count'] == 2 and point['header_pace_seconds'] == 2
    assert estimates == [2, 1]  # A 20-second startup never becomes a 40-second estimate.
    assert collection.get_dates(batch)['progress']['remaining_seconds'] is None


@pytest.mark.parametrize('encoding', ['utc', 'ahead'])
@pytest.mark.parametrize('form,period,quarter', [('10-Q', '2024-03-31', 1), ('10-K', '2023-12-31', 4)])
def test_fiscal_period_includes_same_day_reports_in_both_clock_encodings(encoding, form, period, quarter):
    def stamp(clock):
        value = submissions_stamp('2024-05-02', clock)
        if encoding == 'utc':
            return datetime.fromisoformat(sec_clock(value)).astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')
        return value
    original = filing(acceptanceDateTime=stamp('16:01:00'))
    report = filing(form=form, reportDate=period, acceptanceDateTime=stamp('16:02:00'))
    assert fiscal_period(original, [report], '1231') == (2024 if quarter == 1 else 2023, quarter)
    collection.apply_headers([original], {original['accessionNumber']: '2024-05-02T16:01:00-04:00'})
    assert fiscal_period(original, [report], '1231') == (2024 if quarter == 1 else 2023, quarter)


def test_transient_group_failure_retries_only_missing_original(monkeypatch):
    batch = seed_collection(monkeypatch, pending=(1,))
    failed = '0000320193-24-000001'
    runner = HeaderRunner(fail=failed)
    job = claim(allowed_kinds={'sec_earnings_document'})
    execute_business(job, runner=runner)
    planner.plan_tick()
    result = collection.get_dates(batch)
    assert result['status'] == 'RUNNING' and result['progress']['failed'] == 0
    assert result['errors'] == []
    assert result['progress']['waiting_retry']
    assert result['progress']['remaining_seconds'] is None
    assert result['progress']['pending_remaining_seconds'] is None
    with session() as s:
        from iirp.models import RequestScope
        scope = s.scalar(select(RequestScope).where(RequestScope.batch_id == batch))
        assert json.loads(scope.checkpoint['progress_message'])['code'] == 'events.dates.header_retry'
    assert next(e for e in result['events'] if e['accession'] == failed)['header_status'] == 'waiting'
    with session() as s, s.begin():
        current = s.get(Job, job.id)
        assert current.status == 'RETRY_WAIT'
        current.available_at = collection.now() - timedelta(seconds=1)
    runner.fail = None
    execute_business(claim(allowed_kinds={'sec_earnings_document'}), runner=runner)
    planner.plan_tick()
    result = collection.get_dates(batch)
    assert result['status'] == 'SUCCEEDED' and result['errors'] == []
    assert result['progress']['checked'] == 3
    assert len(runner.calls) == 4 and runner.calls.count(failed) == 2


@pytest.mark.parametrize('action', ['cancel', 'pause'])
def test_pending_estimate_counts_only_unresolved_and_stops_without_active_jobs(monkeypatch, action):
    from iirp.jobs.batches import control_batch
    batch = seed_collection(monkeypatch, count=10, pending=(0, 1))
    result = collection.get_dates(batch)
    assert result['progress']['remaining_seconds'] == 8
    assert result['progress']['pending_remaining_seconds'] == 2
    control_batch(batch, action)
    result = collection.get_dates(batch)
    assert result['progress']['remaining_seconds'] is None
    assert result['progress']['pending_remaining_seconds'] is None


def test_failed_archive_discovery_finishes_and_can_retry(monkeypatch):
    from iirp.jobs.batches import control_batch
    batch = seed_collection(monkeypatch)
    with session() as s, s.begin():
        page = s.get(EarningsSource, ('AAPL', 'sec_page', 'https://data.sec.gov/submissions/CIK0000320193.json'))
        page.data = {**page.data, 'files': [{'name': 'CIK0000320193-submissions-001.json',
                                          'filingFrom': '2024-01-01', 'filingTo': '2024-12-31'}]}
    planner.plan_tick()
    archive = claim(allowed_kinds={'sec_earnings'})
    from iirp.jobs.queue import fenced
    assert fenced(archive, status='FAILED', error='synthetic archive failure')
    execute_business(claim(allowed_kinds={'sec_earnings_document'}), runner=HeaderRunner())
    planner.plan_tick()
    result = collection.get_dates(batch)
    assert result['status'] == 'PARTIAL'
    assert not result['progress']['discovering'] and result['errors']
    assert result['progress']['discovery_incomplete']
    control_batch(batch, 'retry_failed')
    planner.plan_tick()
    assert collection.get_dates(batch)['progress']['discovering']
    assert claim(allowed_kinds={'sec_earnings'}) is not None


def test_a_busy_database_does_not_use_up_an_originals_attempts(monkeypatch):
    """Three lock timeouts on the SEC budget row counted against one original; it was then
    skipped and the group ended without it."""
    batch_id = seed_collection(monkeypatch)
    busy = '0000320193-24-000002'

    class Busy(HeaderRunner):
        def run(self, kind, target, checkpoint):
            if target['accession'] == busy and self.calls.count(busy) < 3:
                self.calls.append(busy)
                return {'ok': False, 'error': 'synthetic lock timeout', 'database_busy': True}
            return super().run(kind, target, checkpoint)

    runner, seen = Busy(), []
    while (job := claim(allowed_kinds={'sec_earnings_document'})) is not None:
        execute_business(job, runner=runner)
        planner.plan_tick()
        with session() as s, s.begin():
            current = s.get(Job, job.id)
            seen.append((current.status, current.attempts, current.checkpoint['header_attempts']))
            if current.status == 'RETRY_WAIT':
                current.available_at = collection.now()
        assert len(seen) < 10
    assert seen[:3] == [('RETRY_WAIT', 0, {})] * 3 and seen[-1][0] == 'SUCCEEDED'
    result = collection.get_dates(batch_id)
    assert result['progress']['checked'] == 3 and result['status'] == 'SUCCEEDED'


def test_header_retry_budget_survives_bounded_yields(monkeypatch):
    from types import SimpleNamespace

    import iirp.events.collection_worker as worker
    batch = seed_collection(monkeypatch, pending=(2,))
    failed = '0000320193-24-000002'
    elapsed = 0
    monkeypatch.setattr(worker, 'time', SimpleNamespace(monotonic=lambda: elapsed))
    runner = HeaderRunner(fail=failed)
    original = runner.run
    def slow_failure(kind, target, checkpoint):
        nonlocal elapsed
        response = original(kind, target, checkpoint)
        if not response['ok']:
            elapsed += 91
        return response
    runner.run = slow_failure
    for _ in range(4):
        job = claim(allowed_kinds={'sec_earnings_document'})
        if job is None:
            break
        execute_business(job, runner=runner)
        planner.plan_tick()
        with session() as s, s.begin():
            current = s.get(Job, job.id)
            assert current.checkpoint['header_attempts'][failed] <= 3
            if current.status == 'RETRY_WAIT':
                current.available_at = collection.now() - timedelta(seconds=1)
    assert runner.calls.count(failed) == 3
    result = collection.get_dates(batch)
    assert result['status'] == 'PARTIAL' and result['progress']['checked'] == 2


@pytest.mark.parametrize('main_arrived', [False, True])
@pytest.mark.parametrize('running', [False, True])
def test_yahoo_only_waits_for_sec_and_cancel_finishes_discovery(monkeypatch, main_arrived, running):
    from iirp.jobs.batches import control_batch
    from iirp.models import RequestScope
    batch = seed_collection(monkeypatch)
    with session() as s, s.begin():
        page = s.get(EarningsSource, ('AAPL', 'sec_page', 'https://data.sec.gov/submissions/CIK0000320193.json'))
        if main_arrived:
            page.data = {**page.data, 'rows': [], 'files': [{'name': 'CIK0000320193-submissions-001.json',
                       'filingFrom': '2024-01-01', 'filingTo': '2024-12-31'}]}
        else:
            s.delete(page)
    planner.plan_tick()
    result = collection.get_dates(batch)
    assert result['progress']['discovering']
    assert result['progress']['pending_remaining_seconds'] is None
    row, = result['events']
    assert row['date_source'] == 'yahoo' and row['earnings']['eps_actual'] == 1.53
    assert row['timing_pending'] and row['session'] == 'unknown' and row['announced_at'] is None
    job = claim(allowed_kinds={'sec_earnings'}) if running else None
    control_batch(batch, 'cancel')
    if running:
        from iirp.jobs.queue import fenced
        assert not fenced(job)
    planner.plan_tick()
    with session() as s:
        assert s.scalar(select(RequestScope.status).where(RequestScope.batch_id == batch)) == 'CANCELLED'
    result = collection.get_dates(batch)
    assert result['status'] == 'CANCELLED'
    assert not result['progress']['discovering'] and result['progress']['discovery_incomplete']
    assert result['events'][0]['timing_pending']
    control_batch(batch, 'continue_remaining')


def test_stopped_originals_are_unchecked(monkeypatch):
    from iirp.jobs.batches import control_batch
    batch = seed_collection(monkeypatch)
    control_batch(batch, 'cancel')
    assert {e['header_status'] for e in collection.get_dates(batch)['events']} == {'unchecked'}


def test_bounded_group_yield_tries_new_originals_before_retry_backoff(monkeypatch):
    from types import SimpleNamespace

    import iirp.events.collection_worker as worker
    batch = seed_collection(monkeypatch, pending=(2,))
    elapsed = 0
    monkeypatch.setattr(worker, 'time', SimpleNamespace(monotonic=lambda: elapsed))
    failed = '0000320193-24-000002'
    runner = HeaderRunner(fail=failed)
    original = runner.run
    def slow_failure(kind, target, checkpoint):
        nonlocal elapsed
        response = original(kind, target, checkpoint)
        if not response['ok']:
            elapsed += 91
        return response
    runner.run = slow_failure
    job = claim(allowed_kinds={'sec_earnings_document'})
    execute_business(job, runner=runner)
    with session() as s:
        assert s.get(Job, job.id).status == 'QUEUED'
    assert runner.calls == [failed]
    execute_business(claim(allowed_kinds={'sec_earnings_document'}), runner=runner)
    assert runner.calls == [failed, '0000320193-24-000001', '0000320193-24-000000']
    with session() as s:
        assert s.get(Job, job.id).checkpoint['header_attempts'][failed] == 1
        assert s.get(Job, job.id).status == 'RETRY_WAIT'
        assert s.get(Job, job.id).available_at > collection.now()
    planner.plan_tick()
    assert collection.get_dates(batch)['progress']['checked'] == 2


def test_provider_aliases_follow_the_original_pair_not_an_editable_date():
    sec = filing()
    yahoo = {'announced_at': '2024-05-01T16:00:00-04:00', 'earnings': {'eps_actual': 1.2}}
    single = merge_dates('AAPL', [], [yahoo], None, '2024-01-01', '2024-12-31')[0]
    merged = merge_dates('AAPL', [sec], [yahoo], None, '2024-01-01', '2024-12-31')[0]
    assert single['source_keys'] == ['AAPL:yahoo:2024-05-01']
    assert merged['date_source'] == 'sec_yahoo'
    assert merged['source_keys'] == [sec['accessionNumber'], *single['source_keys']]
    assert merged['date'] == '2024-05-02'


# The shape of GOOGL in 2023: a segment-recast 8-K under Item 2.02 five days before the
# quarterly release maps to the same quarter through the next 10-Q and pairs with no EPS.
def googl_2023_q1():
    recast = filing('2023-04-20', '16:24:04', accessionNumber='0001652044-23-000034',
                    items='2.02,8.01,9.01')
    release = filing('2023-04-25', '16:01:48', accessionNumber='0001652044-23-000041')
    report = filing('2023-04-26', '20:15:00', accessionNumber='0001652044-23-000045', form='10-Q',
                    items='', reportDate='2023-03-31')
    yahoo = [{'announced_at': '2023-04-25T16:00:00-04:00', 'fetched_at': '2026-10-27',
              'earnings': {'eps_actual': 1.17, 'eps_estimate': 1.07}}]
    return [recast, release, report], yahoo


def submitted(rows):
    """Rows as the date list submits them: provider bookkeeping is not event data."""
    internal = {'timing_pending', 'date_pending', 'source_keys', 'dropped_duplicate'}
    events = [{k: v for k, v in row.items() if k not in internal} for row in rows]
    return json.dumps({'events': events})


def test_uncertain_duplicate_quarter_is_dropped_and_restoring_it_is_checked_again():
    from iirp.events.dates import drop_uncertain_duplicates
    from iirp.events.input import EventInputError

    sec, yahoo = googl_2023_q1()
    rows = merge_dates('GOOGL', sec, yahoo, '1231', '2023-01-01', '2023-12-31')
    rows = drop_uncertain_duplicates(rows)
    shape = [(r['date'], r['fiscal_year'], r['fiscal_quarter'], r['date_source'],
              bool(r['uncertain'])) for r in rows]
    assert shape == [('2023-04-25', 2023, 1, 'sec_yahoo', False),
                     ('2023-04-20', 2023, 1, 'sec', True)]
    assert [r.get('dropped_duplicate') for r in rows] == [None, True]
    kept = [r for r in rows if not r.get('dropped_duplicate')]
    assert [e['date'] for e in parse_events(submitted(kept), 'earnings')] == ['2023-04-25']
    with pytest.raises(EventInputError) as raised:
        parse_events(submitted(rows), 'earnings')
    # The issue names the column the user sees, not the JSON key.
    assert raised.value.errors[0]['message'].startswith('{"code":"events.input.duplicate_quarter"')
    issue = json.loads(json.loads(str(raised.value))['params']['issues'][0])
    assert issue['params']['field'] == {'code': 'events.input.field_label', 'params': {
        'label': {'code': 'ui.events.dates.fiscal', 'params': {}}, 'key': 'fiscal_quarter'}}
    assert '财年财季（fiscal_quarter）：' in zh(str(raised.value))


@pytest.mark.parametrize('flags,dropped', [
    ((False, False), [None, None]),         # Two certain rows: the user decides.
    ((True, True), [None, None]),           # No certain row to keep.
    ((False, True, True), [None, True, True]),  # Several uncertain rows beside one certain row.
])
def test_only_a_quarter_with_exactly_one_certain_row_drops_the_others(flags, dropped):
    from iirp.events.dates import drop_uncertain_duplicates

    rows = [{'date': f'2024-0{4 + i}-01', 'fiscal_year': 2024, 'fiscal_quarter': 1,
             'date_source': 'sec', 'uncertain': flag} for i, flag in enumerate(flags)]
    rows.append({'date': '2024-07-01', 'fiscal_year': None, 'fiscal_quarter': None,
                 'uncertain': True})
    assert [r.get('dropped_duplicate') for r in drop_uncertain_duplicates(rows)] == [*dropped, None]


def test_an_uncertain_row_matched_to_a_market_release_is_kept_and_still_checked():
    from iirp.events.dates import drop_uncertain_duplicates
    from iirp.events.input import EventInputError

    sec, yahoo = googl_2023_q1()
    rows = merge_dates('GOOGL', sec, yahoo, '1231', '2023-01-01', '2023-12-31')
    # The release pairs with Yahoo but its header clock conflicts; the recast reads as certain.
    rows[0]['uncertain'], rows[1]['uncertain'] = True, False
    rows = drop_uncertain_duplicates(rows)
    assert [(r['date_source'], r.get('dropped_duplicate')) for r in rows] == [
        ('sec_yahoo', None), ('sec', None)]
    with pytest.raises(EventInputError, match='duplicate_quarter'):
        parse_events(submitted(rows), 'earnings')


def test_an_uncertain_filing_with_eps_is_kept():
    from iirp.events.dates import drop_uncertain_duplicates

    rows = [{'date': '2024-04-25', 'fiscal_year': 2024, 'fiscal_quarter': 1,
             'date_source': 'sec_yahoo', 'uncertain': False},
            {'date': '2024-04-20', 'fiscal_year': 2024, 'fiscal_quarter': 1, 'date_source': 'sec',
             'earnings': {'eps_actual': 1.1}, 'uncertain': True}]
    assert [r.get('dropped_duplicate') for r in drop_uncertain_duplicates(rows)] == [None, None]


def test_two_certain_rows_in_one_quarter_still_need_the_user():
    from iirp.events.dates import drop_uncertain_duplicates
    from iirp.events.input import EventInputError

    sec, yahoo = googl_2023_q1()
    # Without a market release nearby neither filing is uncertain.
    rows = drop_uncertain_duplicates(merge_dates('GOOGL', sec, [], '1231', '2023-01-01',
                                                 '2023-12-31'))
    assert len(rows) == 2 and not any(r.get('dropped_duplicate') or r['uncertain'] for r in rows)
    with pytest.raises(EventInputError, match='duplicate_quarter'):
        parse_events(submitted(rows), 'earnings')


def test_date_list_marks_the_dropped_duplicate_in_the_response(monkeypatch):
    from fastapi.testclient import TestClient
    from iirp.api.app import app

    monkeypatch.setattr(collection, 'configured', lambda: True)
    with session() as s, s.begin():
        s.add(Issuer(id='0001652044', name='Synthetic issuer'))
        s.add(Security(symbol='GOOGL', issuer_id='0001652044'))
    created = collection.request_dates('GOOGL', 5)
    sec, yahoo = googl_2023_q1()
    for row in sec:
        accession = row['accessionNumber']
        folder = accession.replace('-', '')
        row['url'] = f'https://www.sec.gov/Archives/edgar/data/1652044/{folder}/{accession}.txt'
    with session() as s, s.begin():
        s.add(EarningsSource(symbol='GOOGL', provider='sec_page',
                             key='https://data.sec.gov/submissions/CIK0001652044.json',
                             data={'rows': sec, 'files': [], 'fiscalYearEnd': '1231'}))
        s.add(EarningsSource(symbol='GOOGL', provider='yahoo', key='snapshot',
                             data={'start': '2018-01-01', 'records': yahoo}))
    planner.plan_tick()
    response = TestClient(app).get(f"/api/v1/events/earnings-dates/{created['batch_id']}")
    assert response.status_code == 200
    assert [(e['date'], e['dropped_duplicate']) for e in response.json()['events']] == [
        ('2023-04-25', None), ('2023-04-20', True)]


def test_saved_pages_leave_other_forms_in_the_database(monkeypatch):
    from iirp.db import engine
    from sqlalchemy import event

    batch_id = seed_collection(monkeypatch)
    before = collection.get_dates(batch_id)
    notes = [filing('2015-01-05', form='424B2', items='', accessionNumber=f'0000320193-15-{n:06}')
             for n in range(300)]
    with session() as s, s.begin():
        page = s.scalar(select(EarningsSource).where(EarningsSource.provider == 'sec_page'))
        page.data = {**page.data, 'rows': [*notes, *page.data['rows'], {'form': '4'}]}
        key, kept = page.key, [r for r in page.data['rows'] if r['form'] in collection.READ_FORMS]
    with session() as s:
        [saved] = collection.saved_pages(s, 'AAPL')
    assert (saved.key, saved.data['rows'], saved.first_filed) == (key, kept, '2015-01-05')
    assert {name: saved.data[name] for name in ('files', 'fiscalYearEnd', 'page_range')} == {
        name: page.data.get(name) or ([] if name == 'files' else None)
        for name in ('files', 'fiscalYearEnd', 'page_range')}
    statements = []

    def record(conn, cursor, statement, parameters, *_):
        statements.append((statement, parameters))

    event.listen(engine(), 'before_cursor_execute', record)
    try:
        after = collection.get_dates(batch_id)
        planner.plan_tick()  # Planning the ticker's batch reads its pages too.
    finally:
        event.remove(engine(), 'before_cursor_execute', record)
    assert after == before
    whole = [statement for statement, parameters in statements
             if 'earnings_source.data AS' in statement and 'sec_page' in dict(parameters).values()
             and 'earnings_source.provider !=' not in statement]
    assert whole == []
