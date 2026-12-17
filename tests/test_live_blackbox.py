import json
import sqlite3

import numpy as np
import pandas as pd

import daily_job
import live_core


def seed_market(db_path):
    cal = live_core.nyse_calendar()
    sessions = cal.sessions_in_range("2023-01-03", "2025-03-31").tz_localize(None)
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE prices(date TEXT NOT NULL,ticker TEXT NOT NULL,close REAL NOT NULL,
                            PRIMARY KEY(date,ticker));
        CREATE TABLE fred_series(date TEXT NOT NULL,series_id TEXT NOT NULL,value REAL NOT NULL,
                                 PRIMARY KEY(date,series_id));
        """
    )
    rows = []
    for j, ticker in enumerate(live_core.TICKERS):
        values = 80 + j * 3 + np.arange(len(sessions)) * (0.04 + j * 0.002)
        rows.extend((d.strftime("%Y-%m-%d"), ticker, float(v)) for d, v in zip(sessions, values))
    conn.executemany("INSERT INTO prices VALUES(?,?,?)", rows)
    fred = 2.15 + np.arange(len(sessions)) * 0.0005
    conn.executemany(
        "INSERT INTO fred_series VALUES(?,'T5YIE',?)",
        [(d.strftime("%Y-%m-%d"), float(v)) for d, v in zip(sessions, fred)],
    )
    # Synthetic provider timestamps, explicitly known in the fixture.
    import vintages
    for kind,table in [('adjusted_close','prices'),('fred','fred_series')]:
        times = {}
        for item in conn.execute('SELECT * FROM '+table):
            times.setdefault(item[0],[]).append(item)
        for day,values in times.items():
            at = cal.session_close(day)
            vintages.record(conn,kind,values,at,at)
    conn.commit()
    conn.close()
    return sessions


def test_end_to_end_live_job_is_idempotent(tmp_path):
    db = tmp_path / "blackbox.db"
    sessions = seed_market(db)
    conn = live_core.connect(db)
    live_core.initialize(conn)
    live_core.set_setting(conn, "live_start_date", "2024-10-01")
    live_core.set_setting(conn, "initial_capital", "1000")
    # Replay each historical close at its own cut before today's job.
    for day in ('2024-10-31','2024-11-29','2024-12-31','2025-01-31','2025-02-28'):
        for table in ('prices','fred_series'):
            conn.execute(f'CREATE TEMP TABLE later_{table} AS SELECT * FROM {table} WHERE date>?',(day,))
            conn.execute(f'DELETE FROM {table} WHERE date>?',(day,))
        live_core.freeze_signals(conn,now=day+'T22:00Z')
        for table in ('prices','fred_series'):
            conn.execute(f'INSERT INTO {table} SELECT * FROM later_{table}')
            conn.execute(f'DROP TABLE later_{table}')
    conn.commit()
    conn.close()

    assert daily_job.run(db, skip_fetch=True, now="2025-03-31T21:00:00Z") == 0
    conn = live_core.connect(db)
    signal_count = conn.execute("SELECT count(*) FROM live_signal_snapshots").fetchone()[0]
    month_end_count = conn.execute(
        "SELECT count(*) FROM live_signal_snapshots WHERE is_month_end=1"
    ).fetchone()[0]
    portfolios = {r[0] for r in conn.execute("SELECT DISTINCT portfolio FROM live_daily_nav")}
    assert signal_count > 0
    assert month_end_count >= 5
    assert portfolios == {"shadow", "spy"}
    assert conn.execute("SELECT status FROM live_runs ORDER BY run_id DESC").fetchone()[0] == "SUCCESS"

    assert daily_job.run(db, skip_fetch=True, now="2025-03-31T21:00:00Z") == 0
    assert conn.execute("SELECT count(*) FROM live_signal_snapshots").fetchone()[0] == signal_count

    signal_date, weights_json = conn.execute(
        "SELECT signal_date,target_weights FROM live_signal_snapshots WHERE is_month_end=1 ORDER BY signal_date LIMIT 1"
    ).fetchone()
    execution = live_core.next_session(signal_date)
    target = json.loads(weights_json)
    ticker = next(iter(target))
    price = conn.execute(
        "SELECT close FROM prices WHERE date=? AND ticker=?", (execution.strftime("%Y-%m-%d"), ticker)
    ).fetchone()[0]
    live_core.add_trade(conn, execution.date(), ticker, "BUY", 900 / price, price, signal_date=signal_date)
    live_core.rebuild_live_nav(conn)
    live_rows = conn.execute("SELECT count(*) FROM live_daily_nav WHERE portfolio='live'").fetchone()[0]
    assert live_rows > 0
    first_equity, first_cash = conn.execute(
        "SELECT equity,cash FROM live_daily_nav WHERE portfolio='live' ORDER BY date LIMIT 1"
    ).fetchone()
    assert abs(first_equity - 1000) < 1e-6
    assert abs(first_cash - 100) < 1e-6
    conn.close()


def test_market_validation_blocks_missing_latest_ticker(tmp_path):
    db = tmp_path / "bad.db"
    sessions = seed_market(db)
    conn = sqlite3.connect(db)
    conn.execute("DELETE FROM prices WHERE date=? AND ticker='XLV'", (sessions[-1].strftime("%Y-%m-%d"),))
    conn.commit()
    conn.close()
    try:
        daily_job.run(db, skip_fetch=True, now="2025-03-31T21:00:00Z")
        assert False, "job should fail on an incomplete latest day"
    except RuntimeError as exc:
        assert "Missing latest prices" in str(exc)
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT status FROM live_runs ORDER BY run_id DESC").fetchone()[0] == "FAILED"
    conn.close()


def test_daily_fetch_holds_unpublished_market_and_reports_reason(tmp_path, monkeypatch):
    import io

    import fetch_data
    import pytest
    import vintages
    from safety import SafetyError

    db = tmp_path / "new-market.db"
    dates = live_core.nyse_calendar().sessions_in_range("2024-01-02", "2025-03-31")
    dates = pd.DatetimeIndex(dates, name="Date")
    closes = pd.DataFrame(100., index=dates, columns=fetch_data.TICKERS)
    fred = pd.Series(2., index=dates)
    yahoo = closes.copy()
    yahoo.columns = pd.MultiIndex.from_product([closes.columns, ["Close"]])
    csv = fred.rename("T5YIE").rename_axis("observation_date").to_csv().encode()
    monkeypatch.setattr(fetch_data.yf, "download", lambda *args, **kwargs: yahoo)
    monkeypatch.setattr(fetch_data, "urlopen", lambda *args, **kwargs: io.BytesIO(csv))
    real_utc = vintages.utc
    monkeypatch.setattr(vintages, "utc", lambda value=None: real_utc(
        "2025-03-31T20:10Z" if value is None else value
    ))
    decision = "2025-03-31T21:00Z"

    with pytest.raises(SafetyError, match="SOURCE_AVAILABILITY_REQUIRED"):
        daily_job.run(db, now=decision)
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT count(*) FROM prices").fetchone()[0] == closes.size
        assert conn.execute("SELECT count(*) FROM live_signal_snapshots").fetchone()[0] == 0
        assert conn.execute("SELECT category FROM live_data_issues").fetchone()[0] == "SOURCE_AVAILABILITY_REQUIRED"
        # Replay the same provider-shaped data with explicit synthetic edition times.
        times = dict(published_at="2025-03-31T20:05Z", received_at="2025-03-31T20:10Z")
        fetch_data.upsert_prices(conn, closes, **times)
        fetch_data.upsert_fred_series(conn, fetch_data.FRED_SERIES, fred, **times)

    assert daily_job.run(db, now=decision) == 0
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT signal_date,is_month_end FROM live_signal_snapshots").fetchall() == [("2025-03-31", 1)]
