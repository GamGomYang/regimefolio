"""Compare downloaded Toss REST and WS files with the reviewed local fingerprints."""
import argparse
import hashlib
import json
from pathlib import Path

PINS = {
    "rest": ("1.2.32", "c5575957e7e6c898da2fb3c825f4f37498a56d5cc02636868844bfa7b58609a1"),
    "ws": ("1.2.3", "46669a360d4c5c6485c157624825e599f5dc55f8b9f66b9b3bcf3bfc3b9e7512"),
}


def check(kind, path):
    raw = path.read_bytes()
    doc = json.loads(raw)
    version, expected = PINS[kind]
    digest = hashlib.sha256(raw).hexdigest()
    actual = doc["info"]["version"]
    result = dict(version=actual, sha256=digest, bytes=len(raw),
                  matches_pin=actual == version and digest == expected)
    if kind == "rest":
        schemas = doc["components"]["schemas"]
        result["required"] = {k: schemas[k]["required"] for k in ("Order", "OrderExecution", "OrderOperationResponse")}
        result["order_status"] = schemas["OrderStatus"]["enum"]
        result["lookup_by_client_id_field"] = "clientOrderId" in schemas["Order"]["properties"]
        result["transaction_query"] = [p["name"] for p in doc["paths"]["/api/v1/transactions"]["get"]["parameters"] if "name" in p]
    else:
        result["order_messages"] = sorted(doc["channels"]["realtime-order"]["messages"])
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in PINS:
        parser.add_argument("--" + name, required=True, type=Path)
    args = parser.parse_args()
    report = {name: check(name, getattr(args, name)) for name in PINS}
    print(json.dumps(report, indent=2))
    raise SystemExit(0 if all(item["matches_pin"] for item in report.values()) else 1)
