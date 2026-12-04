"""Fill in the params of MocQueue operations stored without them.

The indexer used to read queue params from MocQueue when processing OperationQueued, but MocQueue deletes
them once the operation is executed (usually in the same block), so some operations were stored with empty
params. They are rebuilt here from the input of the tx that queued the operation, as the indexer does now.
Only `params` of operations whose params are empty is written; nothing else is touched.

usage: python -m indexer.backfill_queue_params [<config.json>] [--apply]
  Dry run unless --apply. Config is loaded as app_run_indexer.py does (config.json next to the app, or the
  given file; then APP_CONFIG, APP_MONGO_URI, APP_MONGO_DB, APP_CONNECTION_URI), so it can run as a one-off
  ECS task of the indexer task definition with a command override.
"""
import datetime
import json
import logging
import os
import sys

from indexer.events import (QUEUE_OPERATIONS, build_queue_params, queue_params_empty, queue_params_from_contract,
                            queue_params_from_tx_input)
from indexer.tasks import StableIndexerTasks

log = logging.getLogger('backfill_queue_params')


def main():
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    apply = '--apply' in sys.argv
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    config_path = args[0] if args else os.path.join(os.path.dirname(os.path.realpath(__file__)), '..', 'config.json')
    with open(config_path) as f:
        config = json.load(f)
    if 'APP_CONFIG' in os.environ:
        config = json.loads(os.environ['APP_CONFIG'])
    if os.environ.get('APP_MONGO_URI'):
        config['mongo']['uri'] = os.environ['APP_MONGO_URI']
    if os.environ.get('APP_MONGO_DB'):
        config['mongo']['db'] = os.environ['APP_MONGO_DB']
    if os.environ.get('APP_CONNECTION_URI'):
        config['uri'] = os.environ['APP_CONNECTION_URI']

    tasks = StableIndexerTasks(config)
    helper = tasks.connection_helper
    operations = helper.mongo_collection('operations')
    queued = helper.mongo_collection('event_MocQueue_OperationQueued')
    raw_transactions = helper.mongo_collection('raw_transactions')
    tp_addresses = tasks.contracts_addresses['TP']

    counts = dict(empty=0, filled=0, from_input=0, from_contract=0, no_event=0, still_empty=0, unknown_tp=0)
    query = {"operId_": {"$ne": None}, "status": {"$ne": -4},
             "$or": [{"params": {"$exists": False}}, {"params": None}, {"params.sender": {"$in": [None, ""]}},
                     {"params.sender": "0x0000000000000000000000000000000000000000"}]}
    for oper in operations.find(query):
        if not queue_params_empty(oper.get('params')):
            continue
        counts['empty'] += 1
        # the OperationQueued of this operation: same operId / bucket, latest one not after the operation's block
        event_query = {"operId_": oper["operId_"], "blockNumber": {"$lte": oper["blockNumber"]}}
        if "bucket_index" in oper:
            event_query["bucket_index"] = oper["bucket_index"]
        event = queued.find_one(event_query, sort=[("blockNumber", -1)])
        if not event or event["operType_"] not in QUEUE_OPERATIONS:
            counts['no_event'] += 1
            continue
        bucket = event.get("bucket_index", 0)
        _, queue_getter, moc_function, fields = QUEUE_OPERATIONS[event["operType_"]]
        raw_params = None
        raw_tx = raw_transactions.find_one({"hash": event["hash"]})
        if raw_tx:
            # decoded with the ABI of the event's bucket (RC20 and Coinbase MocCA functions differ)
            raw_params = queue_params_from_tx_input(tasks.contracts_loaded['Moc'][bucket], event["bucket_"],
                                                    raw_tx["from"], raw_tx["to"], raw_tx["input"], moc_function, fields)
        if raw_params is not None:
            counts['from_input'] += 1
        else:
            # queued through another contract, or a function without every param: MocQueue at the queued block
            raw_params = queue_params_from_contract(tasks.contracts_loaded['MocQueue'][bucket], queue_getter,
                                                    oper["operId_"], event["blockNumber"])
            counts['from_contract'] += 1
        try:
            d_params = build_queue_params(fields, raw_params, tp_addresses)
        except ValueError:
            counts['unknown_tp'] += 1  # TP from an older deployment
            continue
        if queue_params_empty(d_params):
            counts['still_empty'] += 1
            continue
        d_params['hash'] = event["hash"]
        d_params['blockNumber'] = event["blockNumber"]
        d_params['createdAt'] = event["createdAt"]
        d_params['lastUpdatedAt'] = datetime.datetime.now()
        counts['filled'] += 1
        log.info("operId_ %s bucket %s %s status %s -> %s", oper["operId_"], oper.get("bucket_index"),
                 oper.get("operation"), oper.get("status"), d_params)
        if apply:
            operations.update_one({"_id": oper["_id"]}, {"$set": {"params": d_params}})

    log.info("%s: %s", "APPLIED" if apply else "DRY RUN (use --apply)", counts)


if __name__ == '__main__':
    main()
