"""Continuous synthetic forward operation, independently priced every day."""
import argparse
from fractions import Fraction as Q
import json
from pathlib import Path
import sys
import tempfile
from time import perf_counter

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import pandas as pd

from forward_checkpoint import publish, validate
from forward_replay import replay
from forward_shadow import advance
from market_evidence import archive, capture
from live_core import nyse_calendar, TICKERS


def run(sessions_count):
    cal = nyse_calendar()
    first = pd.Timestamp("2024-12-31")
    dates = cal.sessions_in_range("2024-01-02",cal.previous_session(cal.last_session))
    initial = dates.get_loc(first)
    run_days = dates[initial:initial+sessions_count+1]
    if len(run_days)!=sessions_count+1:
        raise ValueError("horizon outside fixture")
    started = perf_counter()
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory)/"forward.db"
        checkpoint = Path(directory)/"checkpoint.json"
        conn = archive(path,create=True)
        holdings = {}
        previous_signal = False
        rebalance_count = 0
        root = None
        def price(symbol,day):
            i = dates.get_loc(day)
            return Q(10000 + (i*7 if symbol=="XLP" else i*3 if symbol=="IEF" else 0),100)
        for offset,day in enumerate(run_days):
            at = cal.session_close(day)+pd.Timedelta(minutes=15)
            index = dates[:initial+1] if offset==0 else dates[initial+offset-1:initial+offset+1]
            panel = pd.DataFrame({s:[float(price(s,d)) for d in index] for s in TICKERS},index=index)
            capture(conn,"mirror","SPY","synthetic",panel.rename_axis("Date").to_csv().encode(),
                    at,at,version=str(day.date()),clock=lambda:at)
            macro = pd.Series(2.,index=index,name="T5YIE")
            capture(conn,"fred","SPY","synthetic",macro.rename_axis("observation_date").to_csv().encode(),
                    at,at,clock=lambda:at)
            advance(conn,"mirror",clock=lambda:at)
            if offset:
                marks={s:price(s,day) for s in ("XLP","IEF")}
                equity=sum(q*marks[s] for s,q in holdings.items()) if holdings else Q(1000)
                if previous_signal:
                    turnover=sum(abs(equity/2-holdings.get(s,0)*p) for s,p in marks.items())
                    equity-=turnover/1000
                    holdings={s:equity/2/p for s,p in marks.items()}
                    rebalance_count+=1
                row=conn.execute("SELECT * FROM forward_nav WHERE day=?",(str(day.date()),)).fetchone()
                assert row and abs(float(equity)-row["equity"])<1e-8
                assert all(abs(float(q)-json.loads(row["holdings"])[s])<1e-10 for s,q in holdings.items())
            previous_signal=cal.next_session(day).month!=day.month
            if offset==sessions_count//2:
                root=publish(conn,checkpoint)["sha256"]
        summary=replay(conn)
        assert summary["valuations"]==sessions_count
        assert validate(conn,checkpoint,root)["status"]=="CHECKPOINT_MATCH"
        result=dict(sessions=sessions_count,rebalances=rebalance_count,final_equity=float(equity),
                    replay=summary,checkpoint_extension="PASS",sqlite_bytes=path.stat().st_size,
                    seconds=perf_counter()-started)
        conn.close()
        return result


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--sessions",type=int,default=250)
    args=parser.parse_args()
    if args.sessions<2:
        parser.error("sessions must be at least 2")
    print(json.dumps(run(args.sessions),indent=2))
