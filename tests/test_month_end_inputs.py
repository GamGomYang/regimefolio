import json
import sqlite3

import pandas as pd
import pytest

import daily_job
import live_core as live
import vintages
from safety import SafetyError
from test_live_blackbox import seed_market


@pytest.mark.parametrize("missing", ["old", "current", "lag"])
def test_fred_decision_uses_exact_source_days(tmp_path, missing):
    db = tmp_path / "inputs.db"
    sessions = seed_market(db)
    with sqlite3.connect(db) as conn:
        live.initialize(conn)
        # Forward-fill a non-reporting day at the 60-session boundary.
        for table in ("fred_series", "market_vintages"):
            where = "date=?" if table == "fred_series" else "kind='fred' AND day=?"
            conn.execute(f"DELETE FROM {table} WHERE {where}", (str(sessions[-61].date()),))
        day = {"old": sessions[0], "current": sessions[-1], "lag": sessions[-62]}[missing]
        # The equal-valued neighbour must not stand in for a missing source day.
        conn.execute("UPDATE fred_series SET value=(SELECT value FROM fred_series WHERE date<? ORDER BY date DESC LIMIT 1) WHERE date=? AND date>(SELECT min(date) FROM fred_series)",
                     (str(day.date()), str(day.date())))
        conn.execute("DELETE FROM market_vintages WHERE kind='fred' AND day=?", (str(day.date()),))
        if missing == "old":
            assert live.freeze_signals(conn, now="2025-03-31T21:00Z") == 1
            window = conn.execute("SELECT price_sessions,fred_current_day,fred_lag_day FROM signal_input_windows").fetchone()
            assert window == (len(sessions), str(sessions[-1].date()), str(sessions[-62].date()))
            restored = conn.execute("SELECT date,series_id,value FROM fred_series ORDER BY date LIMIT 1").fetchone()
            vintages.record(conn, "fred", [restored], "2025-03-31T21:01Z", "2025-03-31T21:02Z")
            assert live.freeze_signals(conn, now="2025-03-31T21:03Z") == 0
            assert not conn.execute("SELECT 1 FROM signal_revisions").fetchone()
        else:
            with pytest.raises(SafetyError, match="SOURCE_AVAILABILITY_MISMATCH"):
                live.freeze_signals(conn, now="2025-03-31T21:00Z")
            assert not conn.execute("SELECT 1 FROM live_signal_snapshots").fetchone()


@pytest.mark.parametrize("delay", ["none", "fred", "price", "mark"])
def test_month_end_to_next_close(tmp_path, delay):
    db = tmp_path / "replay.db"
    seed_market(db)
    decision, execution = "2025-02-28", "2025-03-03"
    with sqlite3.connect(db) as conn:
        live.initialize(conn)
        live.set_setting(conn, "live_start_date", decision)
        for table in ("prices", "fred_series"):
            conn.execute(f"CREATE TABLE next_{table} AS SELECT * FROM {table} WHERE date=?", (execution,))
            conn.execute(f"DELETE FROM {table} WHERE date>?", (decision,))
        if delay in ("fred", "price"):
            symbol = "T5YIE" if delay == "fred" else "SPY"
            conn.execute("UPDATE market_vintages SET received_ns=? WHERE day=? AND symbol=?",
                         (pd.Timestamp(execution+"T15:00Z").value,decision,symbol))
        if delay == "none":
            # The revised February price becomes available only after the March open.
            revised = conn.execute("SELECT close+1 FROM prices WHERE ticker='SPY' AND date=?", (decision,)).fetchone()[0]
            at = execution+"T20:00Z"
            vintages.record(conn, "adjusted_close", [(decision, "SPY", revised)], at, at)
        if delay == "mark":
            conn.execute("UPDATE market_vintages SET received_ns=? WHERE day=? AND symbol='SPY'",
                         (pd.Timestamp(execution+"T21:16Z").value,execution))
    if delay in ("fred", "price"):
        with pytest.raises(SafetyError, match="SOURCE_AVAILABILITY_MISMATCH"):
            daily_job.run(db, skip_fetch=True, now=decision+"T22:00Z")
        daily_job.run(db, skip_fetch=True, now=execution+"T15:01Z")
    else:
        daily_job.run(db, skip_fetch=True, now=decision+"T22:00Z")
    with sqlite3.connect(db) as conn:
        snapshots = conn.execute("SELECT * FROM live_signal_snapshots").fetchall()
        assert len(snapshots) == 1
        for table in ("prices", "fred_series"):
            conn.execute(f"INSERT INTO {table} SELECT * FROM next_{table}")
        if delay == "none":
            conn.execute("UPDATE prices SET close=? WHERE ticker='SPY' AND date=?", (revised,decision))
    if delay == "mark":
        with pytest.raises(SafetyError, match="SHADOW_MARK_UNAVAILABLE"):
            daily_job.run(db, skip_fetch=True, now=execution+"T22:00Z")
    else:
        daily_job.run(db, skip_fetch=True, now=execution+"T22:00Z")
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT * FROM live_signal_snapshots WHERE signal_date=?", (decision,)).fetchall() == snapshots
        rows = conn.execute("SELECT equity,positions FROM live_daily_nav WHERE portfolio='shadow'").fetchall()
        if delay != "none":
            assert rows == []
            category, message = conn.execute("SELECT category,message FROM live_data_issues ORDER BY issue_id LIMIT 1").fetchone()
            assert category == ("SHADOW_MARK_UNAVAILABLE" if delay == "mark" else "SOURCE_AVAILABILITY_MISMATCH")
            assert ("T5YIE" if delay == "fred" else "SPY") in message and "cutoff" in message
            return
        assert conn.execute("SELECT 1 FROM signal_revisions WHERE signal_date=?", (decision,)).fetchone()
        assert len(rows) == 1
        nav, holdings = rows[0]
        weights = json.loads(conn.execute("SELECT target_weights FROM live_signal_snapshots WHERE signal_date=?", (decision,)).fetchone()[0])
        assert nav == pytest.approx(1000 - 1000 * .001)
        prices = dict(conn.execute("SELECT ticker,close FROM prices WHERE date=?", (execution,)))
        for ticker, shares in json.loads(holdings).items():
            assert shares == pytest.approx(999 * weights.get(ticker, 0) / prices[ticker])


@pytest.mark.parametrize("move", [0, 1e-10, 1])
def test_price_prefix_preserves_decision_but_can_rescale_slope(move):
    days = pd.bdate_range("2024-01-02", periods=250)
    prices = pd.DataFrame(100., index=days, columns=live.TICKERS)
    prices.loc[days[:20], "XLE"] = 50.
    prices.loc[days[-1], "XLE"] += move
    macro = pd.Series(2.1, index=days)
    full = live.signal_details(prices, macro).iloc[-1]
    short = live.signal_details(prices.tail(200), macro.tail(200)).iloc[-1]
    assert bool(full.growth_on) == bool(short.growth_on)
    assert bool(full.inflation_on) == bool(short.inflation_on) == (move > 0)
    if move == 1:
        assert full.asset_slope != pytest.approx(short.asset_slope)
