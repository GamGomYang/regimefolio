"""Forward-only paper observations. All writes use the dedicated archive."""
import json

import pandas as pd

import live_core as live
from market_evidence import APP_ID, as_of, stamp, verify
from safety import SafetyError, utc
from forward_actions import rebase


def policy(mode, *, now, close, next_open, available, session_open, published=None, confirmed=None):
    if mode not in {"RESEARCH", "STRICT_SHADOW", "FORWARD_SHADOW"}:
        raise ValueError("INVALID_MODE")
    if mode == "RESEARCH":
        return False, False, False
    cut = close + pd.Timedelta(minutes=15)
    if available is None or available > now:
        return False, False, False
    if mode == "STRICT_SHADOW":
        if published is None or published > available:
            return False, False, False
        mark = close <= available <= cut and now >= close
        signal = cut <= now
    else:
        mark = close <= available <= now <= close + pd.Timedelta(hours=1)
        signal = cut <= now < next_open
    return signal, mark, mark and confirmed is not None and confirmed < session_open


def input_receipts(frame):
    return [{"edition": row.id, "receipt": int(row.receipt_id)}
            for row in frame.itertuples(index=False)]


def check_adjustment_basis(conn, previous, current, holdings):
    # Adjusted closes can be revised across downloads. A mark must use a
    # compatible basis with the prior mark before multiplying carried units.
    inputs = json.loads(previous["inputs"])
    receipts = {item["edition"]: item["receipt"] for item in inputs if isinstance(item, dict)}
    ids = [item["edition"] if isinstance(item, dict) else item for item in inputs]
    old_prices = {}
    old_receipts = {}
    for identifier in ids:
        row = conn.execute("SELECT symbol,value FROM edition WHERE id=? AND observation_date=? AND source=?",
                           (identifier, previous["day"], previous["source"])).fetchone()
        if row:
            old_prices[row["symbol"]] = row["value"]
            receipt = receipts.get(identifier)
            if receipt is not None and not conn.execute("""SELECT 1 FROM receipt r
                JOIN member m ON m.batch=r.batch WHERE r.id=? AND m.edition=?
                AND r.available_at<=?""", (receipt, identifier, previous["recorded"])).fetchone():
                raise SafetyError("FORWARD_ADJUSTMENT_REVIEW_REQUIRED")
            old_receipts[row["symbol"]] = receipt
    for symbol, quantity in holdings.items():
        if not quantity:
            continue
        receipt = int(current.loc[current.symbol == symbol, "receipt_id"].iloc[0])
        reference = conn.execute("""SELECT e.value FROM receipt r JOIN member m ON m.batch=r.batch
            JOIN edition e ON e.id=m.edition WHERE r.id=? AND e.source=r.source
            AND e.symbol=? AND e.observation_date=?""",(receipt,symbol,previous["day"])).fetchall()
        if len(reference) != 1 or old_prices.get(symbol) != reference[0][0]:
            if (previous["source"] != "yahoo" or len(reference) != 1
                    or symbol not in old_prices or old_receipts[symbol] is None):
                raise SafetyError("FORWARD_ADJUSTMENT_REVIEW_REQUIRED")
            mark = current.loc[current.symbol == symbol].iloc[0]
            holdings[symbol] = rebase(conn, symbol, previous["day"], mark.observation_date,
                                     old_receipts[symbol], receipt, old_prices[symbol],
                                     reference[0][0], mark.value, quantity)


def record_cut(conn, day, kind, now, receipt_max):
    conn.execute("""CREATE TABLE IF NOT EXISTS forward_cut(
        day TEXT NOT NULL,kind TEXT NOT NULL,selected_at TEXT NOT NULL,receipt_max INTEGER NOT NULL,
        PRIMARY KEY(day,kind))""")
    conn.execute("INSERT INTO forward_cut VALUES(?,?,?,?)",(day,kind,stamp(now),receipt_max))


