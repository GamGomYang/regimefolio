"""Observe public data or advance an isolated paper portfolio once."""
import argparse
from contextlib import closing
from datetime import date
import json
from pathlib import Path

from market_evidence import archive, collect, verify
from forward_shadow import advance
from forward_replay import replay
from fetch_data import TICKERS
from live_core import nyse_calendar
from safety import utc


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["collect","verify","compare","report","forward","replay"])
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--source", choices=["yahoo","fred","fred-page","sharadar","mirror"], default="yahoo")
    parser.add_argument("--symbol", choices=TICKERS)
    parser.add_argument("--version")
    parser.add_argument("--day", type=date.fromisoformat)
    args = parser.parse_args()
    with closing(archive(args.db,create=args.action=="collect",readonly=args.action=="replay")) as conn:
        if args.action == "collect":
            symbols = TICKERS if args.source == "yahoo" and not args.symbol else [args.symbol or "SPY"]
            result = [collect(conn,args.source,s,args.version) for s in symbols]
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


if __name__ == "__main__":
    main()
