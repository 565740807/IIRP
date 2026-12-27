"""Publication-aligned changes are independent of the existing reaction windows."""
from datetime import date
from decimal import Decimal

import pytest
from iirp.analysis.calendar import session_window
from iirp.analysis.event_windows import analyze_events, project_result


def result(day='2024-07-03', session='after_close'):
    days = session_window(date(2024,7,5),20,20)
    bars = [{'date':str(d),'status':'VALID','open':str(100+i),'close':str(102+i),
             'high':str(104+i),'low':str(99+i),'volume':'1234'} for i,d in enumerate(days)]
    event={'ticker':'TEST','date':day,'session':session,'name':'earnings', 'announced_at': day+'T16:05:00-04:00'}
    return analyze_events([event],bars,n=5,cutoff=days[-1],kind='earnings'),bars


@pytest.mark.parametrize('session',['before_open','during','after_close','unknown'])
def test_day_zero_is_release_date_in_every_session(session):
    data,bars=result(session=session)
    row=data['rows'][0]
    assert row['publication']['zero_date']=='2024-07-03'
    zero=next(c for c in row['publication']['days'] if c['offset']==0)
    index=next(i for i,b in enumerate(bars) if b['date']==zero['date'])
    assert abs(Decimal(zero['value']) - (Decimal(bars[index]['close'])/Decimal(bars[index-1]['close'])-1)) < Decimal('1e-27')
    assert abs(Decimal(zero['gap']) - (Decimal(bars[index]['open'])/Decimal(bars[index-1]['close'])-1)) < Decimal('1e-27')
    assert abs(Decimal(zero['intraday']) - (Decimal(bars[index]['close'])/Decimal(bars[index]['open'])-1)) < Decimal('1e-27')
    assert zero['volume']=='1234'
    if session=='after_close':
        assert row['reaction_date']=='2024-07-05'
        assert row['windows']['reaction']['end_date']=='2024-07-05'


@pytest.mark.parametrize('day,zero',[('2024-07-04','2024-07-05'),('2024-07-06','2024-07-08')])
def test_closed_publication_rolls_forward(day,zero):
    data,_=result(day)
    assert data['rows'][0]['publication']['zero_date']==zero
    assert data['rows'][0]['publication']['shifted']


@pytest.mark.parametrize('n',[3,5,10])
def test_projection_selection_footer_and_session_filter(n):
    data,_=result()
    projected=project_result(data,daily_n=n,session='after_close')
    assert len(projected['rows'][0]['publication']['days'])==2*n+1
    assert projected['daily']['n']==n
    zero=next(s for s in projected['daily']['summary'] if s['offset']==0)
    assert zero['n']==zero['up']==1
    assert abs(Decimal(zero['median'])-Decimal(next(c['value'] for c in projected['rows'][0]['publication']['days'] if c['offset']==0))) < Decimal('1e-30')
    empty=project_result(data,daily_n=n,session='before_open')
    assert not empty['rows'] and all(c['n']==0 and c['median'] is None for c in empty['daily']['summary'])
    # Projection must not mutate the frozen 21-cell result.
    assert len(data['rows'][0]['publication']['days'])==21


def test_missing_previous_session_is_not_bridged():
    data,bars=result()
    bars=[b for b in bars if b['date']!='2024-07-02']
    event={'ticker':'TEST','date':'2024-07-03','session':'after_close','name':'earnings'}
    data=analyze_events([event],bars,n=5,cutoff=date(2024,8,1),kind='earnings')
    zero=next(c for c in data['rows'][0]['publication']['days'] if c['offset']==0)
    assert zero['value'] is None and zero['gap'] is None and zero['intraday'] is not None


def test_older_results_remain_readable_until_normal_expiry():
    data,_=result()
    data['calculation_version']='event-windows-v4-context'
    for row in data['rows']:
        row.pop('publication')
    view=project_result(data)
    assert view['daily'] is None
    assert view['summary']==data['summary']
