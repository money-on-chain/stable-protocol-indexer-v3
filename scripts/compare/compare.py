"""Diff two indexer DBs collection by collection (docs and indexes), ignoring run-time fields.

usage: compare.py <mongo_uri> <db_a> <db_b>
"""
import sys

from bson import json_util
from pymongo import MongoClient

VOLATILE = {"_id", "lastUpdatedAt", "updatedAt", "confirmations", "processedAt"}


def clean(x):
    if isinstance(x, dict):
        return {k: clean(v) for k, v in x.items() if k not in VOLATILE}
    if isinstance(x, list):
        return [clean(v) for v in x]
    return x


def key(d):
    """Stable identity to match the same doc in both DBs."""
    for k in ("id_event", "hash", "operId", "name"):
        if k in d:
            return json_util.dumps({k: d[k], "logIndex": d.get("logIndex"), "blockNumber": d.get("blockNumber")}, sort_keys=True)
    return json_util.dumps(d, sort_keys=True)


def dump(x):
    return json_util.dumps(x, sort_keys=True)


def main():
    uri, a, b = sys.argv[1:4]
    c = MongoClient(uri)
    cols = sorted(set(c[a].list_collection_names()) | set(c[b].list_collection_names()))
    bad = 0
    for col in cols:
        if col == "moc_indexer":
            continue
        da = {key(x): x for x in map(clean, c[a][col].find())}
        db = {key(x): x for x in map(clean, c[b][col].find())}
        only_a, only_b = da.keys() - db.keys(), db.keys() - da.keys()
        changed = [k for k in da.keys() & db.keys() if dump(da[k]) != dump(db[k])]
        ok = not (only_a or only_b or changed)
        bad += not ok
        if not da and not db:
            continue
        print(f"{'OK ' if ok else 'DIFF'} {col:45} {len(da):6} vs {len(db):6}  only_{a}={len(only_a)} only_{b}={len(only_b)} changed={len(changed)}")
        for k in changed[:2]:
            for f in sorted(set(da[k]) | set(db[k])):
                if dump(da[k].get(f)) != dump(db[k].get(f)):
                    print(f"     field {f!r}\n       {a}: {dump(da[k].get(f))[:300]}\n       {b}: {dump(db[k].get(f))[:300]}")
        for k in list(only_a)[:1]:
            print(f"     only {a}:", k[:200])
        for k in list(only_b)[:1]:
            print(f"     only {b}:", k[:200])
    for col in cols:
        ia = sorted(dump({k: v for k, v in i.items() if k not in ("v", "ns")}) for i in c[a][col].list_indexes())
        ib = sorted(dump({k: v for k, v in i.items() if k not in ("v", "ns")}) for i in c[b][col].list_indexes())
        if ia != ib:
            bad += 1
            print("DIFF indexes", col)
    print("\nRESULT:", "IDENTICAL" if not bad else f"{bad} collections differ")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
