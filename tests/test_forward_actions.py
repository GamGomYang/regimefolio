"""Independent replay of dividend- and split-adjusted paper units."""
import json

import pandas as pd
import pytest

from forward_shadow import advance
from market_evidence import archive, capture
from safety import SafetyError
import live_core as live


@pytest.fixture
def yahoo_replay(tmp_path):
    conn = archive(tmp_path / "actions.db", create=True)
    cal = live.nyse_calendar()
    dates = cal.sessions_in_range("2024-04-01", "2025-04-04")

    def observe(day, *, previous_close=100., previous_adjusted=100., close=100., events=None):
        session = pd.Timestamp(day)
        at = cal.session_close(session) + pd.Timedelta(minutes=15)
        index = dates[dates <= session]
        times = [int(pd.Timestamp(d).tz_localize("America/New_York").timestamp()) for d in index]
        for symbol in live.TICKERS:
            raw_close = [100.] * len(index)
            adjusted = raw_close.copy()
            actions = {}
            if symbol == "XLP":
                raw_close[-2:] = [previous_close, close]
                adjusted[-2:] = [previous_adjusted, close]
                actions = {kind: {str(times[-1]): {"date": times[-1], **event}}
                           for kind, event in (events or {}).items()}
            result = {"meta": {"symbol": symbol, "currency": "USD"}, "timestamp": times,
                      "indicators": {"quote": [{"close": raw_close}],
                                     "adjclose": [{"adjclose": adjusted}]}, "events": actions}
            capture(conn, "yahoo", symbol, "fixture", json.dumps({"chart": {"result": [result]}}).encode(),
                    at, at, clock=lambda: at)
        macro = pd.Series(2., index=index, name="T5YIE")
        capture(conn, "fred", "SPY", "fixture", macro.rename_axis("observation_date").to_csv().encode(),
                at, at, clock=lambda: at)
        return at

    for day in ("2025-03-31", "2025-04-01"):
        at = observe(day)
        advance(conn, clock=lambda: at)
    yield conn, observe
    conn.close()


@pytest.mark.parametrize("previous_close,previous_adjusted,close,events,expected_units", [
    (50., 50., 55., {"splits": {"numerator": 2, "denominator": 1}}, 9.99),
    (100., 90., 90., {"dividends": {"amount": 10}}, 5.55),
    (50., 45., 45., {"splits": {"numerator": 2, "denominator": 1},
                     "dividends": {"amount": 5}}, 11.1),
    (200., 200., 220., {"splits": {"numerator": 1, "denominator": 2}}, 2.4975),
])
def test_verified_action_rebases_paper_units(yahoo_replay, previous_close, previous_adjusted, close, events, expected_units):
    conn, observe = yahoo_replay
    before = tuple(conn.execute("SELECT * FROM forward_nav").fetchone())
    at = observe("2025-04-02", previous_close=previous_close, previous_adjusted=previous_adjusted,
                 close=close, events=events)
    assert advance(conn, clock=lambda: at) == "FORWARD_VALUATION"
    row = conn.execute("SELECT * FROM forward_nav ORDER BY day DESC LIMIT 1").fetchone()
    assert json.loads(row["holdings"])["XLP"] == pytest.approx(expected_units)
    assert row["equity"] == pytest.approx(499.5 + expected_units * close)
    assert tuple(conn.execute("SELECT * FROM forward_nav ORDER BY day LIMIT 1").fetchone()) == before
    evidence = conn.execute("SELECT * FROM forward_adjustment WHERE day='2025-04-02'").fetchone()
    assert evidence["symbol"] == "XLP"
    assert evidence["old_adjusted"] == 100 and evidence["new_previous_adjusted"] == previous_adjusted
    assert advance(conn, clock=lambda: at) == "NO_ACTION"
    assert conn.execute("SELECT count(*) FROM forward_adjustment").fetchone()[0] == 1


@pytest.mark.parametrize("events", [{}, {"dividends": {"amount": 5}},
                                    {"splits": {"numerator": 2, "denominator": 0}},
                                    {"capitalGains": {"amount": 10}},
                                    {"dividends": {"amount": 10, "date": 1743465600}}])
def test_unexplained_change_still_blocks(yahoo_replay, events):
    conn, observe = yahoo_replay
    at = observe("2025-04-02", previous_adjusted=90., close=90., events=events)
    with pytest.raises(SafetyError, match="FORWARD_ADJUSTMENT_REVIEW_REQUIRED"):
        advance(conn, clock=lambda: at)
    assert conn.execute("SELECT count(*) FROM forward_nav").fetchone()[0] == 1



def test_dividend_rebase_carries_into_next_session_without_double_count(yahoo_replay):
    conn, observe = yahoo_replay
    at = observe("2025-04-02", previous_adjusted=90., close=90.,
                 events={"dividends": {"amount": 10}})
    advance(conn, clock=lambda: at)
    at = observe("2025-04-03", previous_close=90., previous_adjusted=90., close=99.)
    assert advance(conn, clock=lambda: at) == "FORWARD_VALUATION"
    row = conn.execute("SELECT * FROM forward_nav ORDER BY day DESC LIMIT 1").fetchone()
    assert row["equity"] == pytest.approx(499.5 + 5.55 * 99.)
    assert json.loads(row["holdings"])["XLP"] == pytest.approx(5.55)
    assert conn.execute("SELECT count(*) FROM forward_adjustment").fetchone()[0] == 1


def test_unbound_old_receipt_is_rejected(yahoo_replay):
    conn, observe = yahoo_replay
    at = observe("2025-04-02", previous_adjusted=90., close=90.,
                 events={"dividends": {"amount": 10}})
    row = conn.execute("SELECT * FROM forward_nav").fetchone()
    inputs = json.loads(row["inputs"])
    inputs[0]["receipt"] = conn.execute("SELECT max(id) FROM receipt").fetchone()[0]
    conn.execute("UPDATE forward_nav SET inputs=?", (json.dumps(inputs),))
    conn.commit()
    with pytest.raises(SafetyError, match="FORWARD_ADJUSTMENT_REVIEW_REQUIRED"):
        advance(conn, clock=lambda: at)
    assert conn.execute("SELECT count(*) FROM forward_nav").fetchone()[0] == 1


def test_adjustment_rolls_back_if_valuation_deadline_passes(yahoo_replay):
    conn, observe = yahoo_replay
    at = observe("2025-04-02", previous_adjusted=90., close=90.,
                 events={"dividends": {"amount": 10}})
    times = iter([at, at + pd.Timedelta(hours=1)])
    with pytest.raises(SafetyError, match="FORWARD_MARK_DEADLINE"):
        advance(conn, clock=lambda: next(times))
    assert conn.execute("SELECT count(*) FROM forward_nav").fetchone()[0] == 1
    table = conn.execute("SELECT 1 FROM sqlite_master WHERE name='forward_adjustment'").fetchone()
    assert table is None or conn.execute("SELECT count(*) FROM forward_adjustment").fetchone()[0] == 0
    assert advance(conn, clock=lambda: at) == "FORWARD_VALUATION"
