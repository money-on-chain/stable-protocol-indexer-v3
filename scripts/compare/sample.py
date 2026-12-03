"""Pick a sample of prod raw txs that covers every event collection (+ failed operations, reverted txs).

usage: sample.py <mongo_uri> <prod_db> <per_type> <out.json>
Writes {hashes, blocks, by_type, missing_raw}. Picks are spread evenly across each collection's history.
"""
import json
import sys

from pymongo import MongoClient


def main():
    uri, dbn, per, out_path = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]
    db = MongoClient(uri)[dbn]
    picked, by_type = set(), {}

    def spread(col, q=None):
        q = q or {}
        n = db[col].count_documents(q)
        if not n:
            return []
        step = max(n // per, 1)
        hashes = []
        for i in range(0, n, step):
            d = next(db[col].find(q, {"hash": 1}).sort("blockNumber", 1).skip(i).limit(1), None)
            if d and d.get("hash"):
                hashes.append(d["hash"])
            if len(hashes) >= per:
                break
        return hashes

    for col in sorted(db.list_collection_names()):
        if col.startswith("event_") or col in ("omoc_operations", "lending_user_operations"):
            by_type[col] = spread(col)
    by_type["operations:status<0"] = spread("operations", {"status": {"$lt": 0}})
    by_type["operations:status=1"] = spread("operations", {"status": 1})
    by_type["raw:reverted"] = spread("raw_transactions", {"status": 0})
    for hs in by_type.values():
        picked.update(hs)

    raws = list(db.raw_transactions.find({"hash": {"$in": sorted(picked)}}, {"hash": 1, "blockNumber": 1}))
    found = {r["hash"] for r in raws}
    out = {"hashes": sorted(found), "blocks": sorted({r["blockNumber"] for r in raws}),
           "by_type": {k: len(v) for k, v in by_type.items()}, "missing_raw": len(picked - found)}
    with open(out_path, "w") as f:
        json.dump(out, f)
    print("types", sum(1 for v in by_type.values() if v), "txs", len(found), "blocks", len(out["blocks"]),
          "picked-but-no-raw", out["missing_raw"])


if __name__ == "__main__":
    main()
