import time
import datetime
from collections import OrderedDict
from web3 import Web3

from .logger import log
from .status import TX_STATUS_REVERT
from .events import EventMocQueueTCMinted, \
    EventMocQueueTCRedeemed, \
    EventMocQueueTPMinted, \
    EventMocQueueTPRedeemed, \
    EventMocQueueTPSwappedForTP, \
    EventMocQueueTPSwappedForTC, \
    EventMocQueueTCSwappedForTP, \
    EventMocQueueTCandTPRedeemed, \
    EventMocQueueTCandTPMinted, \
    EventTokenTransfer, \
    EventMocQueueOperationError, \
    EventMocQueueUnhandledError, \
    EventMocQueueOperationQueued, \
    EventMocQueueOperationExecuted, \
    EventMocLiqTPRedeemed, \
    EventMocSuccessFeeDistributed, \
    EventMocSettlementExecuted, \
    EventMocTCInterestPayment, \
    EventMocTPemaUpdated, \
    EventOMOCIncentiveV2ClaimOK, \
    EventOMOCVestingFactoryVestingCreated, \
    EventOMOCDelayMachinePaymentCancel, \
    EventOMOCDelayMachinePaymentDeposit, \
    EventOMOCDelayMachinePaymentWithdraw, \
    EventOMOCSupportersAddStake, \
    EventOMOCSupportersCancelEarnings, \
    EventOMOCSupportersPayEarnings, \
    EventOMOCSupportersWithdraw, \
    EventOMOCSupportersWithdrawStake, \
    EventOMOCVotingMachinePreVoteEvent, \
    EventOMOCVotingMachineVoteEvent, \
    EventOMOCVotingMachinePreVoteStepEvent, \
    EventOMOCVotingMachineVoteStepEvent, \
    EventOMOCVotingMachineAcceptedStepEvent, \
    EventOMOCVotingMachineUnregisterEvent, \
    EventOMOCOracleManagerOracleRegistered, \
    EventOMOCOracleManagerOracleStakeAdded, \
    EventOMOCOracleManagerOracleSubscribed, \
    EventOMOCOracleManagerOracleUnsubscribed, \
    EventOMOCOracleManagerOracleRemoved, \
    EventOMOCCoinPairPricePricePublished, \
    EventOMOCCoinPairPriceEmergencyPricePublished, \
    EventOMOCCoinPairPriceForcedPriceQueryModeSet, \
    EventOMOCCoinPairPriceOracleRewardTransfer, \
    EventOMOCCoinPairPriceNewRound, \
    EventOMOCCoinPairPriceOracleAutoUnsubscribed, \
    EventOMOCTasksRunnerTaskExecuted, \
    EventOMOCTaskTriggerOrderTriggerOrdersReverted, \
    EventMocMultiCollateralGuardMicroLiquidationExecuted, \
    EventMocMultiCollateralGuardPartialLiquidationExecuted, \
    EventMocMultiCollateralGuardBucketLiquidated, \
    EventMocMultiCollateralGuardBucketChange, \
    EventMocPeggedTokenChange, \
    EventLendingDeposit, \
    EventLendingWithdraw, \
    EventLendingAddACtoVault, \
    EventLendingRemoveACfromVault, \
    EventLendingBorrow, \
    EventLendingRepay, \
    EventLendingRepayWithAC, \
    EventLendingLiquidate, \
    EventLendingTPInjection, \
    EventLendingOperationQueued, \
    EventLendingOperationError, \
    EventLendingOperationExecuted


from .base.decoder import LogDecoder, UnknownEvent


