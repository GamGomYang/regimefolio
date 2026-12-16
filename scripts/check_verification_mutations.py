"""Run targeted defense mutations in disposable copies; no live transport."""
from mutation_runner import run

CASES = [
    ('target-quantity', 'broker/target_guard.py', 'or abs(signed) > abs(delta)', 'or False', 'tests/test_target_guard.py::test_quantity_cap_independent_of_cash_limit'),
    ('target-direction', 'broker/target_guard.py', '(signed > 0) != (delta > 0)', 'False', 'tests/test_target_guard.py::test_reverse_with_sellable'),
    ('plan-freshness', 'broker/target_guard.py', "fresh(cut['snapshot_at'], now, 30)", 'pass', 'tests/test_target_guard.py::test_pending_buy_consumes_target_and_stale_blocks'),
    ('stream-fence', 'broker/ledger.py', "if admin or not owner or owner != row['generation'] or not 0 <= age < 90:", 'if False:', 'tests/test_verification_p0.py::test_t22_old_stream_owner_cannot_change_ledger'),
    ('recovery-owner', 'broker/execution.py', 'AND i.account=?', 'AND ? IS NOT NULL', 'tests/test_verification_p0.py::test_t21_foreign_operation_rejected_before_broker_query'),
    ('receipt-authenticity', 'broker/execution.py', "if not callable(verifier) or verifier(proof,op,self.account) is not True:", 'if False:', 'tests/test_verification_p0.py::test_t21_local_receipt_without_external_verifier_stays_unknown'),
    ('dispatch-single-use', 'broker/execution.py', "operation['state']!='SUBMITTING'", 'False', 'tests/test_verification_p0.py::test_t18_dispatch_right_cannot_be_consumed_twice'),
    ('scan-generation', 'broker/execution.py', "conn.execute('UPDATE broker_accounts SET reconciled=0 WHERE account=?',(self.account,))", 'pass', 'tests/test_verification_p0.py::test_t25_failed_power_scan_invalidates_previous_snapshot'),
    ('scan-epoch', 'broker/ledger.py', "if not epoch or epoch[0] != scan:", 'if False:', 'tests/test_verification_p0.py::test_t25_superseded_scan'),
    ('amount-regression', 'broker/ledger.py', 'and amount<old_amount', 'and False', 'tests/test_reference_model.py::test_amount_regression_with_progress'),
    ('fee-replay', 'broker/ledger.py', "('filledAmount','commission','tax')", "('filledAmount','tax')", 'tests/test_reference_model.py::test_replayed_fee_requires_dispute'),
    ('lease-expiry', 'broker/ledger.py', 'or not 0 <= age < 90', '', 'tests/test_verification_p0.py::test_t22_expired_without_successor'),
    ('guard-create', 'broker/execution.py', "signed = allowed_delta(cut,symbol,side=row['side'],quantity=remaining)", "signed = int(remaining) if kind == 'CREATE' else allowed_delta(cut,symbol,side=row['side'],quantity=remaining)", 'tests/test_verification_p0.py::test_t07_missing_valuation[CREATE]'),
    ('guard-modify', 'broker/execution.py', "signed = allowed_delta(cut,symbol,side=row['side'],quantity=remaining)", "signed = int(remaining) if kind == 'MODIFY' else allowed_delta(cut,symbol,side=row['side'],quantity=remaining)", 'tests/test_verification_p0.py::test_t07_missing_valuation[MODIFY]'),
    ('lease-at-commit', 'broker/ledger.py', '            yield conn\n            check()', '            yield conn', 'tests/test_verification_p0.py::test_t22_expiry_at_commit_rolls_back'),
]


if __name__ == '__main__':
    raise SystemExit(run(CASES))
