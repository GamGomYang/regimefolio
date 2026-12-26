"""Independent local dispatch log for offline fault injection only.

Lock the account DB before the witness DB. Reserve in the witness first.
A crash between commits produces a mismatch and cannot unlock a resend.
"""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import uuid

from broker.security import private_database
from safety import SafetyError

SCHEMA = """
CREATE TABLE IF NOT EXISTS recovery_epoch(
 account TEXT PRIMARY KEY, epoch TEXT NOT NULL, quarantine INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS dispatch_log(
 op TEXT PRIMARY KEY, account TEXT NOT NULL, fingerprint TEXT NOT NULL,
 day TEXT NOT NULL, gross TEXT NOT NULL);
"""


def enroll(conn, account, path):
    if conn.execute('SELECT 1 FROM recovery_epoch WHERE account=?',(account,)).fetchone():
        return
    if conn.execute('SELECT 1 FROM execution_operations').fetchone():
        raise SafetyError('JOURNAL_MISSING')
    epoch = uuid.uuid4().hex
    private_database(path,exclusive=True)
    with closing(sqlite3.connect(path)) as log, log:
        log.executescript("""CREATE TABLE authority(epoch TEXT PRIMARY KEY);
            CREATE TABLE entries(op TEXT PRIMARY KEY, fingerprint TEXT NOT NULL);""")
        log.execute('INSERT INTO authority VALUES(?)',(epoch,))
    conn.execute('INSERT INTO recovery_epoch VALUES(?,?,0)',(account,epoch))


def anchor(conn, account):
    """Bind the account, epoch and consumed operations to an independently retained value."""
    epoch = conn.execute("SELECT epoch FROM recovery_epoch WHERE account=?", (account,)).fetchone()
    if not epoch or not epoch[0]:
        raise SafetyError("JOURNAL_MISSING")
    entries = conn.execute("""SELECT op, fingerprint, day, gross FROM dispatch_log
                              WHERE account=? ORDER BY op""", (account,))
    history = [tuple(r) for r in entries]
    body = json.dumps([account, epoch[0], history], separators=(',', ':')).encode()
    return hashlib.sha256(body).hexdigest()


def check(conn, account, path, *, reserve=None, restore=False, expected_anchor=None):
    local = conn.execute('SELECT epoch,quarantine FROM recovery_epoch WHERE account=?',(account,)).fetchone()
    if not local or bool(local[1]) != restore:
        raise SafetyError('RESTORE_QUARANTINED')
    if expected_anchor is not None and anchor(conn, account) != expected_anchor:
        raise SafetyError('JOURNAL_ANCHOR_MISMATCH')
    path = Path(path)
    if not path.is_file() or path.is_symlink():
        raise SafetyError('JOURNAL_MISSING')
    try:
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=rw',uri=True)) as log, log:
            log.execute('BEGIN IMMEDIATE')
            epochs = log.execute('SELECT epoch FROM authority').fetchall()
            history = dict(log.execute('SELECT op,fingerprint FROM entries'))
            records = conn.execute('SELECT op,fingerprint,day,gross FROM dispatch_log WHERE account=?',(account,)).fetchall()
            expected = {r[0]:r[1] for r in records}
            if epochs != [(local[0],)] or expected != history:
                raise SafetyError('JOURNAL_MISMATCH')
            for op,fp,day,gross in records:
                row = conn.execute('SELECT * FROM execution_operations WHERE id=?',(op,)).fetchone()
                if not row or fingerprint(row,day,gross)!=fp:
                    raise SafetyError('JOURNAL_OPERATION_MISMATCH')
            if restore:
                new = uuid.uuid4().hex
                log.execute('UPDATE authority SET epoch=?',(new,))
                conn.execute('UPDATE recovery_epoch SET epoch=?,quarantine=0 WHERE account=?',(new,account))
            elif reserve:
                op,day,gross = reserve
                fp = fingerprint(op,day,gross)
                log.execute('INSERT INTO entries VALUES(?,?)',(op['id'],fp))
                conn.execute('INSERT INTO dispatch_log VALUES(?,?,?,?,?)',(op['id'],account,fp,day,gross))
    except sqlite3.Error as exc:
        raise SafetyError('JOURNAL_UNAVAILABLE') from exc


def fingerprint(op, day, gross):
    fields = [op[key] for key in ('id','intent_id','kind','request','request_hash','created_at')]
    return hashlib.sha256(repr(fields+[day,gross]).encode()).hexdigest()


def quarantine(conn):
    tables={r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if 'broker_accounts' in tables:
        conn.execute('UPDATE broker_accounts SET stopped=1,reconciled=0')
    if 'ledger_accounts' in tables:
        conn.execute('UPDATE ledger_accounts SET halted=1,checked_generation=-1')
        conn.execute('CREATE TABLE IF NOT EXISTS recovery_epoch(account TEXT PRIMARY KEY, epoch TEXT NOT NULL, quarantine INTEGER NOT NULL)')
        conn.execute("INSERT OR IGNORE INTO recovery_epoch SELECT account,'',1 FROM ledger_accounts")
        conn.execute('UPDATE recovery_epoch SET quarantine=1')
    if 'stream_state' in tables:
        conn.execute("UPDATE stream_state SET state='DISCONNECTED',generation=NULL")


def publish_backup(source, destination, *, replace=False):
    """Only publish a checked, quarantined snapshot. Never overwrite an exclusive target."""
    import os
    import tempfile
    destination=Path(destination)
    if not replace and destination.exists():
        raise SafetyError('BACKUP_TARGET_EXISTS')
    with tempfile.TemporaryDirectory(dir=destination.parent) as directory:
        temp=private_database(Path(directory)/'snapshot',exclusive=True)
        with closing(sqlite3.connect(temp)) as target:
            source.backup(target)
            quarantine(target)
            target.commit()
            if target.execute('PRAGMA integrity_check').fetchone()[0]!='ok':
                raise SafetyError('BACKUP_INVALID')
        if replace:
            os.replace(temp,destination)
        else:
            try:
                os.link(temp,destination)
            except FileExistsError:
                raise SafetyError('BACKUP_TARGET_EXISTS') from None
    return destination
