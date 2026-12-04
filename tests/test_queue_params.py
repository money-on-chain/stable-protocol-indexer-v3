"""Queue params rebuilt from the input of the tx that queued the operation (MocCA call)."""
import json
import os
from types import SimpleNamespace

import pytest

from web3 import Web3

from indexer.events import (QUEUE_OPERATIONS, build_queue_params, queue_params_empty, queue_params_from_contract,
                            queue_params_from_tx_input)

ABI_PATH = os.path.join(os.path.dirname(__file__), '..', 'indexer', 'abi', 'MocCARC20.abi')
MOC = Web3.to_checksum_address("0xa27024ed70035e46dba712609fc2afa1c97aa36a")
SENDER = Web3.to_checksum_address("0x" + "11" * 20)
RECIPIENT = Web3.to_checksum_address("0x" + "22" * 20)
VENDOR = "0x0000000000000000000000000000000000000000"
TP0 = Web3.to_checksum_address("0x" + "aa" * 20)
TP1 = Web3.to_checksum_address("0x" + "bb" * 20)
TP_ADDRESSES = [TP0.lower(), TP1.lower()]

with open(ABI_PATH) as f:
    MOC_CONTRACT = SimpleNamespace(sc=Web3().eth.contract(address=MOC, abi=json.load(f)))


def tx_input(fn_name, *args):
    return MOC_CONTRACT.sc.encode_abi(fn_name, args=list(args))


def test_mint_tc_from_input():
    _, _, fn, fields = QUEUE_OPERATIONS[1]
    raw = queue_params_from_tx_input(MOC_CONTRACT, MOC.lower(), SENDER, MOC, tx_input(fn, 10, 20, RECIPIENT, VENDOR), fn,
                                     fields)
    assert build_queue_params(fields, raw, TP_ADDRESSES) == {
        'qTC': '10', 'qACmax': '20', 'sender': SENDER, 'recipient': RECIPIENT, 'vendor': None}  # zero address -> None


def test_swap_tp_for_tp_from_input_keeps_field_order():
    _, _, fn, fields = QUEUE_OPERATIONS[9]
    raw = queue_params_from_tx_input(MOC_CONTRACT, MOC, SENDER, MOC,
                                     tx_input(fn, TP1, TP0, 5, 4, 3, RECIPIENT, VENDOR), fn, fields)
    params = build_queue_params(fields, raw, TP_ADDRESSES)
    assert list(params) == ['tpFrom', 'tpFromIndex', 'tpTo', 'tpToIndex', 'qTP', 'qTPmin', 'qACmax',
                            'sender', 'recipient', 'vendor']
    assert (params['tpFromIndex'], params['tpToIndex'], params['qTPmin']) == (1, 0, '4')


def test_not_decoded_when_tx_does_not_call_moc_directly():
    _, _, fn, fields = QUEUE_OPERATIONS[1]
    data = tx_input(fn, 10, 20, RECIPIENT, VENDOR)
    other = "0x" + "33" * 20
    assert queue_params_from_tx_input(MOC_CONTRACT, MOC, SENDER, other, data, fn, fields) is None  # via another contract
    assert queue_params_from_tx_input(MOC_CONTRACT, MOC, SENDER, MOC, "0x12345678", fn, fields) is None  # unknown selector
    # a different MocCA function than the queued operation type
    assert queue_params_from_tx_input(MOC_CONTRACT, MOC, SENDER, MOC, data, QUEUE_OPERATIONS[2][2], fields) is None


def test_coinbase_functions_without_qacmax_are_not_decoded():
    """MocCACoinbase mints/swaps take qACmax from msg.value: decoding them would shift every later field,
    so they are left to the MocQueue read. Its redeems take every param and are decoded."""
    with open(ABI_PATH.replace('MocCARC20', 'MocCACoinbase')) as f:
        coinbase = SimpleNamespace(sc=Web3().eth.contract(address=MOC, abi=json.load(f)))
    _, _, fn, fields = QUEUE_OPERATIONS[1]  # mintTC(qTC, recipient, vendor)
    data = coinbase.sc.encode_abi(fn, args=[10, RECIPIENT, VENDOR])
    assert queue_params_from_tx_input(coinbase, MOC, SENDER, MOC, data, fn, fields) is None
    _, _, fn, fields = QUEUE_OPERATIONS[2]  # redeemTC(qTC, qACmin, recipient, vendor)
    data = coinbase.sc.encode_abi(fn, args=[10, 5, RECIPIENT, VENDOR])
    assert build_queue_params(fields, queue_params_from_tx_input(coinbase, MOC, SENDER, MOC, data, fn, fields),
                              TP_ADDRESSES) == {'qTC': '10', 'qACmin': '5', 'sender': SENDER,
                                                'recipient': RECIPIENT, 'vendor': None}


