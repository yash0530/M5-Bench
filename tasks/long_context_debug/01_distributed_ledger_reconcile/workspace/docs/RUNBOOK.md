# LedgerFlow Settlement Operations Runbook

## Epoch Close Procedure

At the end of settlement epoch `E`, operators run the four-stage close pipeline:

1. **Batch Ingestion**: Parse any pending clearing batch files (`ledgerflow.batch`)
   and append balanced local or cross-shard entries to the respective shard journals.
   Late-arriving retries from epoch `E - 1` or `E` may arrive after initial `E + 1`
   entries have already been committed.
2. **Checkpoint Generation**: Call `build_checkpoint(journal, E)` for every shard.
   Verify each emitted `ShardCheckpoint` with `verify_checkpoint` before publishing
   its `checkpoint_digest` to the attestation log.
3. **Cross-Shard Reconciliation**: Run `reconcile_epoch(journals, checkpoints, E, ...)`
   to classify settled transfers, in-flight obligations, reversals, and discrepancies.
4. **Global Audit**: Run `verify_global_conservation(journals, epoch_cutoff=E)` to
   confirm double-entry zero-sum conservation across all shards and currencies.

## Incident Triage Guide

| Symptom | Likely Subsystem | Investigation Check |
| --- | --- | --- |
| `CheckpointDigestError` on replica | `codec.py` / `checkpoint.py` | Check `sort_postings`, `canonical_entry_dict`, and epoch inclusion filter (`e.epoch <= E`) |
| Phantom balance in epoch `E` | `checkpoint.py` | Check whether `seq > cutoff` vs `epoch <= E` leaked an `E+1` entry |
| Reversed epoch-`E` transfer missing at `E` | `reconcile.py` | Confirm `reconcile_epoch` scopes legs to `e.epoch <= E` |
| Unmatched inbound reversal missed | `reconcile.py` | Verify `(transfer_id, is_reversal)` pairs original & reversal legs separately |
| Multi-currency rounding drift | `clearing.py` | Verify `allocate_hamilton` minor-unit conservation |
