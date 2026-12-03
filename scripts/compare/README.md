# Differential test: old vs new indexer image

Checks that a new indexer image (dependency upgrade, refactor) stores **exactly** the same data as the
current one, using a sample of real production transactions. Used to validate the web3 5 → 8 /
Python 3.10 → 3.12 upgrade.

Two layers are tested, each with both images, into separate local DBs:

| Layer | What runs | Compared |
|---|---|---|
| decode | `ScanLogsTransactions` over prod `raw_transactions` (copied as `processed: false`) | old vs new: every collection produced (`event_*`, `operations`, `omoc_operations`…) |
| raw | `index_raw_tx` re-fetching the sample blocks from the node | old vs new, **and** both vs the prod docs |

The decode layer is what production does on day one after a deploy: decode logs stored by the old version.
For the raw layer, differences vs prod that appear for **both** images come from the node or the data
history (e.g. RSK `logIndex` used to be per tx, now per block), not from the code.

## Steps

```bash
# 0. local mongo (nofile: WiredTiger needs >1024 open files with a full prod DB; mongod segfaults otherwise)
docker network create pmtest
docker run -d --name pmtest-mongo --network pmtest -p 127.0.0.1:27117:27017 --ulimit nofile=64000:64000 \
  -v mongo-cmp-data:/data/db mongo:8.0 --replSet rs0 --wiredTigerCacheSizeGB 1
docker exec pmtest-mongo mongosh --eval 'rs.initiate({_id:"rs0",members:[{_id:0,host:"pmtest-mongo:27017"}]})'

# 1. prod data from the nightly hub backup (no load on the hub)
aws s3 cp s3://backups-mongodb-hub/mongodb-hub/daily/<latest>.archive.gz ~/mongo-cmp/
docker run --rm --network pmtest -v ~/mongo-cmp:/d:ro mongo:8.0 mongorestore \
  --uri "mongodb://pmtest-mongo:27017/?replicaSet=rs0" --gzip --archive=/d/<latest>.archive.gz \
  --nsInclude 'roc_v2_mainnet.*' --nsFrom 'roc_v2_mainnet.*' --nsTo 'prod_roc_mainnet.*' --drop

# 2. sample (15 txs per event type, spread across history)
U="mongodb://127.0.0.1:27117/?directConnection=true"
docker run --rm --network host -v $PWD/scripts/compare:/c:ro -v ~/mongo-cmp/out:/out <new-image> \
  python /c/sample.py "$U" prod_roc_mainnet 15 /out/sample.json

# 3. seed: decode DBs get the sampled prod raw txs (processed=false); raw DBs get the vesting list (tx filter)
#    (see the mongosh snippet in the PR, or $out the matching raw_transactions / event_VestingFactory_VestingCreated)

# 4. run each stage with each image (--network host so a node tunnelled on localhost is reachable)
docker run --rm --network host -e NODE_URI=http://localhost:4454 \
  -v $PWD/scripts/compare:/c:ro -v ~/mongo-cmp/out:/out:ro -v $PWD/settings:/settings:ro <image> \
  python /c/run_sample.py logs|raw /settings/production/roc-mainnet/config.json "$U" <db> /out/sample.json

# 5. compare
python compare.py "$U" dec_old dec_new                                    # must print RESULT: IDENTICAL
python compare.py "$U" raw_old raw_new                                    # must print RESULT: IDENTICAL
python compare_raw_prod.py "$U" prod_roc_mainnet sample.json raw_old raw_new  # both must differ from prod equally
```

`run_sample.py` retries node errors like the scheduler does (progress is per block / per tx), so a flaky
public node slows a run down but doesn't skew the result. Check that both runs end with `DONE` and the same
blocks, and that no `No transaction receipt` lines appear (a skipped receipt would show up as a false diff).

Event types with no rows in prod (e.g. `Lending_*`) and events from contract deployments no longer in the
registry are not covered: no image decodes them.
