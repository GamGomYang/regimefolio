"""Measure each horizon in a fresh process using a temporary observation archive."""
import json
from pathlib import Path
import resource
import subprocess
import sys
import tempfile
from time import perf_counter
from unittest.mock import patch

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import live_core
import signal_math
from market_evidence import archive, as_of, capture, verify


def measure(years):
    days = pd.bdate_range("2005-01-03",periods=252*years)
    rng = np.random.default_rng(20261218)
    steps = rng.uniform(-.01,.01,(len(days),len(live_core.TICKERS)))
    steps[:100,:] = 0
    prices = pd.DataFrame(100*np.cumprod(1+steps,axis=0),index=days,columns=live_core.TICKERS)
    stamp = pd.Timestamp("2026-01-01T00:00Z")
    def raw(frame):
        return frame.rename_axis("Date").to_csv().encode()
    original = raw(prices)
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder)/"test.db"
        conn = archive(path,create=True)
        def save(payload, version, now):
            capture(conn,"mirror","SPY","benchmark",payload,now,now,version=version,clock=lambda:now)
        before = perf_counter()
        save(original,"v1",stamp)
        initial_time = perf_counter()-before
        initial_size = path.stat().st_size
        before = perf_counter()
        for i in range(1,101):
            save(original,"v1",stamp+pd.Timedelta(seconds=i))
        repeat_time = perf_counter()-before
        repeat_size = path.stat().st_size
        changed = prices.tail(1).copy()
        changed.iloc[0,0] += .01
        after = stamp+pd.Timedelta(minutes=2)
        before = perf_counter()
        save(raw(changed),"v2",after)
        changed_time = perf_counter()-before
        before = perf_counter()
        rows = as_of(conn,"mirror",after)
        query = perf_counter()-before
        panel = rows.pivot(index="observation_date",columns="symbol",values="value")
        panel.index = pd.to_datetime(panel.index)
        macro = pd.Series(2.1,index=days)
        counts = {}
        slope = signal_math.precise_slopes
        def count(p,indicator,slopes,*baskets):
            scale = indicator.abs().rolling(60).max()
            counts["slope_fraction_windows"] = int((slopes.abs()<=1e-12*scale).sum())
            return slope(p,indicator,slopes,*baskets)
        counts["sma_fraction_windows"] = int(np.isclose(panel.SPY,panel.SPY.rolling(200).mean(),rtol=1e-12,atol=0).sum())
        before = perf_counter()
        with patch.object(signal_math,"precise_slopes",count):
            result = live_core.signal_details(panel,macro)
        strategy = perf_counter()-before
        assert result.index[-1] == days[-1] and len(rows)==prices.size
        size = path.stat().st_size
        data = verify(conn)
        conn.close()
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return dict(years=years,sessions=len(days),insert_s=initial_time,repeat100_s=repeat_time,
                    correction_s=changed_time,asof_s=query,strategy_s=strategy,sqlite_bytes=size,
                    duplicate_growth_bytes=repeat_size-initial_size,peak_rss_bytes=rss if sys.platform=="darwin" else rss*1024,
                    **counts,**data)


if __name__=="__main__":
    if len(sys.argv)>1:
        print(json.dumps(measure(int(sys.argv[1]))))
    else:
        print(json.dumps([json.loads(subprocess.check_output([sys.executable,__file__,str(n)])) for n in (1,5,10)],indent=2))
