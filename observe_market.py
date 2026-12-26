"""Observe public data or advance an isolated paper portfolio once."""
import argparse
from contextlib import closing
from datetime import date
import json
from urllib.error import HTTPError
from pathlib import Path

import pandas as pd

from market_evidence import archive, as_of, collect, stamp, verify
from forward_shadow import advance
from forward_replay import replay
from fetch_data import TICKERS
from live_core import nyse_calendar
from safety import utc


def collect_batch(conn, source, symbols, version=None):
    outcomes = []
    for symbol in symbols:
        started = utc().isoformat()
        try:
            digest = collect(conn, source, symbol, version)
        except (OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
            reason = f"HTTP_{exc.code}" if isinstance(exc, HTTPError) else type(exc).__name__
            if source == "fred" and version == "table":
                reason = "TABLE_" + reason
            with conn:
                conn.execute("""CREATE TABLE IF NOT EXISTS collection_failure(
                    source TEXT, symbol TEXT, started TEXT, failed TEXT, reason TEXT)""")
                conn.execute("INSERT INTO collection_failure VALUES(?,?,?,?,?)",
                             (source, "T5YIE" if source.startswith("fred") else symbol,
                              started, utc().isoformat(), reason))
            outcomes.append({"symbol": symbol, "error": reason})
        else:
            outcomes.append({"symbol": symbol, "sha256": digest})
    return outcomes


def readiness(conn, day, source="yahoo", *, now=None):
    """Inspect only records available at the applicable session deadlines."""
    cal = nyse_calendar()
    session = pd.Timestamp(day)
    if not cal.is_session(session):
        return {"day": str(day), "status": "NON_SESSION"}
    now = utc(now)
    close = cal.session_close(session)
    following = cal.next_session(session)
    opening = cal.session_open(following)
    deadline = close + pd.Timedelta(hours=1)
    monthly = session.month != following.month
    verify(conn)
    prices = as_of(conn, source, min(now, opening - pd.Timedelta(nanoseconds=1)))
    prices = prices[prices.observation_date <= str(day)]
    current = prices[(prices.observation_date == str(day)) & (prices.request_started_at >= stamp(close))]
    missing = sorted(set(TICKERS) - set(current.symbol))
    history = prices.pivot(index="observation_date", columns="symbol", values="value")
    expected = cal.sessions_in_range(history.index[0], session) if len(history) else []
    history_ok = (len(expected) >= 200 and pd.to_datetime(history.index).equals(expected)
                  and set(history.columns) == set(TICKERS) and not history.isna().any().any())
    macro = as_of(conn, "fred", min(now, opening - pd.Timedelta(nanoseconds=1)))
    macro = macro[macro.observation_date <= str(day)]
    latest = None if macro.empty else macro.observation_date.max()
    lag = cal.session_offset(session, -60)
    prior = macro[macro.observation_date <= str(lag.date())]
    macro_ok = latest is not None and (session - pd.Timestamp(latest)).days <= 7 and not prior.empty
    signal = conn.execute("SELECT confirmed FROM forward_signal WHERE day=?", (str(day),)).fetchone()
    nav = conn.execute("SELECT recorded FROM forward_nav WHERE day=?", (str(day),)).fetchone()
    required = conn.execute("""SELECT 1 FROM forward_nav WHERE day<?
        UNION ALL SELECT 1 FROM forward_signal WHERE day=? LIMIT 1""",
        (str(day), str(cal.previous_session(session).date()))).fetchone()
    issues = []
    if now < close:
        issues.append("BEFORE_CLOSE")
    if missing:
        issues.append("PRICE_EVIDENCE_PENDING")
    if required and not nav and now > deadline:
        issues.append("VALUATION_MISSED")
    if monthly and not signal:
        if now >= opening:
            issues.append("SIGNAL_MISSED")
        elif now < close + pd.Timedelta(minutes=15):
            issues.append("SIGNAL_WINDOW_PENDING")
        if not history_ok:
            issues.append("PRICE_HISTORY_PENDING")
        if not macro_ok:
            issues.append("FRED_HISTORY_PENDING")
    failures = []
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='collection_failure'").fetchone():
        failures = [dict(r) for r in conn.execute("""SELECT source,
            CASE WHEN source IN ('fred','fred-page') THEN 'T5YIE' ELSE symbol END AS symbol,reason,failed
            FROM collection_failure WHERE julianday(started) BETWEEN julianday(?) AND julianday(?)
            ORDER BY rowid DESC LIMIT 20""", (stamp(close), stamp(min(opening, now))))]
    timely = as_of(conn, source, min(now, deadline))
    timely = timely[(timely.observation_date == str(day)) & (timely.request_started_at >= stamp(close))]
    return dict(day=str(day), status="CHECK_INPUTS" if issues else "INPUTS_AVAILABLE",
                missing_at_mark_cutoff=sorted(set(TICKERS) - set(timely.symbol)),
                issues=issues, missing=missing, history_sessions=len(history), history_ok=history_ok,
                fred_latest=latest, fred_lag=None if prior.empty else float(prior.value.iloc[-1]),
                close=stamp(close), next_open=stamp(opening), month_end=monthly,
                mark_seconds_left=(deadline-now).total_seconds(), signal=signal[0] if signal else None,
                valuation=nav[0] if nav else None, valuation_required=bool(required), failures=failures)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["collect","verify","compare","report","forward","replay","readiness"])
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--source", choices=["yahoo","fred","fred-page","sharadar","mirror"], default="yahoo")
    parser.add_argument("--symbol", choices=TICKERS)
    parser.add_argument("--version")
    parser.add_argument("--day", type=date.fromisoformat)
    args = parser.parse_args()
    with closing(archive(args.db,create=args.action=="collect",readonly=args.action not in ("collect","forward"))) as conn:
        if args.action == "readiness":
            if not args.day:
                parser.error("--day is required for readiness")
            conn.execute("BEGIN")
            print(json.dumps(readiness(conn, args.day, args.source), indent=2))
            return
        if args.action == "collect":
            symbols = TICKERS if args.source == "yahoo" and not args.symbol else [args.symbol or "SPY"]
            result = collect_batch(conn, args.source, symbols, args.version)
            if args.source == "fred" and not args.version and "error" in result[0]:
                fallback, = collect_batch(conn, "fred", symbols, "table")
                fallback["csv_error"] = result[0]["error"]
                result = [fallback]
        elif args.action == "forward":
            result = advance(conn,args.source)
        elif args.action == "replay":
            conn.execute("BEGIN")
            result = replay(conn)
        elif args.action == "verify":
            result = verify(conn)
        elif args.action == "compare":
            if not args.day:
                parser.error("--day is required for comparison")
            result = [dict(r) for r in conn.execute("""SELECT * FROM edition WHERE symbol=?
                    AND observation_date=? ORDER BY source,id""",(args.symbol or "SPY", str(args.day)))]
        else:
            if not args.day:
                parser.error("--day is required for a trading-day report")
            result = [dict(r) for r in conn.execute("""SELECT DISTINCT e.source,e.symbol,e.observation_date,
                e.source_version,e.source_published_at,e.evidence_type,e.value,r.*,
                (julianday(r.received_at)-julianday(r.request_started_at))*86400 AS request_seconds
                FROM edition e JOIN member m ON m.edition=e.id JOIN receipt r ON r.batch=m.batch
                WHERE e.observation_date=? ORDER BY r.id,e.symbol""",(str(args.day),))]
            calendar = nyse_calendar()
            close = calendar.session_close(str(args.day)) if calendar.is_session(str(args.day)) else None
            for item in result:
                item["received_seconds_after_close"] = ((utc(item["received_at"])-close).total_seconds()
                                                       if close is not None else None)
                item["storage_seconds"] = (utc(item["persisted_at"])-utc(item["received_at"])).total_seconds()
        print(json.dumps(result,indent=2))
        if args.action == "collect" and any("error" in item for item in result):
            raise SystemExit(1)


if __name__ == "__main__":
    main()
