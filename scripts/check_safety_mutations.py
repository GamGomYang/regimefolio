"""Small, reproducible mutation checks in disposable copies, never the workspace.

Run: .venv/bin/python scripts/check_safety_mutations.py
This checks ten named defenses, not whole-project mutation coverage.
"""
from mutation_runner import run

MUTATIONS = [
    ('stale-price-check', 'live_core.py', 'if not completed or last < completed[-1]:', 'if False:',
     'tests/test_safety_regressions.py::test_stale_price_and_macro_block'),
    ('duplicate-submit-check', 'broker/engine.py', "if row['state'] != 'PLANNED':", 'if False:',
     'tests/test_order_engine.py::test_lost_response_no_retry_even_after_restart'),
    ('manual-transaction', 'live_core.py', 'conn.execute("ROLLBACK TO SAVEPOINT manual_trade")',
     'pass',
     'tests/test_safety_regressions.py::test_rollback_visible_to_observer'),
    ('holdings-reconciliation', 'broker/engine.py', 'ok = actual == expected and expected_open == set(open_order_ids)',
     'ok = True and expected_open == set(open_order_ids)',
     'tests/test_order_engine.py::test_stop_and_mismatch_block_new_orders'),
    ('acceptance-is-not-fill', 'broker/engine.py', '            return self._positions(conn, account)',
     "            return {r['symbol']: Decimal(r['quantity']) for r in conn.execute('SELECT * FROM order_intents WHERE account=?',(account,))}",
     'tests/test_order_engine.py::test_normal_order_fill_duplicate_and_cash_separation'),
    ('write-never-retry', 'broker/toss.py', 'attempts = 3 if method == "GET" else 1', 'attempts = 3',
     'tests/test_execution_service.py::test_write_errors_never_retry[500]'),
    ('cancel-record-not-economic-fill', 'broker/ledger.py', "if item['role']=='OPERATION': continue", "if False: continue",
     'tests/test_execution_ledger.py::test_cancel_record_is_not_second_execution'),
    ('stream-readiness-gate', 'broker/execution.py', "if not stream or stream['state']!='READY': raise SafetyError('STREAM_NOT_READY')", "if False: raise SafetyError('STREAM_NOT_READY')",
     'tests/test_execution_service.py::test_ready_checks_stream'),
    ('cash-reconciliation', 'broker/ledger.py', "match=match and all(Decimal(expected[field][c])==Decimal(actual[c]) for c in ('USD','KRW'))", 'match=match and True',
     'tests/test_execution_ledger.py::test_buying_power_cannot_replace_cash_statement'),
    ('write-opt-in', 'broker/toss.py', 'self.allow_orders = allow_orders is True', 'self.allow_orders = True',
     'tests/test_toss_client.py::test_valid_payload_disabled_at_wire'),

]


if __name__ == '__main__':
    raise SystemExit(run(MUTATIONS))