def test_queue_params_empty():
    assert queue_params_empty(None)
    assert queue_params_empty({})
    assert queue_params_empty({'sender': None})
    assert queue_params_empty({'sender': '0x0000000000000000000000000000000000000000'})
    assert not queue_params_empty({'sender': SENDER})


class FakeQueue:
    """MocQueue stand-in: params exist up to the block the operation executes in, then are deleted."""

    def __init__(self, executed_at, params, fail_historical=False):
        self.executed_at, self.params, self.fail_historical, self.calls = executed_at, params, fail_historical, []
        self.sc = SimpleNamespace(functions=self)

    def operationsMintTC(self, oper_id):
        return SimpleNamespace(call=lambda block_identifier='latest': self._call(block_identifier))

    def _call(self, block):
        self.calls.append(block)
        if block != 'latest' and self.fail_historical:
            raise ValueError("missing trie node")
        if block == 'latest' or block >= self.executed_at:
            return [0, 0, VENDOR, VENDOR, VENDOR]
        return self.params


def test_contract_read_at_queued_block_after_execution():
    params = [10, 20, SENDER, RECIPIENT, VENDOR]
    queue = FakeQueue(executed_at=108, params=params)
    assert queue_params_from_contract(queue, 'operationsMintTC', 7, 100) == params
    assert queue.calls == [100]


def test_contract_read_falls_back_to_latest_if_node_has_no_state():
    queue = FakeQueue(executed_at=108, params=[10, 20, SENDER, RECIPIENT, VENDOR], fail_historical=True)
    assert queue_params_from_contract(queue, 'operationsMintTC', 7, 100) == [0, 0, VENDOR, VENDOR, VENDOR]
    assert queue.calls == [100, 'latest']


@pytest.mark.skipif(not os.environ.get("TEST_MONGO_URI"), reason="TEST_MONGO_URI not set")
def test_handler_does_not_store_zeroed_params_when_queue_already_empty():
    """Queued through another contract and executed in the same block: MocQueue is empty at the block's
    end, so the params are unknown. The operation is stored without them, not with zeros."""
    import datetime
    import uuid
    from pymongo import MongoClient
    from indexer.events import EventMocQueueOperationQueued

    client = MongoClient(os.environ["TEST_MONGO_URI"])
    db_name = "test_qp_" + uuid.uuid4().hex[:8]
    helper = SimpleNamespace(mongo_collection=lambda name: client[db_name][name])
    queue = FakeQueue(executed_at=100, params=[10, 20, SENDER, RECIPIENT, VENDOR])  # gone by the end of block 100
    handler = EventMocQueueOperationQueued(
        {}, helper, {"MocQueue": [queue], "Moc": [MOC_CONTRACT]}, {"Moc": [MOC.lower()], "TP": TP_ADDRESSES},
        [], {}, 0)
    receipt = {"hash": "0x" + "ab" * 32, "logIndex": 3, "blockNumber": 100, "gas": 1, "gasPrice": 1, "gasUsed": 1,
               "createdAt": datetime.datetime(2026, 12, 4), "tx_from": SENDER, "tx_to": "0x" + "33" * 20,
               "tx_input": "0x64099ce1"}
    event = [{"name": "bucket_", "value": MOC}, {"name": "operId_", "value": 7}, {"name": "operType_", "value": 1}]
    try:
        handler.parse_event_and_save(receipt, event)
        oper = client[db_name]["operations"].find_one({"operId_": 7})
        assert queue.calls == [100]
        assert oper["operation"] == "TCMint" and oper["status"] == 0
        assert "qTC" not in oper["params"] and "sender" not in oper["params"]
        assert queue_params_empty(oper["params"])  # so a later backfill can fill them in
    finally:
        client.drop_database(db_name)
