"""Independent replay rejects economic and provenance corruption."""
import json

import pandas as pd
import pytest

from forward_replay import replay
from forward_shadow import advance
from market_evidence import archive
from safety import SafetyError
from test_forward_actions import yahoo_replay
from test_forward_reaudit import replay as mirror_replay


def test_replay_actual_actions_and_readonly(yahoo_replay):
    conn, observe = yahoo_replay
    at = observe("2025-04-02", previous_adjusted=90., close=90.,
                 events={"dividends":{"amount":10}})
    advance(conn,clock=lambda:at)
    at = observe("2025-04-03",previous_close=90.,previous_adjusted=90.,close=99.)
    advance(conn,clock=lambda:at)
    path = conn.execute("PRAGMA database_list").fetchone()[2]
    from pathlib import Path
    before = Path(path).read_bytes()
    with archive(path,readonly=True) as reader:
        assert replay(reader)=={"status":"VERIFIED","signals":1,"valuations":3,
                                "pending_signals":[],"legacy_cuts":[]}
    assert Path(path).read_bytes()==before


@pytest.mark.parametrize("table,sql,reason",[
    ("forward_nav","UPDATE forward_nav SET equity=9999","equity"),
    ("forward_signal",'''UPDATE forward_signal SET weights='{"XLK":1}' ''',"signal weights"),
    ("forward_nav",'''UPDATE forward_nav SET holdings='{"XLP":5,"IEF":5}' ''',"holdings"),
    ("forward_cut","UPDATE forward_cut SET receipt_max=1","receipt"),
    ("forward_adjustment","UPDATE forward_adjustment SET new_units=5","adjustment economics"),
    ("forward_adjustment","DELETE FROM forward_adjustment","missing adjustment journal"),
    ("forward_nav","DELETE FROM forward_nav WHERE day='2025-04-01'","missing initial intent"),
])
def test_replay_detects_corruption(yahoo_replay,table,sql,reason):
    conn,observe = yahoo_replay
    at = observe("2025-04-02",previous_adjusted=90.,close=90.,events={"dividends":{"amount":10}})
    advance(conn,clock=lambda:at)
    assert replay(conn)["status"]=="VERIFIED"
    conn.execute(sql)
    with pytest.raises(SafetyError,match=reason):
        replay(conn)


def test_future_receipt_does_not_change_replay(mirror_replay):
    conn,observe = mirror_replay
    for day in ("2025-03-31","2025-04-01"):
        at = observe(day)
        advance(conn,"mirror",clock=lambda:at)
    baseline = replay(conn)
    # Same-clock later receipt: record high-water mark must exclude it.
    observe("2025-04-01",price=103.)
    assert replay(conn)==baseline
    conn.execute("DELETE FROM forward_cut")
    with pytest.raises(SafetyError,match="input receipt selection"):
        replay(conn)


def test_pending_and_legacy_are_explicit(mirror_replay):
    conn,observe = mirror_replay
    at=observe("2025-03-31")
    advance(conn,"mirror",clock=lambda:at)
    assert replay(conn)["status"]=="PENDING"
    at=observe("2025-04-01")
    advance(conn,"mirror",clock=lambda:at)
    conn.execute("DELETE FROM forward_cut")
    assert replay(conn)["status"]=="LEGACY_CUT_UNVERIFIED"


def test_cli_replay_and_receipt_corruption(mirror_replay,monkeypatch,capsys):
    from observe_market import main
    import sys
    conn,observe = mirror_replay
    for day in ("2025-03-31","2025-04-01"):
        at=observe(day)
        advance(conn,"mirror",clock=lambda:at)
    path=conn.execute("PRAGMA database_list").fetchone()[2]
    monkeypatch.setattr(sys,"argv",["observe_market","replay","--db",path])
    main()
    assert json.loads(capsys.readouterr().out)["status"]=="VERIFIED"
    row=conn.execute("SELECT inputs FROM forward_nav").fetchone()
    inputs=json.loads(row["inputs"])
    inputs[0]["receipt"]=999999
    conn.execute("UPDATE forward_nav SET inputs=?",(json.dumps(inputs),))
    with pytest.raises(SafetyError,match="input receipt selection"):
        replay(conn)
