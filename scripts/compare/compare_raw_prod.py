"""raw_transactions re-fetched by each indexer version vs the docs stored in prod, for the sample blocks.

usage: compare_raw_prod.py <mongo_uri> <prod_db> <sample.json> <db> [<db>...]
Differences that show up for every version equally come from the node / data history, not from the code.
"""
import collections
import json
import sys

from bson import json_util
from pymongo import MongoClient

SKIP = {"_id", "lastUpdatedAt", "confirmations", "processed"}


def dump(x):
    return json_util.dumps(x, sort_keys=True)


def main():
    uri, prod, sample, dbs = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4:]
    c = MongoClient(uri)
    with open(sample) as f:
        blocks = json.load(f)["blocks"]

    def load(dbn):
        return {d["hash"]: {k: v for k, v in d.items() if k not in SKIP}
                for d in c[dbn].raw_transactions.find({"blockNumber": {"$in": blocks}})}

    P = load(prod)
    for dbn in dbs:
        D = load(dbn)
        common = P.keys() & D.keys()
        fields, log_fields, data_types = collections.Counter(), collections.Counter(), collections.Counter()
        for h in common:
            for f in set(P[h]) | set(D[h]):
                if f != "logs" and dump(P[h].get(f)) != dump(D[h].get(f)):
                    fields[f] += 1
            pl, dl = P[h].get("logs", []), D[h].get("logs", [])
            if len(pl) != len(dl):
                log_fields["<count>"] += 1
                continue
            for x, y in zip(pl, dl):
                data_types[(type(x.get("data")).__name__, type(y.get("data")).__name__)] += 1
                for f in set(x) | set(y):
                    if dump(x.get(f)) != dump(y.get(f)):
                        log_fields[f] += 1
        print(f"\n{dbn}: prod={len(P)} {dbn}={len(D)} common={len(common)} "
              f"only_prod={len(P.keys() - D.keys())} only_{dbn}={len(D.keys() - P.keys())}")
        print("  tx fields differing from prod :", dict(fields) or "none")
        print("  log fields differing from prod:", dict(log_fields) or "none")
        print("  log data type prod -> " + dbn + ":", {f"{a}->{b}": n for (a, b), n in data_types.items()})


if __name__ == "__main__":
    main()
