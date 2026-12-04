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
    first_raw = next(db.raw_transactions.find({}, {"blockNumber": 1}).sort("blockNumber", 1).limit(1), None)
    raw_min = first_raw["blockNumber"] if first_raw else 0

    def spread(col, q=None, field="hash", block="blockNumber"):
        """Up to `per` values of `field`, evenly spread over the collection's history."""
        q = dict(q or {})
        if block == "blockNumber" and col != "raw_transactions":
            # only history that has raw txs (older rows may come from a previous indexer generation)
            q.setdefault("blockNumber", {"$gte": raw_min})
        n = db[col].count_documents(q)
        if not n:
            return []
        step = max(n // per, 1)
        values = []
        for i in range(0, n, step):
            d = next(db[col].find(q, {field: 1}).sort(block, 1).skip(i).limit(1), None)
            if d and d.get(field) is not None:
                values.append(d[field])
            if len(values) >= per:
                break
        return values

    def txs_in_blocks(blocks):
        return [r["hash"] for r in db.raw_transactions.find({"blockNumber": {"$in": blocks}}, {"hash": 1})]

    for col in sorted(db.list_collection_names()):
        if col.startswith("event_") or col in ("omoc_operations", "lending_user_operations"):
            by_type[col] = spread(col)
    if "operations" in db.list_collection_names():  # indexer v3
        by_type["operations:status<0"] = spread("operations", {"status": {"$lt": 0}})
        by_type["operations:status=1"] = spread("operations", {"status": 1})
    # indexer v1 collections: one sample per Transaction / Notification event type
    for col in ("Transaction", "Notification"):
        for ev in db[col].distinct("event") if col in db.list_collection_names() else []:
            by_type[f"{col}:{ev}"] = spread(col, {"event": ev}, field="transactionHash")
    if "FastBtcBridge" in db.list_collection_names():
        by_type["FastBtcBridge"] = spread("FastBtcBridge", field="transactionHash")
    for col in ("InRateIncome", "BitProHoldersInterest"):  # no tx hash: take the txs of their blocks
        if col in db.list_collection_names():
            by_type[col] = txs_in_blocks(spread(col, field="blockHeight", block="blockHeight"))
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
