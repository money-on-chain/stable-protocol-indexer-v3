"""purge_reorged_block against a real MongoDB (set TEST_MONGO_URI, e.g. mongodb://127.0.0.1:27117/?directConnection=true).

Scenario seen in production: tx H is indexed in block N of a fork that loses, then re-mined in canonical
block N+2, where the main scan indexes and processes it again. When the confirming task reaches N it
purges the orphan. The derived records are matched by hash only, so the ones built from the valid copy
at N+2 are deleted too: they must be rebuilt, i.e. the canonical raw tx (and everything after it) must be
re-queued for scan_logs.
"""
import os
import uuid

import pytest
from pymongo import MongoClient

from indexer.scan_raw_transactions import purge_reorged_block

MONGO_URI = os.environ.get("TEST_MONGO_URI")
pytestmark = pytest.mark.skipif(not MONGO_URI, reason="TEST_MONGO_URI not set")

N = 1000
ORPHAN_HASH = "0x" + "aa" * 32
CANONICAL_HASH = "0x" + "bb" * 32
H = "0x" + "01" * 32      # orphaned at N, re-mined at N+2
OTHER = "0x" + "02" * 32  # canonical tx in N+3, unrelated to the reorg
OLD = "0x" + "03" * 32    # canonical tx before the reorg


class FakeConnectionManager:
    def get_block(self, block_number):
        assert block_number == N
        return {"hash": bytes.fromhex(CANONICAL_HASH[2:])}


class FakeHelper:
    def __init__(self, client, db_name):
        self.m_client = client
        self.config = {"mongo": {"db": db_name}}
        self.connection_manager = FakeConnectionManager()

    def mongo_collection(self, name):
        return self.m_client[self.config["mongo"]["db"]][name]


@pytest.fixture
def helper():
    client = MongoClient(MONGO_URI)
    db_name = "test_reorg_" + uuid.uuid4().hex[:8]
    yield FakeHelper(client, db_name)
    client.drop_database(db_name)


def seed(helper):
    raw = helper.mongo_collection("raw_transactions")
    raw.insert_many([
        {"hash": OLD, "blockNumber": N - 5, "blockHash": "0xold", "processed": True},
        {"hash": H, "blockNumber": N, "blockHash": ORPHAN_HASH, "processed": True},       # orphan copy
        {"hash": H, "blockNumber": N + 2, "blockHash": "0xn2", "processed": True},        # canonical copy
        {"hash": OTHER, "blockNumber": N + 3, "blockHash": "0xn3", "processed": True},
    ])
    helper.mongo_collection("event_MocQueue_OperationQueued").insert_many([
        {"hash": H, "id_event": H + ":0", "blockNumber": N + 2},
        {"hash": OTHER, "id_event": OTHER + ":0", "blockNumber": N + 3},
    ])
    helper.mongo_collection("operations").insert_many([
        {"hash": H, "operId_": 7, "bucket_index": 0, "status": 1, "params": {"qACmin": "5"}},  # MocQueue op
        {"hash": H, "id_event": H + ":1", "operation": "Transfer", "status": 1},                # non-queue op
    ])


def test_no_reorg_changes_nothing(helper):
    raw = helper.mongo_collection("raw_transactions")
    raw.insert_one({"hash": OLD, "blockNumber": N, "blockHash": CANONICAL_HASH, "processed": True})
    assert purge_reorged_block(helper, N) is False
    assert raw.find_one({"hash": OLD})["processed"] is True


def test_orphan_remined_at_other_height_is_rebuilt(helper):
    seed(helper)
    assert purge_reorged_block(helper, N) is True

    raw = helper.mongo_collection("raw_transactions")
    # the orphan copy is gone, the canonical one survives
    assert raw.count_documents({"hash": H, "blockNumber": N}) == 0
    canonical = raw.find_one({"hash": H, "blockNumber": N + 2})
    assert canonical is not None

    # its derived records were purged (hash match) ...
    ops = helper.mongo_collection("operations")
    assert ops.count_documents({"hash": H, "operId_": {"$exists": False}}) == 0
    # ... except its MocQueue operation: its params can't be rebuilt once executed, the replay updates it in place
    assert ops.find_one({"hash": H, "operId_": 7})["params"] == {"qACmin": "5"}
    assert helper.mongo_collection("event_MocQueue_OperationQueued").count_documents({"hash": H}) == 0
    # ... so it and every later tx are re-queued for scan_logs to rebuild them
    assert canonical["processed"] is False
    assert raw.find_one({"hash": OTHER})["processed"] is False
    # records of unrelated txs are kept, and txs before the re-mined block are left alone
    assert helper.mongo_collection("event_MocQueue_OperationQueued").count_documents({"hash": OTHER}) == 1
    assert raw.find_one({"hash": OLD})["processed"] is True


def test_orphan_not_remined_requeues_nothing(helper):
    raw = helper.mongo_collection("raw_transactions")
    raw.insert_many([
        {"hash": H, "blockNumber": N, "blockHash": ORPHAN_HASH, "processed": True},
        {"hash": OTHER, "blockNumber": N + 3, "blockHash": "0xn3", "processed": True},
    ])
    helper.mongo_collection("operations").insert_one({"hash": H, "operId_": 7, "status": 1})

    assert purge_reorged_block(helper, N) is True
    assert raw.count_documents({"hash": H}) == 0
    assert helper.mongo_collection("operations").count_documents({"hash": H}) == 0
    assert raw.find_one({"hash": OTHER})["processed"] is True
