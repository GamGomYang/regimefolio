"""Accept only a specific assertion in the requested test's call phase."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
EXPECT = {
    'sma-tie':'assert (r.growth_on,r.inflation_on)',
    'slope-tie':'assert not result.inflation_on.any()',
    'confirmation-cut':'assert not c.execute',
    'vintage-receipt':'assert (p.SPY.iloc[0],m.iloc[0])',
    'drift-fee':'assert value==pytest.approx',
    'backup-quarantine':'assert db.execute',
    'mutable-parent':"assert Q(book['unsettled']['USD'])",
    'stale-price-check': 'STALE_PRICES',
    'duplicate-submit-check': 'broker.calls',
    'manual-transaction': 'observer.execute',
    'holdings-reconciliation': 'engine.reconcile',
    'acceptance-is-not-fill': 'engine.positions',
    'write-never-retry': 'POST retried',
    'cancel-record-not-economic-fill': 'ledger.balances',
    'cash-reconciliation': 'ledger.reconcile',
    'write-opt-in': 'len(wire.calls)',
    'recovery-owner': 'FOREIGN_QUERY',
    'amount-regression': 'tuple(map(Fraction',
    'fee-replay': 'assert disputes',
    'scan-generation': "account['reconciled']",
}


def detected(root, node, name):
    report = root/'mutation.xml'
    result = subprocess.run([sys.executable,'-m','pytest','-q','--tb=short',
                             '--junitxml='+str(report),node],cwd=root,
                            capture_output=True,timeout=60)
    if result.returncode != 1 or not report.exists():
        return False
    cases = ElementTree.parse(report).findall('.//testcase')
    path, test = node.split('::')
    if len(cases)!=1:
        return False
    case = cases[0]
    failure = case.find('failure')
    if (case.get('classname') != path[:-3].replace('/','.') or case.get('name') != test
            or failure is None or case.find('error') is not None):
        return False
    trace = failure.text or ''
    message = failure.get('message','')
    valid = (path+':' in trace and EXPECT.get(name,'DID NOT RAISE') in trace
             and message.startswith(('assert ', 'AssertionError', 'Failed: ')))
    if not valid:
        print(name, 'unexpected failure cause')
    return valid


def run(cases):
    baseline = subprocess.run([sys.executable,'-m','pytest','-q','--tb=no',
                               *[node for *_,node in cases]],cwd=ROOT,
                              capture_output=True,timeout=120)
    if baseline.returncode:
        raise RuntimeError('Unmutated tests must pass first')
    hits = 0
    for name, filename, before, after, node in cases:
        with tempfile.TemporaryDirectory(prefix='regimefolio-mutation-') as tmp:
            root = Path(tmp)
            for file in ROOT.glob('*.py'):
                shutil.copy2(file, root/file.name)
            for directory in ('broker','tests'):
                shutil.copytree(ROOT/directory, root/directory, ignore=shutil.ignore_patterns('__pycache__'))
            target = root/filename
            source = target.read_text()
            if before not in source:
                raise RuntimeError('Missing mutation anchor '+name)
            target.write_text(source.replace(before,after,1))
            hit = detected(root,node,name)
            hits += hit
            print('PASS' if hit else 'FAIL', name, flush=True)
    print(f'{hits}/{len(cases)} mutations detected')
    return int(hits != len(cases))
