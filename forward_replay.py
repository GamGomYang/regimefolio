"""Read-only, independent replay of the forward paper ledger."""
from bisect import bisect_right
from fractions import Fraction as Q
import json
import math

import pandas as pd

from market_evidence import APP_ID, verify
from fetch_data import TICKERS
from live_core import nyse_calendar
from safety import SafetyError, utc


def require(condition, detail):
    if not condition:
        raise SafetyError("FORWARD_REPLAY_MISMATCH: " + detail)


def close_enough(actual, expected):
    return math.isfinite(float(actual)) and math.isclose(float(actual), float(expected), rel_tol=1e-10, abs_tol=1e-9)


def selection(conn, source, cutoff, day, receipt_max):
    """Independently select by receipt order; no production as_of query."""
    chosen = {}
    for row in conn.execute("""SELECT e.*,r.id AS receipt,r.received_at,r.request_started_at,r.available_at
        FROM receipt r JOIN member m ON m.batch=r.batch JOIN edition e ON e.id=m.edition
        WHERE r.source=? AND e.source=? AND e.observation_date<=? AND r.id<=?
        ORDER BY r.received_at,r.id""", (source, source, day, receipt_max)):
        if utc(row["available_at"]) <= cutoff:
            chosen[row["symbol"],row["observation_date"]] = row
    return chosen


def check_inputs(encoded, rows, label):
    expected = {(row["id"],row["receipt"]) for row in rows}
    inputs = json.loads(encoded)
    require(all(isinstance(item,dict) for item in inputs), label+" missing exact receipt bindings")
    observed = [(item["edition"],item["receipt"]) for item in inputs]
    require(len(observed)==len(expected) and set(observed)==expected, label+" input receipt selection")


def target_weights(prices, rates, sessions):
    days = [str(d.date()) for d in sessions]
    require(len(days)>=200 and set(prices)=={(s,d) for s in TICKERS for d in days},
            "signal price history")
    macro = sorted((d,Q(str(r["value"]))) for (s,d),r in rates.items() if s=="T5YIE")
    macro_days = [d for d,_ in macro]
    require(bool(macro) and (sessions[-1]-pd.Timestamp(macro_days[-1])).days<=7,"macro freshness")
    def rate(day):
        i = bisect_right(macro_days,day)-1
        require(i>=0,"macro lookback")
        return macro[i][1]
    def price(symbol,day):
        return Q(str(prices[symbol,day]["value"]))
    growth = 200*price("SPY",days[-1]) > sum(price("SPY",d) for d in days[-200:])
    path = [Q(1)]
    for a,b in zip(days[-60:-1],days[-59:]):
        def gross(symbol):
            return price(symbol,b)/price(symbol,a)
        up = 3*gross("XLE")+gross("XLI")+gross("XLF")+gross("XLB")
        down = 2*(gross("XLU")+gross("XLV")+gross("XLP"))
        path.append(path[-1]*up/down)
    inflation = rate(days[-1])>2 and (rate(days[-1])>rate(days[-61]) or
                                      sum((2*i-59)*v for i,v in enumerate(path))>0)
    return {(True,True):{"XLE":Q(1)},(True,False):{"XLK":Q(1)},
            (False,True):{"XLU":Q(1)},(False,False):{"XLP":Q(1,2),"IEF":Q(1,2)}}[growth,inflation]


def yahoo_marks(conn, receipt, symbol):
    raw = conn.execute("""SELECT p.raw_payload FROM receipt r JOIN payload p
        ON p.hash=r.raw_payload_sha256 WHERE r.id=? AND r.source='yahoo' AND r.request_symbol=?""",
                       (receipt,symbol)).fetchone()
    require(raw is not None,"corporate action receipt")
    result, = json.loads(raw[0])["chart"]["result"]
    require(result["meta"]["symbol"]==symbol and result["meta"]["currency"]=="USD","corporate action instrument")
    marks = {}
    for ts,close,adj in zip(result["timestamp"],result["indicators"]["quote"][0]["close"],
                            result["indicators"]["adjclose"][0]["adjclose"],strict=True):
        day = str(pd.Timestamp(ts,unit="s",tz="UTC").tz_convert("America/New_York").date())
        require(day not in marks,"duplicate action mark")
        marks[day] = (close,adj)
    return marks,result.get("events",{})


