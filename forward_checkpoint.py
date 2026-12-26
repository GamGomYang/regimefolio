"""Export a detached, hash-pinned append-only checkpoint of completed evidence."""
import argparse
from collections import Counter
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import tempfile

from forward_replay import replay
from market_evidence import archive
from safety import utc

TABLES = ("payload","edition","member","receipt","forward_signal","forward_nav",
          "forward_cut","forward_adjustment","collection_failure")
REQUIRED = TABLES[:6]


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def encode(value):
    return json.dumps(value,ensure_ascii=True,separators=(",",":"),sort_keys=True,allow_nan=False).encode()


def table_hashes(conn):
    present = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not set(REQUIRED)<=present:
        raise ValueError("CHECKPOINT_MISSING_TABLE")
    result = {}
    for table in TABLES:
        if table not in present:
            continue
        cursor = conn.execute(f'SELECT * FROM "{table}"')
        columns = [c[0] for c in cursor.description]
        hashes = Counter()
        for row in cursor:
            values = [{"blob_sha256":digest(v),"length":len(v)} if isinstance(v,bytes) else v for v in row]
            hashes[digest(encode(values))] += 1
        result[table] = {"columns":columns,"rows":dict(hashes)}
    return result


def snapshot(conn):
    summary = replay(conn)
    return {"format":"regimefolio-forward-checkpoint-v1","created_at":utc().isoformat(),
            "replay":summary,"tables":table_hashes(conn)}


def publish(conn,path):
    """Publish complete bytes exclusively; caller must keep root independently."""
    target = Path(path)
    state = snapshot(conn)
    data = encode(state)+b"\n"
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent,delete=False) as stream:
            temp = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        temp.chmod(0o400)
        os.link(temp,target)
        directory = os.open(target.parent,os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    return {"sha256":digest(data),"file":str(target),"tables":len(state["tables"])}


def validate(conn,path,expected_hash):
    raw = Path(path).read_bytes()
    if digest(raw)!=expected_hash:
        raise ValueError("CHECKPOINT_ROOT_MISMATCH")
    old = json.loads(raw)
    if old["format"]!="regimefolio-forward-checkpoint-v1" or not set(REQUIRED)<=set(old["tables"]):
        raise ValueError("CHECKPOINT_FORMAT")
    current = table_hashes(conn)
    for table, prior in old["tables"].items():
        if table not in current or prior["columns"]!=current[table]["columns"]:
            raise ValueError("CHECKPOINT_SCHEMA_MISMATCH")
        if Counter(prior["rows"])-Counter(current[table]["rows"]):
            raise ValueError("CHECKPOINT_HISTORY_MISMATCH: "+table)
    return {"status":"CHECKPOINT_MATCH","replay":replay(conn)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action",choices=["export","verify"])
    parser.add_argument("--db",required=True)
    parser.add_argument("--checkpoint",required=True)
    parser.add_argument("--sha256")
    args = parser.parse_args()
    with closing(archive(args.db,readonly=True)) as conn:
        conn.execute("BEGIN")
        if args.action=="export":
            result=publish(conn,args.checkpoint)
        else:
            if not args.sha256:
                parser.error("--sha256 is required; obtain it from the independent record")
            result=validate(conn,args.checkpoint,args.sha256)
    print(json.dumps(result,indent=2))


if __name__=="__main__":
    main()