class ScanLogsTransactions:
    precision = 10 ** 18

    def __init__(self,
                 options,
                 connection_helper,
                 contracts_loaded,
                 contracts_addresses,
                 filter_contracts_addresses):
        self.options = options
        self.connection_helper = connection_helper
        self.contracts_loaded = contracts_loaded
        self.contracts_addresses = contracts_addresses
        self.filter_contracts_addresses = filter_contracts_addresses
        self.confirm_blocks = self.options['scan_logs']['confirm_blocks']

        # reverse map: lowercase address -> contract name, built once for O(1) lookup
        self._address_to_contract = {}
        for name, addr in contracts_addresses.items():
            if isinstance(addr, list):
                for a in addr:
                    self._address_to_contract[a.lower()] = name
            elif isinstance(addr, str):
                self._address_to_contract[addr.lower()] = name

        # init log decoder
        self.contracts_log_decoder = self.init_log_decoder()

        # update block info
        self.last_block = connection_helper.connection_manager.block_number
        self.block_ts = connection_helper.connection_manager.block_timestamp(self.last_block)
        self.block_info = dict(
            last_block=self.last_block,
            block_ts=self.block_ts,
            confirm_blocks=self.confirm_blocks
        )

        self.map_events_contracts = self.map_events()

    def init_log_decoder(self):

        contracts_log_decoder = dict()
        contracts_log_decoder[self.contracts_addresses['MocMultiCollateralGuard'].lower()] = LogDecoder(
            self.contracts_loaded['MocMultiCollateralGuard'].sc
        )

        for ca_index, ca in enumerate(self.options['collateral']):
            contracts_log_decoder[self.contracts_addresses['Moc'][ca_index].lower()] = LogDecoder(
                self.contracts_loaded['Moc'][ca_index].sc
            )

            contracts_log_decoder[self.contracts_addresses['MocQueue'][ca_index].lower()] = LogDecoder(
                self.contracts_loaded['MocQueue'][ca_index].sc
            )

            contracts_log_decoder[self.contracts_addresses['TC'][ca_index].lower()] = LogDecoder(
                self.contracts_loaded['TC'][ca_index].sc
            )

        for tp_c in self.contracts_loaded["TP"]:
            contracts_log_decoder[tp_c.address().lower()] = LogDecoder(
                tp_c.sc
            )

        for c_asset in self.contracts_loaded['CA']:
            contracts_log_decoder[c_asset.address().lower()] = LogDecoder(
                c_asset.sc
            )

        contracts_log_decoder[self.contracts_addresses['FeeToken'].lower()] = LogDecoder(
            self.contracts_loaded['FeeToken'].sc
        )

        # OMOC

        if 'IncentiveV2' in self.contracts_loaded:
            contracts_log_decoder[self.contracts_addresses['IncentiveV2'].lower()] = LogDecoder(
                self.contracts_loaded['IncentiveV2'].sc
            )

        contracts_log_decoder[self.contracts_addresses['VestingFactory'].lower()] = LogDecoder(
            self.contracts_loaded['VestingFactory'].sc
        )

        contracts_log_decoder[self.contracts_addresses['DelayMachine'].lower()] = LogDecoder(
            self.contracts_loaded['DelayMachine'].sc
        )

        contracts_log_decoder[self.contracts_addresses['Supporters'].lower()] = LogDecoder(
            self.contracts_loaded['Supporters'].sc
        )

        contracts_log_decoder[self.contracts_addresses['VotingMachine'].lower()] = LogDecoder(
            self.contracts_loaded['VotingMachine'].sc
        )

        if 'MocLendingManager' in self.contracts_loaded:
            contracts_log_decoder[self.contracts_addresses['MocLendingManager'].lower()] = LogDecoder(
                self.contracts_loaded['MocLendingManager'].sc
            )

        # OMOC decentralized oracles
        if 'OracleManager' in self.contracts_addresses:

            contracts_log_decoder[self.contracts_addresses['OracleManager'].lower()] = LogDecoder(
                self.contracts_loaded['OracleManager'].sc
            )

            for cp_index, cp_address in enumerate(self.contracts_addresses['CoinPairPrice']):
                contracts_log_decoder[cp_address.lower()] = LogDecoder(
                    self.contracts_loaded['CoinPairPrice'][cp_index].sc
                )

        # TasksRunner / TaskTriggerOrder: registered last and merged, because the
        # OMOC deployment also lists TasksRunner in OracleManager as a coin pair,
        # so its address already carries a CoinPairPrice decoder above. Merge the
        # topic maps so both ABIs' events decode from the shared address instead of
        # the last registration winning.
        for key in ('TasksRunner', 'TaskTriggerOrder'):
            if key in self.contracts_addresses:
                addr = self.contracts_addresses[key].lower()
                extra = LogDecoder(self.contracts_loaded[key].sc)
                if addr in contracts_log_decoder:
                    contracts_log_decoder[addr].topic_map.update(extra.topic_map)
                else:
                    contracts_log_decoder[addr] = extra

        return contracts_log_decoder

    def update_info_last_block(self):

        collection_moc_indexer = self.connection_helper.mongo_collection('moc_indexer')
        indexer = collection_moc_indexer.find_one(sort=[("updatedAt", -1)])
        if indexer:
            if 'last_block_number' in indexer:
                self.last_block = indexer['last_block_number']
                self.block_ts = indexer['last_block_ts']
                self.block_info = dict(
                    last_block=self.last_block,
                    block_ts=self.block_ts,
                    confirm_blocks=self.confirm_blocks
                )

    def map_events(self):

        d_event = dict()

        d_event[self.contracts_addresses["MocMultiCollateralGuard"].lower()] = {
            "MicroLiquidationExecuted": EventMocMultiCollateralGuardMicroLiquidationExecuted(
                self.options,
                self.connection_helper,
                self.contracts_loaded,
                self.contracts_addresses,
                self.filter_contracts_addresses,
                self.block_info,
                ),
            "PartialLiquidationExecuted": EventMocMultiCollateralGuardPartialLiquidationExecuted(
                self.options,
                self.connection_helper,
                self.contracts_loaded,
                self.contracts_addresses,
                self.filter_contracts_addresses,
                self.block_info,
            ),
            "BucketLiquidated": EventMocMultiCollateralGuardBucketLiquidated(
                self.options,
                self.connection_helper,
                self.contracts_loaded,
                self.contracts_addresses,
                self.filter_contracts_addresses,
                self.block_info,
            ),
            "BucketChange": EventMocMultiCollateralGuardBucketChange(
                self.options,
                self.connection_helper,
                self.contracts_loaded,
                self.contracts_addresses,
                self.filter_contracts_addresses,
                self.block_info,
            ),
        }

        for ca_index, ca in enumerate(self.options['collateral']):
            d_event[self.contracts_addresses["Moc"][ca_index].lower()] = {
                "PeggedTokenChange": EventMocPeggedTokenChange(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info,
                    ca_index),
                "LiqTPRedeemed": EventMocLiqTPRedeemed(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info,
                    ca_index),
                "SuccessFeeDistributed": EventMocSuccessFeeDistributed(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info,
                    ca_index),
                "SettlementExecuted": EventMocSettlementExecuted(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info,
                    ca_index),
                "TCInterestPayment": EventMocTCInterestPayment(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info,
                    ca_index),
                "TPemaUpdated": EventMocTPemaUpdated(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info,
                    ca_index)
            }

            d_event[self.contracts_addresses["MocQueue"][ca_index].lower()] = {
                "OperationError": EventMocQueueOperationError(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info,
                    ca_index),
                "UnhandledError": EventMocQueueUnhandledError(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info,
                    ca_index),
                "OperationQueued": EventMocQueueOperationQueued(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info,
                    ca_index),
                "OperationExecuted": EventMocQueueOperationExecuted(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info,
                    ca_index),
                "TCMinted": EventMocQueueTCMinted(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info,
                    ca_index),
                "TCRedeemed": EventMocQueueTCRedeemed(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info,
                    ca_index),
                "TPMinted": EventMocQueueTPMinted(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info,
                    ca_index),
                "TPRedeemed": EventMocQueueTPRedeemed(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info,
                    ca_index),
                "TPSwappedForTP": EventMocQueueTPSwappedForTP(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info,
                    ca_index),
                "TPSwappedForTC": EventMocQueueTPSwappedForTC(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info,
                    ca_index),
                "TCSwappedForTP": EventMocQueueTCSwappedForTP(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info,
                    ca_index),
                "TCandTPRedeemed": EventMocQueueTCandTPRedeemed(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info,
                    ca_index),
                "TCandTPMinted": EventMocQueueTCandTPMinted(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info,
                    ca_index),
            }

            d_event[self.contracts_addresses["TC"][ca_index].lower()] = {
                "Transfer": EventTokenTransfer(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info,
                    'TC_{0}'.format(ca_index))
            }

        i = 0
        for tp_addr in self.contracts_addresses['TP']:
            d_event[tp_addr.lower()] = {
                "Transfer": EventTokenTransfer(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info,
                    'TP_{0}'.format(i))
            }
            i += 1

        i = 0
        for ca_addr in self.contracts_addresses['CA']:
            d_event[ca_addr.lower()] = {
                "Transfer": EventTokenTransfer(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info,
                    'CA_{0}'.format(i))
            }
            i += 1

        d_event[self.contracts_addresses["FeeToken"].lower()] = {
            "Transfer": EventTokenTransfer(
                self.options,
                self.connection_helper,
                self.contracts_loaded,
                self.contracts_addresses,
                self.filter_contracts_addresses,
                self.block_info,
                'FeeToken')
        }

        if 'IncentiveV2' in self.contracts_loaded:
            d_event[self.contracts_addresses['IncentiveV2'].lower()] = {
                "ClaimOK": EventOMOCIncentiveV2ClaimOK(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info)
            }

        d_event[self.contracts_addresses['VestingFactory'].lower()] = {
            "VestingCreated": EventOMOCVestingFactoryVestingCreated(
                self.options,
                self.connection_helper,
                self.contracts_loaded,
                self.contracts_addresses,
                self.filter_contracts_addresses,
                self.block_info)
        }

        d_event[self.contracts_addresses['DelayMachine'].lower()] = {
            "PaymentCancel": EventOMOCDelayMachinePaymentCancel(
                self.options,
                self.connection_helper,
                self.contracts_loaded,
                self.contracts_addresses,
                self.filter_contracts_addresses,
                self.block_info),
            "PaymentDeposit": EventOMOCDelayMachinePaymentDeposit(
                self.options,
                self.connection_helper,
                self.contracts_loaded,
                self.contracts_addresses,
                self.filter_contracts_addresses,
                self.block_info),
            "PaymentWithdraw": EventOMOCDelayMachinePaymentWithdraw(
                self.options,
                self.connection_helper,
                self.contracts_loaded,
                self.contracts_addresses,
                self.filter_contracts_addresses,
                self.block_info)
        }

        d_event[self.contracts_addresses['Supporters'].lower()] = {
            "AddStake": EventOMOCSupportersAddStake(
                self.options,
                self.connection_helper,
                self.contracts_loaded,
                self.contracts_addresses,
                self.filter_contracts_addresses,
                self.block_info),
            "CancelEarnings": EventOMOCSupportersCancelEarnings(
                self.options,
                self.connection_helper,
                self.contracts_loaded,
                self.contracts_addresses,
                self.filter_contracts_addresses,
                self.block_info),
            "PayEarnings": EventOMOCSupportersPayEarnings(
                self.options,
                self.connection_helper,
                self.contracts_loaded,
                self.contracts_addresses,
                self.filter_contracts_addresses,
                self.block_info),
            "Withdraw": EventOMOCSupportersWithdraw(
                self.options,
                self.connection_helper,
                self.contracts_loaded,
                self.contracts_addresses,
                self.filter_contracts_addresses,
                self.block_info),
            "WithdrawStake": EventOMOCSupportersWithdrawStake(
                self.options,
                self.connection_helper,
                self.contracts_loaded,
                self.contracts_addresses,
                self.filter_contracts_addresses,
                self.block_info)
        }

        d_event[self.contracts_addresses['VotingMachine'].lower()] = {
            "PreVoteEvent": EventOMOCVotingMachinePreVoteEvent(
                self.options,
                self.connection_helper,
                self.contracts_loaded,
                self.contracts_addresses,
                self.filter_contracts_addresses,
                self.block_info),
            "VoteEvent": EventOMOCVotingMachineVoteEvent(
                self.options,
                self.connection_helper,
                self.contracts_loaded,
                self.contracts_addresses,
                self.filter_contracts_addresses,
                self.block_info),
            "PreVoteStepEvent": EventOMOCVotingMachinePreVoteStepEvent(
                self.options,
                self.connection_helper,
                self.contracts_loaded,
                self.contracts_addresses,
                self.filter_contracts_addresses,
                self.block_info),
            "VoteStepEvent": EventOMOCVotingMachineVoteStepEvent(
                self.options,
                self.connection_helper,
                self.contracts_loaded,
                self.contracts_addresses,
                self.filter_contracts_addresses,
                self.block_info),
            "AcceptedStepEvent": EventOMOCVotingMachineAcceptedStepEvent(
                self.options,
                self.connection_helper,
                self.contracts_loaded,
                self.contracts_addresses,
                self.filter_contracts_addresses,
                self.block_info),
            "UnregisterEvent": EventOMOCVotingMachineUnregisterEvent(
                self.options,
                self.connection_helper,
                self.contracts_loaded,
                self.contracts_addresses,
                self.filter_contracts_addresses,
                self.block_info)
        }

        if 'MocLendingManager' in self.contracts_loaded:
            d_event[self.contracts_addresses['MocLendingManager'].lower()] = {
                "Deposit": EventLendingDeposit(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info),
                "Withdraw": EventLendingWithdraw(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info),
                "AddACtoVault": EventLendingAddACtoVault(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info),
                "RemoveACfromVault": EventLendingRemoveACfromVault(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info),
                "Borrow": EventLendingBorrow(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info),
                "Repay": EventLendingRepay(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info),
                "RepayWithAC": EventLendingRepayWithAC(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info),
                "Liquidate": EventLendingLiquidate(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info),
                "TPInjection": EventLendingTPInjection(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info),
                "OperationQueued": EventLendingOperationQueued(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info),
                "OperationError": EventLendingOperationError(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info),
                "OperationExecuted": EventLendingOperationExecuted(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info),
            }

        # OMOC decentralized oracles
        if 'OracleManager' in self.contracts_addresses:

            d_event[self.contracts_addresses['OracleManager'].lower()] = {
                "OracleRegistered": EventOMOCOracleManagerOracleRegistered(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info),
                "OracleStakeAdded": EventOMOCOracleManagerOracleStakeAdded(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info),
                "OracleSubscribed": EventOMOCOracleManagerOracleSubscribed(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info),
                "OracleUnsubscribed": EventOMOCOracleManagerOracleUnsubscribed(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info),
                "OracleRemoved": EventOMOCOracleManagerOracleRemoved(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info)
            }

            for cp_index, cp_address in enumerate(self.contracts_addresses['CoinPairPrice']):
                coin_pair = getattr(self.contracts_loaded['CoinPairPrice'][cp_index], 'coin_pair', None)
                d_event[cp_address.lower()] = {
                    "PricePublished": EventOMOCCoinPairPricePricePublished(
                        self.options,
                        self.connection_helper,
                        self.contracts_loaded,
                        self.contracts_addresses,
                        self.filter_contracts_addresses,
                        self.block_info,
                        coin_pair,
                        cp_address),
                    "EmergencyPricePublished": EventOMOCCoinPairPriceEmergencyPricePublished(
                        self.options,
                        self.connection_helper,
                        self.contracts_loaded,
                        self.contracts_addresses,
                        self.filter_contracts_addresses,
                        self.block_info,
                        coin_pair,
                        cp_address),
                    "ForcedPriceQueryModeSet": EventOMOCCoinPairPriceForcedPriceQueryModeSet(
                        self.options,
                        self.connection_helper,
                        self.contracts_loaded,
                        self.contracts_addresses,
                        self.filter_contracts_addresses,
                        self.block_info,
                        coin_pair,
                        cp_address),
                    "OracleRewardTransfer": EventOMOCCoinPairPriceOracleRewardTransfer(
                        self.options,
                        self.connection_helper,
                        self.contracts_loaded,
                        self.contracts_addresses,
                        self.filter_contracts_addresses,
                        self.block_info,
                        coin_pair,
                        cp_address),
                    "NewRound": EventOMOCCoinPairPriceNewRound(
                        self.options,
                        self.connection_helper,
                        self.contracts_loaded,
                        self.contracts_addresses,
                        self.filter_contracts_addresses,
                        self.block_info,
                        coin_pair,
                        cp_address),
                    "OracleAutoUnsubscribed": EventOMOCCoinPairPriceOracleAutoUnsubscribed(
                        self.options,
                        self.connection_helper,
                        self.contracts_loaded,
                        self.contracts_addresses,
                        self.filter_contracts_addresses,
                        self.block_info,
                        coin_pair,
                        cp_address)
                }

        # TasksRunner / TaskTriggerOrder: registered last and merged into whatever
        # is already mapped for the address. TasksRunner is also listed in
        # OracleManager as a coin pair, so its address already holds the
        # CoinPairPrice handlers (NewRound / OracleRewardTransfer, which it does
        # emit as a RoundManager); this just adds TaskExecuted on top.
        if 'TasksRunner' in self.contracts_addresses:
            d_event.setdefault(self.contracts_addresses['TasksRunner'].lower(), {})["TaskExecuted"] = \
                EventOMOCTasksRunnerTaskExecuted(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info)

        if 'TaskTriggerOrder' in self.contracts_addresses:
            d_event.setdefault(self.contracts_addresses['TaskTriggerOrder'].lower(), {})["TriggerOrdersReverted"] = \
                EventOMOCTaskTriggerOrderTriggerOrdersReverted(
                    self.options,
                    self.connection_helper,
                    self.contracts_loaded,
                    self.contracts_addresses,
                    self.filter_contracts_addresses,
                    self.block_info)

        return d_event


    def parse_tx_receipt(self, tx_receipt, event_name, log_index=1):

        parse_info = dict()
        parse_info['blockNumber'] = tx_receipt['blockNumber']
        parse_info['hash'] = tx_receipt['hash']
        parse_info['gas'] = tx_receipt['gas']
        parse_info['gasPrice'] = int(tx_receipt['gasPrice'])
        parse_info['gasUsed'] = tx_receipt['gasUsed']
        parse_info['timestamp'] = tx_receipt['timestamp']
        parse_info['createdAt'] = tx_receipt['createdAt']
        parse_info['eventName'] = event_name
        parse_info['logIndex'] = log_index
        # tx fields some handlers need (not 'from'/'to': they would clash with event fields such as Transfer's)
        parse_info['tx_from'] = tx_receipt.get('from')
        parse_info['tx_to'] = tx_receipt.get('to')
        parse_info['tx_input'] = tx_receipt.get('input')

        return parse_info

    def process_logs(self, raw_tx):

        if raw_tx["status"] == 0:
            # reverted by EVM

            collection_tx = self.connection_helper.mongo_collection('operations')

            d_oper = OrderedDict()
            d_oper["blockNumber"] = raw_tx["blockNumber"]
            d_oper["hash"] = raw_tx["hash"]
            d_oper["operId_"] = None
            d_params = dict()
            d_params['hash'] = raw_tx["hash"]
            d_params['blockNumber'] = int(raw_tx["blockNumber"])
            d_params["createdAt"] = raw_tx["createdAt"]
            d_params["lastUpdatedAt"] = datetime.datetime.now()
            d_params['sender'] = raw_tx["from"]
            d_params["recipient"] = raw_tx["from"]
            d_oper["params"] = d_params
            d_oper["operation"] = 'ERROR'
            d_oper["gas"] = raw_tx["gas"]
            d_oper["gasPrice"] = str(raw_tx["gasPrice"])
            d_oper["gasUsed"] = int(raw_tx['gasUsed'])
            gas_fee = d_oper['gasUsed'] * Web3.from_wei(int(raw_tx["gasPrice"]), 'ether')
            d_oper["gasFeeRBTC"] = str(int(gas_fee * self.precision))
            d_oper["status"] = TX_STATUS_REVERT
            d_oper["createdAt"] = raw_tx["createdAt"]
            d_oper["lastUpdatedAt"] = datetime.datetime.now()
            d_oper['from'] = raw_tx["from"]
            d_oper["to"] = raw_tx["to"]

            d_oper["contract"] = self._address_to_contract.get(d_oper["to"].lower(), '')
            if not d_oper["contract"]:
                log.warning("Contract address not recognized. to: {0} hash: {1}".format(
                    d_oper["to"], raw_tx['hash']))

            if d_oper["contract"] not in ['Moc', 'MocQueue', 'TC', 'TP', 'CA', 'FeeToken']:
                log.info("Tx (REVERT) contract is not from Stable Protocol. Tx Hash: {0}".format(raw_tx['hash']))
                return

            collection_tx.find_one_and_update(
                {"hash": d_oper['hash']},
                {"$set": d_oper},
                upsert=True)

            log.info("Tx (REVERT) Tx Hash: {0}".format(raw_tx['hash']))

            return

        if raw_tx["logs"]:
            for tx_log in raw_tx["logs"]:
                log_address = str.lower(tx_log['address'])
                if log_address in self.contracts_log_decoder:
                    try:
                        decoded_event = self.contracts_log_decoder[log_address].decode_log(tx_log)
                    except UnknownEvent:
                        log.error("Skipping. Not known event in ABI. hash: {0} contract: {1} log: {2}".format(
                            raw_tx['hash'], log_address, tx_log))
                        continue
                    if decoded_event['name'] in self.map_events_contracts[log_address]:
                        log_index = tx_log['logIndex']
                        parsed_receipt = self.parse_tx_receipt(raw_tx, decoded_event['name'], log_index=log_index)
                        parsed_event = self.map_events_contracts[log_address][decoded_event['name']]\
                            .parse_event_and_save(
                                parsed_receipt,
                                decoded_event['data']
                            )
                    else:
                        log.warning("Event name not recognized. Event: {0}".format(decoded_event['name']))

    def scan_events_txs(self, task=None):

        start_time = time.time()

        # update block information
        self.update_info_last_block()

        collection_raw_transactions = self.connection_helper.mongo_collection('raw_transactions')
        max_txs = self.options['scan_logs']['max_txs_to_process']
        raw_txs = collection_raw_transactions.find({"processed": False}, sort=[("blockNumber", 1)]).limit(max_txs)

        count = 0
        if raw_txs:
            for raw_tx in raw_txs:
                # update block information
                self.update_info_last_block()

                count += 1
                self.process_logs(raw_tx)

                collection_raw_transactions.find_one_and_update(
                    {"hash": raw_tx["hash"], "blockNumber": raw_tx["blockNumber"]},
                    {"$set": {"processed": True}},
                    upsert=False)

        duration = time.time() - start_time
        log.info("[2. Scan Events Txs] Processed: [{0}] Done! [{1} seconds]".format(count, duration))

    def on_task(self, task=None):
        self.scan_events_txs(task=task)
