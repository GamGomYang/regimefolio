"""Counterexamples selected during the independent follow-up."""
from mutation_runner import run

B = 'tests/test_phase_strategy.py::test_'
C = 'tests/test_phase_execution.py::test_'
CASES = [
    ('sma-tie','signal_math.py','values[-1]*200 > sum(values)','values[-1]*200 >= sum(values)', B+'t02_regimes'),
    ('slope-tie','signal_math.py','if not len(near):','if True:', B+'t03_equal_paths'),
    ('confirmation-cut','live_core.py','utc(row.confirmed_at) >= nyse_calendar().session_open(execution)','False', B+'t04_confirmation_after_open'),
    ('vintage-receipt','vintages.py','FROM market_vintages WHERE received_ns<=?','FROM market_vintages WHERE 0<=?', B+'t05_vintage'),
    ('drift-fee','live_core.py','value *= 1 - turnover * cost','value *= 1 - turnover * cost if not any(shares.values()) else 1', B+'t06_drift'),
    ('mutable-parent','broker/ledger.py',"baseline=self._fixed_cut(conn,account,item['order_id'])","baseline=json.loads(parent[0])", C+'t13_fixed_cut'),
    ('daily-history','broker/execution.py','if submitted+gross>','if gross>', C+'t19_daily_history'),
    ('prior-execution','broker/execution.py','if spent+gross*','if gross*', C+'t19_partial_limit'),
    ('correction-authority','broker/ledger.py','admin=permission','admin=False', C+'t13_plain_text_correction_is_not_authority'),
    ('expired-admin','broker/ledger.py','if not 0 < (utc(grant[-1])','if not 0 <= (utc(grant[-1])', C+'t22_admin_expiry'),
    ('restore-rollback','broker/witness.py','or expected != history','or False', C+'t24_old_backup'),
    ('backup-quarantine','broker/witness.py',"conn.execute('UPDATE recovery_epoch SET quarantine=1')","pass", C+'t24_backup_paths[engine]'),
    ('stale-epoch','broker/witness.py','epochs != [(local[0],)]','False', C+'t24_rotation_fences_original'),
]

if __name__ == '__main__':
    raise SystemExit(run(CASES))
