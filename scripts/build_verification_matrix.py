"""Join the audit manifest to recorded offline test coverage; no gate promotion."""
import argparse
import sys
import subprocess
import hashlib
import json
from collections import Counter
from xml.etree import ElementTree
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from verification_identity import identity
audit = json.loads((ROOT/'docs/verification/test-matrix.json').read_text())
nodes = {
    'T01':['tests/test_execution_crash_concurrency.py::test_100_rounds_four_processes_no_duplicate_orders'],
    'T07':['tests/test_target_guard.py::test_exact_target_and_excess_or_reverse','tests/test_target_guard.py::test_quantity_cap_independent_of_cash_limit'],
    'T09':['tests/test_verification_p0.py::test_t09_missing_observation_time_is_rejected'],
    'T13':['tests/test_verification_p0.py::test_t13_old_rest_digest_after_progress_blocks','tests/test_reference_model.py::test_seeded_cumulative_book_vs_independent_fraction_model'],
    'T16':['tests/test_verification_transactions.py::test_t16_short_page_with_next_cursor_and_cash_direction'],
    'T18':['tests/test_verification_p0.py::test_t18_halt_before_dispatch_sends_nothing','tests/test_verification_p0.py::test_t18_dispatch_right_cannot_be_consumed_twice'],
    'T21':['tests/test_verification_p0.py::test_t21_foreign_operation_rejected_before_broker_query','tests/test_verification_p0.py::test_t21_local_receipt_without_external_verifier_stays_unknown'],
    'T22':['tests/test_verification_p0.py::test_t22_old_stream_owner_cannot_change_ledger'],
    'T23':['tests/test_execution_crash_concurrency.py::test_restart_at_durable_boundaries['+stage+']'
           for stage in ('before_dispatch','before_send','after_remote','after_ack')],
    'T25':['tests/test_verification_p0.py::test_t25_failed_power_scan_invalidates_previous_snapshot'],
}
def add(key,module,*tests):
    nodes.setdefault(key,[]).extend('tests/test_'+module+'.py::test_'+t for t in tests)


add('T07','live_preflight','portfolio_prices_required_and_sealed')
add('T22','live_preflight','cli_stream_reconciles_with_its_own_lease')
add('T16','live_preflight','transaction_pages_are_account_scoped')
add('T04','live_preflight','readiness_without_receipts')
add('T05','live_preflight','truncated_fred_table_rejected')
add('T07','live_preflight','rotation_requires_selling_before_buying')
add('T15','live_preflight','saved_balance_and_two_asset_rehearsal')
add('T24','live_preflight','independent_anchor_rejects_joint_rollback')
add('T07','verification_p0','t07_missing_valuation[CREATE]','t07_missing_valuation[MODIFY]')
add('T09','toss_client',*[f'quote_field_rejection[change{i}]' for i in range(3)])
add('T13','reference_model','amount_regression_with_progress','replayed_fee_requires_dispute','independent_two_orders_settlement_fx')
add('T17','target_guard','exact_floor_and_tick','reserved_limit_and_unsettled','reverse_with_sellable')
add('T18','verification_p0','t18_old_plan_after_rescan','t18_revised_plan')
add('T19','verification_p0','t19_changed_epoch_aborts')
add('T20','verification_p0','t20_abort_cancel_is_not_unknown')
add('T21','verification_p0','t21_unauthenticated_mode_cannot_recover')
add('T22','verification_p0','t22_expiry_at_commit_rolls_back','t22_admin_during_stream_rejected','t22_expired_without_successor')
add('T25','verification_p0','t25_superseded_scan','t25_fill_before_publish','t25_watermark_change')

add('T02','phase_strategy','t02_inputs','t02_regimes')
add('T03','phase_strategy','t03_equal_paths','t03_scale_prefix_momentum')
add('T04','phase_strategy','t04_calendar','t04_late')
add('T05','phase_strategy','t05_vintage','t05_no_time')
add('T06','phase_strategy','t06_drift')

