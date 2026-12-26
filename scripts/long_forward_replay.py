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
from observe_market import collect_batch
from unittest.mock import patch


def run(sessions_count, scenario="rotation"):
    if scenario not in ("rotation", "drift"):
        raise ValueError("unknown scenario")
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
        previous_signal = {}
        regimes = set()
        rebalance_count = 0
        root = None
        dividend_day = run_days[2] if scenario == "rotation" else None
        def regime(day):
            if scenario == "drift":
                return 0
            return ((day.year - 2024) * 12 + day.month - 12) % 4

        def price(symbol, day):
            if scenario == "drift":
                step = {"XLP": 7, "IEF": 3}.get(symbol, 0)
                return Q(10000 + dates.get_loc(day) * step, 100)
            if symbol == "SPY" and regime(day) in (1, 3) and cal.next_session(day).month != day.month:
                return Q(110)
            return Q(100)

        for offset, day in enumerate(run_days):
            at = cal.session_close(day) + pd.Timedelta(minutes=15)
            index = dates[:initial+1] if not offset else dates[initial+offset-1:initial+offset+1]
            times = [int(d.tz_localize("America/New_York").timestamp()) for d in index]
            for symbol in TICKERS:
                closes = [float(price(symbol, d)) for d in index]
                adjusted = closes.copy()
                events = {}
                if day == dividend_day and symbol == "XLP":
                    adjusted[0] = 90.
                    events = {"dividends": {str(times[-1]): {"date": times[-1], "amount": 10}}}
                result = {"meta": {"symbol": symbol, "currency": "USD"}, "timestamp": times,
                          "indicators": {"quote": [{"close": closes}], "adjclose": [{"adjclose": adjusted}]},
                          "events": events}
                body = json.dumps({"chart": {"result": [result]}}).encode()
                if offset == 1 and symbol == "XLE":
                    with patch("observe_market.collect", side_effect=TimeoutError()), patch("observe_market.utc", return_value=at):
                        assert collect_batch(conn, "yahoo", [symbol])[0]["error"] == "TimeoutError"
                    assert advance(conn, clock=lambda: at) == "PRICE_EVIDENCE_PENDING"
                capture(conn, "yahoo", symbol, "synthetic", body, at, at, clock=lambda: at)
            macro = pd.Series([3. + dates.get_loc(d) / 1000 if regime(d) in (2, 3) and cal.next_session(d).month != d.month else 2.
                               for d in index], index=index, name="T5YIE")
            capture(conn, "fred", "SPY", "synthetic", macro.rename_axis("observation_date").to_csv().encode(),
                    at, at, clock=lambda: at)
            advance(conn, clock=lambda: at)
            if offset:
                marks = {s: price(s, day) for s in TICKERS}
                if day == dividend_day:
                    holdings["XLP"] *= Q(10, 9)
                equity=sum(q*marks[s] for s,q in holdings.items()) if holdings else Q(1000)
                if previous_signal:
                    turnover=sum(abs(equity*previous_signal.get(s,0)-holdings.get(s,0)*p) for s,p in marks.items())
                    equity-=turnover/1000
                    holdings = {s: equity*w/marks[s] for s,w in previous_signal.items()}
                    rebalance_count+=1
                row=conn.execute("SELECT * FROM forward_nav WHERE day=?",(str(day.date()),)).fetchone()
                assert row and abs(float(equity)-row["equity"])<1e-8
                assert all(abs(float(q)-json.loads(row["holdings"])[s])<1e-10 for s,q in holdings.items())
            previous_signal = {}
            if cal.next_session(day).month != day.month:
                previous_signal = [{"XLP": Q(1,2), "IEF": Q(1,2)}, {"XLK": Q(1)},
                                   {"XLU": Q(1)}, {"XLE": Q(1)}][regime(day)]
                regimes.add(regime(day))
                signal = conn.execute("SELECT weights FROM forward_signal WHERE day=?", (str(day.date()),)).fetchone()
                assert json.loads(signal[0]) == previous_signal, (day, signal[0], previous_signal)
            if offset==sessions_count//2:
                root=publish(conn,checkpoint)["sha256"]
        summary=replay(conn)
        assert summary["valuations"]==sessions_count
        assert validate(conn,checkpoint,root)["status"]=="CHECKPOINT_MATCH"
        result=dict(scenario=scenario, regimes=len(regimes), sessions=sessions_count,rebalances=rebalance_count,final_equity=float(equity),
                    replay=summary,checkpoint_extension="PASS",sqlite_bytes=path.stat().st_size,
                    seconds=perf_counter()-started)
        conn.close()
        return result


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--sessions",type=int,default=250)
    parser.add_argument("--scenario",choices=["rotation","drift"],default="rotation")
    args=parser.parse_args()
    if args.sessions<2:
        parser.error("sessions must be at least 2")
    print(json.dumps(run(args.sessions, args.scenario),indent=2))
