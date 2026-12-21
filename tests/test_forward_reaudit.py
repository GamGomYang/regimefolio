"""Independent forward replay against known cash and price paths."""
import json

import pandas as pd
import pytest

from forward_shadow import advance
from market_evidence import archive, capture
from safety import SafetyError
import live_core as live


@pytest.fixture
def replay(tmp_path):
    conn = archive(tmp_path / "paper.db", create=True)
    cal = live.nyse_calendar()
    dates = cal.sessions_in_range("2024-04-01", "2025-04-04")

    def observe(day, *, prior_price=100., price=100., minutes=15):
        session = pd.Timestamp(day)
        at = cal.session_close(session) + pd.Timedelta(minutes=minutes)
        index = dates[dates <= session]
        panel = pd.DataFrame(100., index=index, columns=live.TICKERS)
        panel.loc[index[-2], "XLP"] = prior_price
        panel.loc[session, "XLP"] = price
        capture(conn, "mirror", "SPY", "fixture",
                panel.rename_axis("Date").to_csv().encode(), at, at,
                version=day, clock=lambda: at)
        macro = pd.Series(2., index=index, name="T5YIE")
        capture(conn, "fred", "SPY", "fixture",
                macro.rename_axis("observation_date").to_csv().encode(),
                at, at, clock=lambda: at)
        return at

    yield conn, observe
    conn.close()


def test_initial_missed_execution_is_reported(replay):
    conn, observe = replay
    at = observe("2025-03-31")
    assert advance(conn, "mirror", clock=lambda: at) == "FORWARD_SIGNAL"
    at = observe("2025-04-02")
    with pytest.raises(SafetyError, match="FORWARD_EXECUTION_MISSED"):
        advance(conn, "mirror", clock=lambda: at)
    assert conn.execute("SELECT count(*) FROM forward_nav").fetchone()[0] == 0


def test_revised_previous_close_blocks_mixed_adjustment_basis(replay):
    conn, observe = replay
    for day in ("2025-03-31", "2025-04-01"):
        at = observe(day)
        advance(conn, "mirror", clock=lambda: at)
    at = observe("2025-04-02", prior_price=90., price=90.)
    with pytest.raises(SafetyError, match="FORWARD_ADJUSTMENT_REVIEW_REQUIRED"):
        advance(conn, "mirror", clock=lambda: at)
    assert conn.execute("SELECT equity FROM forward_nav").fetchall()[0][0] == 999.


def test_forward_inputs_bind_exact_receipts(replay):
    conn, observe = replay
    at = observe("2025-03-31")
    advance(conn, "mirror", clock=lambda: at)
    before = conn.execute("SELECT inputs FROM forward_signal").fetchone()[0]
    inputs = json.loads(before)
    assert all(set(item) == {"edition", "receipt"} for item in inputs)
    assert len({item["receipt"] for item in inputs}) == 2
    for item in inputs:
        assert conn.execute("""SELECT 1 FROM receipt r JOIN member m ON m.batch=r.batch
            WHERE r.id=? AND m.edition=?""", (item["receipt"], item["edition"])).fetchone()
    observe("2025-04-01")
    assert conn.execute("SELECT inputs FROM forward_signal").fetchone()[0] == before


def test_continuous_valuation_uses_compatible_price_basis(replay):
    conn, observe = replay
    for day in ("2025-03-31", "2025-04-01"):
        at = observe(day)
        advance(conn, "mirror", clock=lambda: at)
    at = observe("2025-04-02", price=110.)
    assert advance(conn, "mirror", clock=lambda: at) == "FORWARD_VALUATION"
    row = conn.execute("SELECT * FROM forward_nav ORDER BY day DESC LIMIT 1").fetchone()
    assert row["equity"] == pytest.approx(4.995 * (110 + 100))
    assert json.loads(row["holdings"]) == {"XLP": 4.995, "IEF": 4.995}
    for item in json.loads(row["inputs"]):
        assert conn.execute("""SELECT 1 FROM receipt r JOIN member m ON m.batch=r.batch
            WHERE r.id=? AND m.edition=?""", (item["receipt"], item["edition"])).fetchone()
    assert advance(conn, "mirror", clock=lambda: at) == "NO_ACTION"