def advance(conn, price_source="yahoo", *, clock=utc, calendar=None):
    if conn.execute("PRAGMA application_id").fetchone()[0] != APP_ID:
        raise ValueError("OBSERVATION_ARCHIVE_REQUIRED")
    calendar = calendar if calendar is not None else live.nyse_calendar()
    # Serialize the entire decision; read the clock only after acquiring the writer.
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        verify(conn)
        now = utc(clock())
        receipt_max = conn.execute("SELECT coalesce(max(id),0) FROM receipt").fetchone()[0]
        today = now.tz_convert("America/New_York").date()
        session = calendar.date_to_session(str(today), direction="previous")
        close = calendar.session_close(session)
        if now < close:
            session = calendar.previous_session(session)
            close = calendar.session_close(session)
        day = str(session.date())
        following = calendar.next_session(session)
        next_open = calendar.session_open(following)
        previous = conn.execute("SELECT * FROM forward_nav ORDER BY day DESC LIMIT 1").fetchone()
        latest_signal = conn.execute("SELECT * FROM forward_signal ORDER BY day DESC LIMIT 1").fetchone()
        if latest_signal and (previous is None or latest_signal["day"] >= previous["day"]):
            execution = calendar.next_session(latest_signal["day"])
            if now > calendar.session_close(execution) + pd.Timedelta(hours=1):
                raise SafetyError("FORWARD_EXECUTION_MISSED")
        prices = as_of(conn, price_source, now)
        prices = prices[prices.observation_date <= day]
        current = prices[prices.observation_date == day]
        if set(current.symbol) != set(live.TICKERS) or (current.request_started_at < stamp(close)).any():
            return "PRICE_EVIDENCE_PENDING"
        available = utc(current.available_at.max())
        prior_day = str(calendar.previous_session(session).date())
        prior = conn.execute("SELECT * FROM forward_signal WHERE day=?", (prior_day,)).fetchone()
        confirmed = utc(prior["confirmed"]) if prior else None
        signal, mark, fill = policy("FORWARD_SHADOW", now=now,close=close,next_open=next_open,
                                   available=available,session_open=calendar.session_open(session),confirmed=confirmed)
        if prior and (confirmed >= calendar.session_open(session) or prior["price_source"] != price_source):
            raise SafetyError("INELIGIBLE_FORWARD_INTENT")
        if previous and previous["source"] != price_source:
            raise SafetyError("FORWARD_SOURCE_CHANGED")
        result = "NO_ACTION"
        if mark and (fill or previous) and not (previous and previous["day"] >= day):
            quotes = current.set_index("symbol").value.to_dict()
            if previous and previous["day"] != prior_day:
                raise SafetyError("FORWARD_VALUATION_GAP")
            holdings = json.loads(previous["holdings"]) if previous else {}
            if previous:
                check_adjustment_basis(conn, previous, current, holdings)
            equity = sum(q*quotes[s] for s,q in holdings.items()) if previous else 1000.
            if fill:
                weights = json.loads(prior["weights"])
                turnover = sum(abs(weights.get(s,0)-holdings.get(s,0)*quotes[s]/equity) for s in quotes)
                equity *= 1 - turnover * .001
                holdings = {s:equity*w/quotes[s] for s,w in weights.items()}
            recorded = utc(clock())
            if recorded < now or recorded > close + pd.Timedelta(hours=1):
                raise SafetyError("FORWARD_MARK_DEADLINE")
            conn.execute("INSERT INTO forward_nav VALUES(?,?,?,?,?,?)",
                         (day,stamp(recorded),equity,json.dumps(holdings),price_source,json.dumps(input_receipts(current))))
            record_cut(conn, day, "NAV", now, receipt_max)
            result = "FORWARD_VALUATION"
        if not signal or following.month == session.month:
            return result
        if conn.execute("SELECT 1 FROM forward_signal WHERE day=?", (day,)).fetchone():
            return result
        panel = prices.pivot(index="observation_date", columns="symbol",values="value")
        panel.index = pd.to_datetime(panel.index)
        expected = calendar.sessions_in_range(panel.index[0], session)
        if len(expected) < 200 or not panel.index.equals(expected) or panel.isna().any().any():
            return "PRICE_HISTORY_PENDING"
        macro = as_of(conn, "fred", now)
        macro = macro[(macro.symbol == "T5YIE") & (macro.observation_date <= day)]
        if macro.empty or (session-pd.Timestamp(macro.observation_date.max())).days > 7:
            return "FRED_HISTORY_PENDING"
        rates = macro.set_index(pd.to_datetime(macro.observation_date)).value.reindex(panel.index,method="ffill")
        details = live.signal_details(panel,rates)
        if details.empty or details.index[-1] != session:
            return "FRED_HISTORY_PENDING"
        row = details.iloc[-1]
        weights = live.strategy.REGIME_POSITIONS[bool(row.growth_on),bool(row.inflation_on)]
        confirmed_at = utc(clock())
        if confirmed_at < now or confirmed_at >= next_open:
            raise SafetyError("FORWARD_SIGNAL_DEADLINE")
        conn.execute("INSERT INTO forward_signal VALUES(?,?,?,?,?)",
                     (day,stamp(confirmed_at),json.dumps(weights),price_source,json.dumps(input_receipts(prices) + input_receipts(macro))))
        record_cut(conn, day, "SIGNAL", now, receipt_max)
        return "FORWARD_SIGNAL"
