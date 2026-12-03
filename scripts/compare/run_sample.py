"""Run one indexer stage over a sample, for differential tests between two indexer versions.

  run_sample.py raw  <config.json> <mongo_uri> <db> <sample.json>   re-fetch the sample blocks from the node (index_raw_tx)
  run_sample.py logs <config.json> <mongo_uri> <db>                 decode the raw_transactions already in <db>

Run it inside the indexer image under test (code at /home/www-data/app); works with indexer v1 and v3. NODE_URI overrides the config's node.
Node errors are retried like production does (progress is per block / per tx, so a retry resumes).
"""
import json
import os
import sys
import time

sys.path.insert(0, "/home/www-data/app")

from indexer.tasks import StableIndexerTasks  # noqa: E402
from indexer.scan_raw_transactions import index_raw_tx  # noqa: E402
from indexer.scan_logs_transactions import ScanLogsTransactions  # noqa: E402

errors = 0


def retry(name, fn):
    global errors
    for attempt in range(30):
        try:
            return fn()
        except Exception as e:  # noqa: BLE001 - any node/db hiccup: retry like the scheduler would
            errors += 1
            print(f"RETRY {name} #{attempt + 1}: {type(e).__name__}: {str(e)[:120]}", flush=True)
            time.sleep(5)
    raise RuntimeError(f"gave up on {name}")


def main():
    mode, cfg_path, uri, dbn = sys.argv[1:5]
    with open(cfg_path) as f:
        cfg = json.load(f)
    cfg["mongo"] = {"uri": uri, "db": dbn}
    cfg["debug"] = False
    cfg["scan_logs"]["max_txs_to_process"] = 100000
    if os.environ.get("NODE_URI"):
        cfg["uri"] = os.environ["NODE_URI"]

    t0 = time.time()
    t = retry("init", lambda: StableIndexerTasks(cfg))
    if hasattr(t, "create_core_mongo_index"):  # indexer v3
        t.create_core_mongo_index()
    else:  # indexer v1
        from indexer.base.indexes import ensure_core_indexes
        ensure_core_indexes(t.connection_helper.mongo_collection)

    if mode == "raw":
        with open(sys.argv[5]) as f:
            blocks = json.load(f)["blocks"]
        vest = [d["vesting"].lower() for d in t.connection_helper.mongo_collection("event_VestingFactory_VestingCreated").find()]
        filt = t.filter_contracts_addresses + vest
        tip = retry("tip", lambda: t.connection_helper.connection_manager.block_number)
        for i, b in enumerate(blocks):
            retry(f"block {b}", lambda b=b: index_raw_tx(t.connection_helper, b, tip, filter_tx=filt, debug_mode=False))
            if i % 100 == 0:
                print("progress", i, len(blocks), flush=True)
    else:
        raw = t.connection_helper.mongo_collection("raw_transactions")
        logs = ScanLogsTransactions(cfg, t.connection_helper, t.contracts_loaded, t.contracts_addresses,
                                    t.filter_contracts_addresses)
        while raw.count_documents({"processed": False}):
            retry("logs", logs.on_task)

    print("DONE", mode, dbn, "node_errors", errors, "secs", round(time.time() - t0), flush=True)


if __name__ == "__main__":
    main()
