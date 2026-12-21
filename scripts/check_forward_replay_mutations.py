"""Independent replay must detect altered stored results."""
from mutation_runner import run

T = "tests/test_forward_replay.py::test_"
CASES = [
    ("replay-equity","forward_replay.py",
     'require(close_enough(row["equity"],equity),day+" equity")','pass',
     T+"replay_detects_corruption[forward_nav-UPDATE forward_nav SET equity=9999-equity]"),
    ("replay-signal","forward_replay.py",
     'require({k:Q(str(v)) for k,v in json.loads(row["weights"]).items()}==weights,day+" signal weights")','pass',
     T+'''replay_detects_corruption[forward_signal-UPDATE forward_signal SET weights='{"XLK":1}' -signal weights]'''),
    ("replay-receipt","forward_replay.py",
     'require(len(observed)==len(expected) and set(observed)==expected, label+" input receipt selection")','pass',
     T+"cli_replay_and_receipt_corruption"),
]
if __name__ == "__main__":
    raise SystemExit(run(CASES))