def adjustment(conn, symbol, old, new, prior_day, day, units, recorded):
    """Derive action factor from two raw responses; compare every stored economic field."""
    old_marks,_ = yahoo_marks(conn,old["receipt"],symbol)
    marks,events = yahoo_marks(conn,new["receipt"],symbol)
    require(max(old_marks)==prior_day and max(marks)==day,"action terminal bars")
    oc,oa = map(lambda x:Q(str(x)),old_marks[prior_day])
    pc,pa = map(lambda x:Q(str(x)),marks[prior_day])
    tc,ta = map(lambda x:Q(str(x)),marks[day])
    split,dividend = Q(1),Q(0)
    actions = {}
    for kind,records in events.items():
        for key,event in records.items():
            event_day = str(pd.Timestamp(event["date"],unit="s",tz="UTC").tz_convert("America/New_York").date())
            if event_day != day:
                continue
            require(kind in {"splits","dividends"} and kind not in actions and key==str(event["date"]),"unsupported action")
            actions[kind] = event
            if kind=="splits":
                n,d = Q(str(event["numerator"])),Q(str(event["denominator"]))
                require(n>0 and d>0,"invalid split")
                split = n/d
            else:
                dividend=Q(str(event["amount"]))
                require(dividend>0,"invalid dividend")
    def vendor_equal(a,b):
        return a>0 and b>0 and abs(a-b)<=max(Q(1,100000),abs(b)*Q(1,1000000))
    require(bool(actions) and dividend<pc and all(vendor_equal(a,b) for a,b in
        ((oc,oa),(tc,ta),(oa,Q(str(old["value"]))),(ta,Q(str(new["value"]))),
         (oc/split,pc),(oc/split-dividend,pa))),"action price basis")
    revised = units*Q(str(old["value"]))/pa
    require(recorded is not None,"missing adjustment journal")
    require(recorded["previous_day"]==prior_day and recorded["old_receipt"]==old["receipt"]
            and recorded["receipt"]==new["receipt"],"adjustment receipt binding")
    require(all(close_enough(recorded[k],v) for k,v in
                (("old_adjusted",old["value"]),("new_previous_adjusted",pa),
                 ("old_units",units),("new_units",revised))),"adjustment economics")
    saved = json.loads(recorded["events"])
    require(len(saved)==len(actions) and {x["kind"]:x["event"] for x in saved}==actions,"adjustment events")
    return revised


