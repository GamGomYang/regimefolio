"""Verify that each new replay fails if its specific protection is removed."""
from mutation_runner import EXPECT, run

T = "tests/test_forward_reaudit.py::test_"
CASES = [
    ("missed-first-fill", "forward_shadow.py",
     'if now > calendar.session_close(execution) + pd.Timedelta(hours=1):',
     'if False:', T+"initial_missed_execution_is_reported"),
    ("mixed-adjustments", "forward_shadow.py",
     'if len(reference) != 1 or old_prices.get(symbol) != reference[0][0]:',
     'if False:', T+"revised_previous_close_blocks_mixed_adjustment_basis"),
    ("missing-receipt-binding", "forward_shadow.py",
     'json.dumps(input_receipts(prices) + input_receipts(macro))',
     'json.dumps([*prices.id,*macro.id])', T+"forward_inputs_bind_exact_receipts"),
]
EXPECT.update({"missing-receipt-binding":"assert all(set(item)"})

if __name__ == "__main__":
    raise SystemExit(run(CASES))
