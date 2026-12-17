import json
import random
import sqlite3
from fractions import Fraction as Q

import pandas as pd
import pytest
import backtest as b
import live_core as live
import fetch_data as fetch
from safety import SafetyError
from test_live_blackbox import seed_market
from reference.strategy import regime, rebalance


def market():
    idx = pd.bdate_range('2024-01-01',periods=201)
    return pd.DataFrame(100.,index=idx,columns=live.TICKERS), pd.Series(2.,index=idx)


def test_t02_inputs():
    p,m = market()
    assert live.signal_details(p[:199],m[:199]).empty
    assert len(live.signal_details(p[:200],m[:200])) == 1
    for fn in (live.signal_details,b.compute_signals):
        for bad in (p[::-1],pd.concat([p,p.tail(1)]),p.mask(p.index.to_series().eq(p.index[10]),axis=0)):
            with pytest.raises(SafetyError):
                fn(bad,m.reindex(bad.index))


def test_t02_regimes():
    p,m = market()
    for spy,rate,expected in [(100,2,{'XLP':.5,'IEF':.5}),(100,2.1,{'XLU':1}),
                              (101,2,{'XLK':1}),(101,2.1,{'XLE':1})]:
        p.loc[p.index[-1],'SPY'],m.iloc[-1] = spy,rate
        pair = regime(p.to_dict('list'),m.tolist())
        r = live.signal_details(p,m).iloc[-1]
        assert (r.growth_on,r.inflation_on) == pair
        assert b.REGIME_POSITIONS[pair] == expected


def test_t03_equal_paths():
    p,m = market()
    rng = random.Random(0)
    p.iloc[:,:] = [[rng.randrange(80,121)]*len(p.columns) for _ in p.index]
    m[:] = 2.1
    assert not regime(p.to_dict('list'),m.tolist())[1]
    for result in (live.signal_details(p,m),b.compute_signals(p,m)[0]):
        assert not result.inflation_on.any()


def test_t03_scale_prefix_momentum():
    p,m = market()
    m[:] = 2.1
    for final in (99.,100.,100.00000000001,101.):
        p.loc[p.index[-1],'XLE'] = final
        for scale in (1,10):
            prices = p*scale
            expected = regime(prices.to_dict('list'),m.tolist())
            r = live.signal_details(prices,m)
            assert bool(r.inflation_on.iloc[-1]) == expected[1]
            pd.testing.assert_frame_equal(r.iloc[:-1],live.signal_details(prices[:-1],m[:-1]))
    p.loc[:,'XLE'] = 100.
    for lag in (59,60,61):
        m[:] = 2.1
        m.iloc[-1-lag] = 2.
        assert bool(live.signal_details(p,m).inflation_on.iloc[-1]) == (lag==60)


def test_t04_calendar():
    for day,close,nxt in [('2024-03-28','20','2024-04-01'),('2024-11-29','18','2024-12-02'),
                          ('2025-03-31','20','2025-04-01')]:
        assert live.is_month_end_session(day)
        assert live.nyse_calendar().session_close(day)==pd.Timestamp(day+'T'+close+':00Z')
        assert live.next_session(day)==pd.Timestamp(nxt)


def test_t04_late(tmp_path):
    db = tmp_path/'late.db'
    seed_market(db)
    with sqlite3.connect(db) as c:
        live.initialize(c)
        live.set_setting(c,'live_start_date','2025-01-31')
        live.freeze_signals(c,now='2025-03-31T21:00Z')
        live.rebuild_shadow_and_benchmark(c)
        assert c.execute("SELECT count(*) FROM live_daily_nav WHERE portfolio='shadow'").fetchone()[0]==0