def replay(conn, calendar=None):
    """Recompute stored results using a read-only connection and exact rational arithmetic."""
    require(conn.execute("PRAGMA application_id").fetchone()[0]==APP_ID,"archive identity")
    verify(conn)
    cal = calendar if calendar is not None else nyse_calendar()
    cuts = {}
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='forward_cut'").fetchone():
        cuts = {(r["day"],r["kind"]):r for r in conn.execute("SELECT * FROM forward_cut")}
    legacy = []
    def cut(day, kind, recorded, earliest):
        row = cuts.pop((day,kind),None)
        if row is None:
            legacy.append((day,kind))
            return recorded, conn.execute("SELECT coalesce(max(id),0) FROM receipt").fetchone()[0]
        selected = utc(row["selected_at"])
        require(earliest<=selected<=recorded and 0<row["receipt_max"]<=conn.execute("SELECT max(id) FROM receipt").fetchone()[0],
                day+" decision cut")
        return selected,row["receipt_max"]
    signals = {}
    for row in conn.execute("SELECT * FROM forward_signal ORDER BY day"):
        day,confirmed = row["day"],utc(row["confirmed"])
        close = cal.session_close(day)
        following = cal.next_session(day)
        require(following.month != pd.Timestamp(day).month and close+pd.Timedelta(minutes=15)<=confirmed<cal.session_open(following),
                day+" confirmation time")
        cutoff,receipt_max = cut(day,"SIGNAL",confirmed,close+pd.Timedelta(minutes=15))
        prices = selection(conn,row["price_source"],cutoff,day,receipt_max)
        rates = selection(conn,"fred",cutoff,day,receipt_max)
        require(all((s,day) in prices and utc(prices[s,day]["request_started_at"])>=close for s in TICKERS),
                day+" signal closing receipt")
        check_inputs(row["inputs"],[*prices.values(),*rates.values()],day+" signal")
        days = cal.sessions_in_range(min(d for _,d in prices),day)
        weights = target_weights(prices,rates,days)
        require({k:Q(str(v)) for k,v in json.loads(row["weights"]).items()}==weights,day+" signal weights")
        signals[day] = (row,weights)
    adjustment_table = conn.execute("SELECT 1 FROM sqlite_master WHERE name='forward_adjustment'").fetchone()
    adjustments = {(r["day"],r["symbol"]):r for r in conn.execute("SELECT * FROM forward_adjustment")} if adjustment_table else {}
    holdings, old_marks, previous_day, source = {},{},None,None
    valuations = 0
    executed = set()
    for row in conn.execute("SELECT * FROM forward_nav ORDER BY day"):
        day,recorded = row["day"],utc(row["recorded"])
        prior = str(cal.previous_session(day).date())
        close = cal.session_close(day)
        require(close<=recorded<=close+pd.Timedelta(hours=1),day+" valuation deadline")
        cutoff,receipt_max = cut(day,"NAV",recorded,close)
        selected = selection(conn,row["source"],cutoff,day,receipt_max)
        marks = {s:r for (s,d),r in selected.items() if d==day}
        require(set(marks)==set(TICKERS) and all(utc(r["request_started_at"])>=close for r in marks.values()),
                day+" closing marks")
        check_inputs(row["inputs"],marks.values(),day+" valuation")
        if previous_day is not None:
            require(previous_day==prior and source==row["source"],day+" valuation continuity")
            for symbol,units in list(holdings.items()):
                if not units:
                    continue
                prior_values = conn.execute("""SELECT e.value FROM receipt r JOIN member m ON m.batch=r.batch
                    JOIN edition e ON e.id=m.edition WHERE r.id=? AND e.source=r.source AND e.symbol=?
                    AND e.observation_date=?""",(marks[symbol]["receipt"],symbol,prior)).fetchall()
                require(len(prior_values)==1,day+" missing prior basis")
                if prior_values[0][0]!=old_marks[symbol]["value"]:
                    require(source=="yahoo",day+" unsupported price basis")
                    holdings[symbol] = adjustment(conn,symbol,old_marks[symbol],marks[symbol],prior,day,units,
                                                  adjustments.pop((day,symbol),None))
            equity = sum(q*Q(str(marks[s]["value"])) for s,q in holdings.items())
        else:
            require(prior in signals,day+" missing initial intent")
            equity = Q(1000)
        if prior in signals:
            intent,weights = signals[prior]
            require(intent["price_source"]==row["source"] and utc(intent["confirmed"])<cal.session_open(day),
                    day+" intent eligibility")
            gross = sum(abs(equity*weights.get(s,0)-holdings.get(s,0)*Q(str(marks[s]["value"]))) for s in marks)
            equity -= gross*Q(1,1000)
            holdings = {s:equity*w/Q(str(marks[s]["value"])) for s,w in weights.items()}
            executed.add(prior)
        stored = json.loads(row["holdings"])
        require(set(stored)==set(holdings) and all(close_enough(stored[s],q) for s,q in holdings.items()),day+" holdings")
        require(close_enough(row["equity"],equity),day+" equity")
        previous_day,old_marks,source = day,marks,row["source"]
        valuations += 1
    require(not adjustments,"unmatched adjustment journal")
    require(not cuts,"unmatched decision cut")
    missing = sorted(set(signals)-executed)
    require(all(previous_day is None or d>=previous_day for d in missing),"historical missing execution")
    return {"status":"PENDING" if missing or not valuations else ("LEGACY_CUT_UNVERIFIED" if legacy else "VERIFIED"), "signals":len(signals),
            "valuations":valuations,"pending_signals":missing,"legacy_cuts":legacy}
