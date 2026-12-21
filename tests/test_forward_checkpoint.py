"""Detached checkpoints detect coherent deletion and local record rewriting."""
import json

import pytest

from forward_checkpoint import publish, validate
from forward_shadow import advance
from forward_replay import replay
from test_forward_reaudit import replay as mirror_replay


def test_checkpoint_detects_consistent_deletion(mirror_replay,tmp_path):
    conn,observe=mirror_replay
    for day in ("2025-03-31","2025-04-01"):
        at=observe(day)
        advance(conn,"mirror",clock=lambda:at)
    path=tmp_path/"detached.json"
    root=publish(conn,path)["sha256"]
    assert validate(conn,path,root)["status"]=="CHECKPOINT_MATCH"
    conn.execute("DELETE FROM forward_nav")
    conn.execute("DELETE FROM forward_signal")
    conn.execute("DELETE FROM forward_cut")
    assert replay(conn)["status"]=="PENDING"
    with pytest.raises(ValueError,match="CHECKPOINT_HISTORY_MISMATCH"):
        validate(conn,path,root)


def test_checkpoint_accepts_append_and_rejects_receipt_rewrite(mirror_replay,tmp_path):
    conn,observe=mirror_replay
    at=observe("2025-03-31")
    advance(conn,"mirror",clock=lambda:at)
    path=tmp_path/"detached.json"
    root=publish(conn,path)["sha256"]
    at=observe("2025-04-01")
    advance(conn,"mirror",clock=lambda:at)
    assert validate(conn,path,root)["replay"]["status"]=="VERIFIED"
    original=path.read_bytes()
    with pytest.raises(FileExistsError):
        publish(conn,path)
    assert path.read_bytes()==original
    conn.execute("UPDATE receipt SET url='changed'")
    with pytest.raises(ValueError,match="CHECKPOINT_HISTORY_MISMATCH"):
        validate(conn,path,root)


def test_checkpoint_root_is_independently_required(mirror_replay,tmp_path):
    conn,observe=mirror_replay
    at=observe("2025-03-31")
    advance(conn,"mirror",clock=lambda:at)
    path=tmp_path/"detached.json"
    root=publish(conn,path)["sha256"]
    data=json.loads(path.read_bytes())
    data["tables"]["receipt"]["rows"]={}
    path.chmod(0o600)
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError,match="CHECKPOINT_ROOT_MISMATCH"):
        validate(conn,path,root)


def test_sequential_month_boundary_and_checkpoint_extension():
    from scripts.long_forward_replay import run
    result=run(25)
    assert result["sessions"]==25 and result["rebalances"]==2
    assert result["replay"]["valuations"]==25
    assert result["checkpoint_extension"]=="PASS"