def test_t05_vintage():
    c = sqlite3.connect(':memory:')
    c.executescript(fetch.SCHEMA)
    idx = pd.DatetimeIndex(['2025-01-31'],name='Date')
    for x,y,ts in [(1.9,100.,'2025-01-31'),(2.1,90.,'2025-02-03')]:
        times = dict(published_at=ts+'T21:01Z',received_at=ts+'T21:05Z')
        fetch.upsert_fred_series(c,'T5YIE',pd.Series([x],index=idx),**times)
        fetch.upsert_prices(c,pd.DataFrame({'SPY':[y]},index=idx),**times)
    for when,expected in [('21:04Z',(100,1.9)),('21:05Z',(90,2.1))]:
        p,m = live.load_market(c,as_of='2025-02-03T'+when)
        assert (p.SPY.iloc[0],m.iloc[0]) == expected


def test_t05_no_time(tmp_path):
    db=tmp_path/'unknown.db'
    seed_market(db)
    with sqlite3.connect(db) as c:
        live.initialize(c)
        c.execute('DROP TABLE IF EXISTS market_vintages')
        with pytest.raises(SafetyError,match='AVAILABILITY'):
            live.freeze_signals(c,now='2025-03-31T21:00Z')


def test_t06_drift(tmp_path):
    db=tmp_path/'drift.db'
    seed_market(db)
    with sqlite3.connect(db) as c:
        live.initialize(c)
        live.set_setting(c,'live_start_date','2025-01-31')
        for d in ('2025-01-31','2025-02-28'):
            at=d+'T21:15:00Z'
            c.execute("INSERT INTO live_signal_snapshots VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (d,at,1,100,100,0,2,2,0,0,0,0,0,'XLP+IEF','{"XLP":0.5,"IEF":0.5}',d,'synthetic'))
            c.execute('INSERT INTO signal_provenance VALUES(?,?,?,?,?)',(d,'synthetic',d,at,'synthetic'))
        c.execute('UPDATE prices SET close=100')
        c.execute("UPDATE prices SET close=200 WHERE ticker='XLP' AND date>='2025-02-04'")
        import vintages
        for day in c.execute("SELECT DISTINCT date FROM prices WHERE date>='2025-02-03'"):
            at = live.nyse_calendar().session_close(day[0])+pd.Timedelta(minutes=1)
            vintages.record(c,'adjusted_close',c.execute('SELECT * FROM prices WHERE date=?',day),at,at)
        live.rebuild_shadow_and_benchmark(c)
        shares={}
        cash=Q(1000)
        for date,price in [('2025-02-03',100),('2025-03-03',200)]:
            nav,cash,shares=rebalance(cash,shares,{'XLP':price,'IEF':100},
                                      {'XLP':Q(1,2),'IEF':Q(1,2)},Q(1,1000))
            value,balance,positions=c.execute("SELECT equity,cash,positions FROM live_daily_nav WHERE portfolio='shadow' AND date=?",(date,)).fetchone()
            assert value==pytest.approx(float(nav))
            assert balance==pytest.approx(float(cash))
            for k,q in shares.items():
                assert json.loads(positions)[k]==pytest.approx(float(q))
    idx=pd.date_range('2025-01-01',periods=3)
    returns=pd.DataFrame({'XLP':[0,1,-.5],'IEF':[0,0,0]},index=idx)
    fixed=b.simulate([(idx[0],idx[2],None,{'XLP':.5,'IEF':.5})],returns)
    assert (1+fixed).prod()==1.125
    assert sum(Q(1,2)*x for x in (2*Q(1,2),1))==1


def test_t04_confirmation_after_open(tmp_path):
    path=tmp_path/'late-confirmation.db'
    seed_market(path)
    with sqlite3.connect(path) as c:
        live.initialize(c)
        live.set_setting(c,'live_start_date','2025-02-28')
        c.execute("INSERT INTO live_signal_snapshots VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  ('2025-02-28','2025-03-03T15:00Z',1,100,100,0,2,2,0,0,0,0,0,'XLK','{"XLK":1}','2025-02-28','synthetic'))
        c.execute("INSERT INTO signal_provenance VALUES('2025-02-28','synthetic','2025-02-28','2025-03-03T15:00Z','synthetic')")
        live.rebuild_shadow_and_benchmark(c)
        assert not c.execute("SELECT 1 FROM live_daily_nav WHERE portfolio='shadow'").fetchone()
