"""Checkpoint must detect a coherent database deletion, and a replaced root."""
from mutation_runner import run

T="tests/test_forward_checkpoint.py::test_"
CASES=[
    ("checkpoint-history","forward_checkpoint.py",
     'if Counter(prior["rows"])-Counter(current[table]["rows"]):','if False:',
     T+"checkpoint_detects_consistent_deletion"),
    ("checkpoint-root","forward_checkpoint.py",
     'if digest(raw)!=expected_hash:','if False:',
     T+"checkpoint_root_is_independently_required"),
]
if __name__=="__main__":
    raise SystemExit(run(CASES))
