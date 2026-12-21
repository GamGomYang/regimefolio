"""Corporate-action price-basis protections."""
from mutation_runner import EXPECT, run

T = "tests/test_forward_actions.py::test_"
CASES = [
    ("unscaled-units", "forward_actions.py", "new_quantity = quantity * factor",
     "new_quantity = quantity", T+"verified_action_rebases_paper_units[50.0-50.0-55.0-events0-9.99]"),
    ("unexplained-dividend", "forward_actions.py",
     "or not _matches(new_adj, expected_close - dividend)", "",
     T+"unexplained_change_still_blocks[events1]"),
    ("rebase-deadline", "forward_shadow.py", "if recorded < now or recorded > close + pd.Timedelta(hours=1):",
     "if False:", T+"adjustment_rolls_back_if_valuation_deadline_passes"),
]
EXPECT.update({"unscaled-units":'json.loads(row["holdings"])'})
if __name__ == "__main__":
    raise SystemExit(run(CASES))
