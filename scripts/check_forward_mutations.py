"""Targeted counterexamples for the offline completion gates."""
from mutation_runner import run, EXPECT

T = "tests/test_offline_completion.py::test_"
F = "tests/test_forward_evidence.py::test_"
CASES = [
    ("missing-scan","broker/execution.py","if not known_ids.issubset(ids):","if False:",T+"t10_known_order_omitted_in_both_passes"),
    ("late-forward-mark","forward_shadow.py","close + pd.Timedelta(hours=1)","close + pd.Timedelta(hours=2)",F+"policy_boundaries[3601-normal-2025-02-28T21:00Z-2025-03-03T14:30Z-FORWARD_SHADOW]"),
    ("durable-cut","market_evidence.py","source=? AND available_at<=?","source=? AND received_at<=?",F+"receipt_before_durable_storage_is_ineligible"),
    ("moving-scan","broker/execution.py","if sorted(map(canonical, before)) !=","if False and sorted(map(canonical, before)) !=",T+"t10_scan_changes_before_publish"),
    ("unknown-resend","broker/execution.py","if not proof:return op['state']","if not proof:\n                self.client.submit(json.loads(op['request']))\n                return op['state']",T+"t11_unknown_has_one_external_receipt[600]"),
    ("historical-cut","broker/ledger.py","if as_of is not None and utc(as_of) < self.now():","if False:",T+"t14_chain_historical_cash"),
    ("child-egress","tests/offline_child/sitecustomize.py","raise PermissionError(\"OFFLINE_NETWORK_DENIED\")","return",T+"t26_child_denies_external_resolution"),
    ("raw-integrity","market_evidence.py","if fingerprint(raw) != key:","if False:",F+"publication_is_not_inferred"),
    ("repeat-edition","vintages.py","if prior and prior[0] == value:","if False:",F+"content_receipts_and_revisions"),
]
EXPECT.update({"late-forward-mark":"assert result ==", "durable-cut":"assert as_of", "unknown-resend":"service.client.calls","historical-cut":"book[","child-egress":"child.returncode",
               "repeat-edition":"assert counts =="})
if __name__ == "__main__":
    raise SystemExit(run(CASES))
