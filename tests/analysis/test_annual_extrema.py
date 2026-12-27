"""Annual extreme months: daily high/low, earliest ties, complete years only."""
from datetime import date
from decimal import Decimal

from iirp.analysis.annual_extrema import annual_extrema
from iirp.analysis.calendar import sessions
from iirp.analysis.research import compute_research


def prices():
    return {d:{'open':Decimal(100),'close':Decimal(100),'high':Decimal(110),'low':Decimal(90)}
            for d in sessions(date(2024,1,1),date(2026,10,1))}


def test_complete_years_ties_and_current_are_separate():
    index=prices()
    for d in [date(2024,7,1),date(2024,12,2)]:
        index[d]['high']=Decimal(200)
    for d in [date(2024,3,1),date(2024,5,1)]:
        index[d]['low']=Decimal(20)
    index[date(2025,12,1)]['high']=Decimal(300)
    index[date(2025,3,3)]['low']=Decimal(10)
    index[date(2026,9,1)]['high']=Decimal(999)
    data=annual_extrema(index,[2024,2025],2026,date(2026,10,1))
    assert data['n']==2
    assert data['years'][0]['high']=={'date':'2024-07-01','month':7,'price':'200'}
    assert data['years'][0]['low']['date']=='2024-03-01'
    assert data['low_months'][0]=={'month':3,'count':2}
    assert sum(m['count'] for m in data['high_months'])==2
    assert data['current']['high']['price']=='999'
    assert next(m['count'] for m in data['high_months'] if m['month']==9)==0


def test_missing_or_invalid_day_cannot_certify_a_full_year():
    index=prices()
    del index[date(2024,2,1)]
    index[date(2025,2,3)]['low']=None
    data=annual_extrema(index,[2024,2025],2026,date(2026,10,1))
    assert data['n']==0 and data['incomplete_years']==[2024,2025]
    assert data['current'] is not None


def test_monthly_result_uses_highs_not_close_and_freezes_the_basis():
    index=prices()
    index[date(2025,8,1)]['high']=Decimal(900)
    bars=[{'date':str(d),'status':'VALID',**{k:str(v) for k,v in bar.items()}} for d,bar in index.items()]
    result=compute_research({'kind':'monthly','historical_years':2,'current_year':2026,
                             'cutoff_date':'2026-10-01'},bars,today=date(2026,10,1))
    data=result['annual_extrema']
    assert data['price_basis']=='split_only' and data['n']==2
    assert data['years'][1]['high']['month']==8
    assert data['years'][1]['high']['price']=='900'