add('T04','phase_strategy','t04_confirmation_after_open')
add('T13','phase_execution','t13_plain_text_correction_is_not_authority','t13_fixed_cut',*[f't13_transitions[path{i}]' for i in range(5)])
add('T19','phase_execution','t19_daily_history','t19_partial_limit','t19_late_fill')
add('T22','phase_execution','t22_unprivileged_admin','t22_admin_expiry',
    *[f't22_replaced_writer[{k}]' for k in ('bind','observe','ingest','ack','recover','scan')])
add('T24','phase_execution','t24_backup_paths[engine]','t24_backup_paths[daily]','t24_old_backup','t24_rotation_fences_original')

add('T10','offline_completion','t10_scan_changes_before_publish','t10_known_order_omitted_in_both_passes')
add('T10','toss_client','pagination_deduplicates_overlap_and_sends_account','pagination_cycle_rejected')
add('T11','offline_completion',*[f't11_unknown_has_one_external_receipt[{sec}]' for sec in (599,600,601)])
add('T11','execution_crash_concurrency','100_rounds_four_processes_no_duplicate_orders')
add('T14','offline_completion','t14_chain_historical_cash')
add('T26','offline_completion','t26_child_denies_external_resolution','t26_backup_failure_preserves_good_publication',
    't26_failed_witness_write_never_sends','t26_native_child_network_isolation','t26_child_denies_protected_files_and_secrets')
add('T26','security','exception_body_is_not_public','scanner_detects_without_printing_value')
parser = argparse.ArgumentParser()
parser.add_argument('--output',type=Path,default=ROOT/'docs/verification/test-matrix-results.json')
parser.add_argument('--junit',type=Path,required=True)
args = parser.parse_args()
report = args.junit.read_bytes()
tree = ElementTree.fromstring(report)
revision = identity()
recorded = [p.get('value') for p in tree.findall(".//testsuite/properties/property[@name='source_revision']")]
if recorded != [revision] or revision.startswith('unversioned'):
    raise SystemExit('Missing or stale source revision')
cases = tree.findall('.//testcase')
collection = subprocess.run([sys.executable,'-m','pytest','--collect-only','-q','tests'],
                            cwd=ROOT,check=True,capture_output=True,text=True)
expected = Counter(line for line in collection.stdout.splitlines() if line.startswith('tests/') and '::' in line)
seen = Counter()
passed = set()
for case in cases:
    node = case.attrib['classname'].replace('.','/')+'.py::'+case.attrib['name']
    seen[node] += 1
    if all(case.find(tag) is None for tag in ('failure','error','skipped')):
        passed.add(node)
invalid = sorted(n for group in nodes.values() for n in group if seen[n]!=1 or n not in passed)
if not expected or expected != seen or invalid or len(cases)!=len(passed):
    raise SystemExit('Incomplete, duplicate or unsuccessful JUnit evidence '+str(invalid))
external = {'T08':'Token issuer contract unverified',
            'T12':'AsyncAPI 1.2.3 pinned, gap recovery unverified',
            'T15':'independent currency balances unavailable',
            'T16':'stable transaction ID and independent balance unavailable',
            'T21':'production receipt authentication unavailable',
            'T27':'separate approval and real independent statement required',
            'T28':'approved observations and G7 required',
            'T29':'written approval and G8 required'}
partial = set(nodes)
rows = []
for item in audit:
    key = item['test_id']
    status = 'BLOCKED' if key in external or key in partial else 'NOT_IMPLEMENTED'
    rows.append({'test_id':key,'invariant_id':item['invariant_id'],
                 'test_execution':'PASSED' if key in nodes else 'NOT_RUN',
                 'invariant_review':'PENDING','external_requirement':external.get(key),
                 'reviewer':None,'valid_until':None,
                 'status':status,'test_nodes':nodes.get(key,[]),
                 'junit_sha256':hashlib.sha256(report).hexdigest(),
                 'source_revision':revision,
                 'run_result':f'{len(passed)} passed in report, listed nodes passed' if key in nodes else 'not run as specified',
                 'verified_scope':'targeted synthetic case only' if key in partial else 'none',
                 'remaining_constraint':external.get(key,'full independent oracle and manifest criteria not implemented')})
args.output.write_text(json.dumps(rows,ensure_ascii=False,indent=2)+'\n')
