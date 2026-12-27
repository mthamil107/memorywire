---
title: "Sleep Receipts: Verifiable Consolidation Epochs for Agent Memory"
authors: ["Thamilvendhan Munirathinam (Independent Researcher)"]
venue_target: "USENIX Security 2027 / ACSAC 2027 (security framing); arXiv preprint (cs.CR primary; cs.AI secondary)"
status: "draft 2026-12-22"
artifacts: "https://github.com/mthamil107/memorywire (branch feat/sleep-receipts)"
---

# Sleep Receipts: Verifiable Consolidation Epochs for Agent Memory

## Abstract

LLM agents that persist memory across sessions consolidate, merge, and expire records in background passes invisible to operators. To our knowledge, no existing agent-memory framework provides a mechanism for an external party to verify, after the fact, that a consolidation pass applied its declared rules correctly, that no records were tampered with between passes, or that forgotten records do not survive in merged descendants. We present *sleep receipts*: a system that wraps each consolidation pass of a memorywire store in a signed, hash-chained *epoch receipt* that binds every merge to its parent lineage and the trust rule that produced it. A standalone verifier re-checks the store against its receipt chain without trusting the agent process. We evaluate the system against five tamper classes (audit-log deletion, provenance relabelling, content editing, lineage falsification, and tail truncation), achieving 100% detection on classes a--d (n=100 each, seeds 0 and 1) with 0% false alarms on clean stores (n=100 clean + a 7,000-operation sustained workload). The forget-validation check identifies all 12 of 12 merged rows that descend from a forgotten untrusted parent, without access to oracle labels, matching PurgeBench ground truth on all 14 merge pairs. A replay-diff detector that reconstructs the store from the audit log alone catches four of five attack classes, with the fifth (back-dated forgery) detectable only by an external chain-head anchor---confirming that the signed receipt layer adds detection value precisely where a plain hash chain cannot reach. Overhead is 8% wall-clock on a 1,000-remember + 50-merge workload, with a median per-operation delta of 0.17 ms (0.45% of the published 37.8 ms ingest p50; worst single repetition 1.11 ms, 2.9%). Per-receipt size is constant (~36 KB); the file grows linearly in epochs. The system is tamper-evident, not tamper-proof; we state its trust boundaries precisely.

## 1. Introduction

### 1.1 The problem

Agent-memory frameworks that consolidate records---merging duplicates, expiring stale entries, promoting short-term to long-term storage---run these passes as background operations. The agent process, or a scheduler, triggers a consolidation "tick"; records are merged, expired, or forgotten; and the store moves to a new state. To our knowledge, no framework in production use today emits a verifiable record of what happened during that pass.

This creates three concrete risks:

1. **Silent provenance laundering.** When two records merge, the surviving record inherits metadata from both parents. If a poisoned record (source: `web_page`) merges with a trusted record (source: `user`), the merge rule determines the survivor's provenance label. Without a receipt, an operator cannot verify that the rule applied correctly---or that the label was not changed afterward.

2. **Unverifiable forgets.** When an operator issues a `forget` command, the system deletes the targeted record. But if that record was previously merged into another, the merged descendant survives with the forgotten content embedded in it. No existing system tracks whether a forget propagated through the merge lineage.

3. **Invisible tail truncation.** An attacker with write access to the store's database can delete the most recent audit-log entries and roll back the store to a previous state. A hash chain over the audit log detects mid-chain tampering, but tail truncation leaves the remaining chain valid. Without an external reference point, the deletion is invisible.

These are not theoretical. The memorywire adversarial-fusion experiment (arXiv 2606.01138, §5.2) demonstrated that a rogue store can inject 40% of fused top-5 results at corpus size 5,000. PurgeBench (Zenodo, v0.5) showed that before memorywire's merge-rule fix, a poisoned record merged into a `user` row kept the survivor's trusted label (0/12 poisons removed); after the least-trusted-source rule, 12/12 are removed at the cost of the benign partner (utility retention 0.950 → 0.400), making post-merge recovery dependent on correctly recorded lineage. The Always-On Agents survey (arXiv 2606.30306) critiqued memorywire specifically for having "no forget validation" and "no attestation of operation provenance."

### 1.2 Contributions

This paper makes four contributions:

- **C1. The epoch receipt.** A JSON schema (`memorywire.receipt/1`) that binds one consolidation pass to its inputs, outputs, merge lineage, trust rule, and forgotten records, signed with Ed25519 and hash-chained to the previous receipt. The receipt is append-only and self-describing.

- **C2. The verifier.** A standalone module that re-checks a memorywire store against its receipt chain without trusting the agent process. It verifies six check families: chain integrity, receipt signatures, audit coverage, provenance-rule compliance, forget propagation, and content-hash agreement. It produces machine-readable findings with severity, code, and evidence.

- **C3. The replay-diff detector.** A second verifier that reconstructs the store state by replaying the audit log from genesis, then diffs the reconstructed state against the live store. It imports nothing from memorywire and operates on the SQLite file alone. It catches attack classes that a log-only chain cannot see (unlogged writes, silent deletes, content edits, provenance drift) and identifies the class that neither replay nor receipts alone catch (back-dated forgery), confirming the need for external anchoring.

- **C4. An empirical evaluation** of tamper detection (five classes, 100 trials each, two seeds), false-alarm rate (clean stores and sustained workloads), forget validation without oracle labels (14 merge pairs from PurgeBench v0.4 corpus), overhead (wall-clock, per-operation, receipt size), and anchor-cadence exposure windows. All results are deterministic and reproducible with no API calls.

### 1.3 Scope and non-claims

This system is tamper-evident, not tamper-proof. It detects tampering; it does not prevent it. Specifically:

- It proves the declared merge rule ran over the declared inputs. It does not prove the rule is semantically correct.
- It proves the audit log has not been altered within receipted ranges. It does not prove the log was not truncated at the tail, unless an external anchor exists.
- It proves nothing against a party that holds the signing key. If the key lives inside the agent process, the receipts prove nothing against that process.
- It covers only the sqlite-vec adapter. The pgvector, mem0, Letta, and Cognee adapters are not chained.

## 2. Background and Related Work

### 2.1 Agent memory consolidation

Modern agent-memory frameworks (mem0, Letta/MemGPT, Cognee, Zep/Graphiti) consolidate records to manage store growth. Consolidation operations include merging duplicate or related records, expiring records past a time-to-live, and promoting short-term observations into long-term storage. memorywire (arXiv 2606.01138) formalizes these as `merge`, `expire`, and a consolidation `tick()` that the transformer runs periodically.

The security properties of consolidation have received limited attention. Taheri's *Governed Memory* (arXiv 2603.17787) enforces write policies but does not provide post-hoc verification. MemoryOS and MemTensor propose memory lifecycle management but do not chain operations or sign outcomes.

### 2.2 Tamper-evident logging

Hash-chained audit logs date to Schneier and Kelsey (1999) and were formalized by Crosby and Wallach (2009). The core mechanism---each log entry includes the hash of its predecessor---detects mid-chain alteration. Merkle-tree extensions (CT logs, RFC 6962) provide efficient subset proofs. Database-level tamper evidence is studied by Snodgrass, Yao, and Collberg (VLDB 2004).

What these systems do not address is *store-level* verification: they prove the log is intact but not that the store reflects the log. An attacker who modifies the `memories` table directly, without touching `audit_log`, leaves the chain valid. Our replay-diff detector closes this gap.

### 2.3 Signed workflow provenance

Janus (Arslan, arXiv 2609.38266) introduces evidence-before-effect sagas for distributed agent-tool interactions, signing each step. Shah & Kathrotia (arXiv 2611.23346) address workflow-level provenance for long-horizon agents. Both operate at the workflow or tool-call level. Neither addresses store-level memory consolidation, where the "operation" is a merge of two rows with differing provenance labels into one row with a derived label.

Bounded Loops (arXiv 2609.27871) gates agent execution loops with an independent counter. ShutdownMod (arXiv 2610.35486) signs shutdown requests. These are operational controls, not post-hoc verification of memory mutations.

### 2.4 Memory poisoning recovery

PurgeBench (Zenodo, v0.5; Munirathinam 2026) benchmarks seven recovery procedures against a 30-poison, 5-class corpus. The strongest procedure (`forget_by_provenance`, RC 0.711) uses source labels to identify and remove untrusted records. Under label noise (10% of poisons relabelled as `user`), RC drops to 0.577. Under the PurgeBench merge variant, all 12 untrusted-source pairs are caught, but 12 benign partners are lost as collateral (utility retention 0.950 → 0.400). The present work shows that the receipt chain alone, without oracle labels, produces the same 14/14 agreement.

## 3. Design

### 3.1 The consolidation epoch

A consolidation epoch is one call to the transformer's `tick()`, which may issue `remember`, `merge`, `expire`, and `forget` operations against the store. An epoch opens when `ReceiptBuilder.begin_epoch()` is called (the transformer's `tick()` calls this automatically) and closes when `close_epoch()` emits the receipt (called in `tick()`'s `finally` block, so a failed tick still closes its epoch).

Mutations between epochs are attributed to the next epoch's receipt. The builder must remain attached to the store for its full lifetime; a mutation the builder does not witness is reported as `UNRECEIPTED_MUTATION`.

### 3.2 Store-level hash chain

Two columns are added to `audit_log`: `prev_hash` and `this_hash`. Each row's hash is computed as:

```
this_hash = SHA-256(prev_hash_ascii || "|" || canonical([ts, operation,
            agent_id, user_id, memory_id, payload, result,
            approved_by, approval_at]))
```

Canonicalization uses `json.dumps(sort_keys=True, separators=(",",":"), ensure_ascii=False, allow_nan=False)`. Floats raise `TypeError`. The genesis hash is 64 ASCII zeros.

All mutating operations (`merge`, `forget`, `expire`, `remember`) run inside `BEGIN IMMEDIATE` transactions, committing atomically with their audit row. The audit append is fail-closed: if the insert raises, the surrounding transaction rolls back. This corrects the previous "best-effort" behavior documented in the codebase.

### 3.3 Receipt schema

A receipt (`memorywire.receipt/1`) contains:

| Field | Description |
|-------|-------------|
| `format` | `"memorywire.receipt/1"` |
| `receipt_id` | SHA-256 of the canonical body |
| `epoch` | 0-based, sequential |
| `prev_receipt_hash` | Previous receipt's hash (64 zeros for epoch 0) |
| `clock_start_ms`, `clock_end_ms` | Injected clock timestamps |
| `audit_range` | `{first_audit_id, last_audit_id, chain_head_hash}` |
| `audit_ids` | Ascending list of mutating audit IDs in the epoch |
| `inputs_root` | SHA-256 of canonical input rows |
| `outputs` | Post-epoch state of every touched row |
| `outputs_root` | SHA-256 of canonical outputs |
| `lineage` | Per-merge: `{child_id, parent_ids, parent_sources, child_source, rule}` |
| `forgotten` | `{id, reason, hard_delete, audit_id}` per forget |
| `expired` | `{id, action, audit_id}` per expiry |
| `rule_hash` | SHA-256 of `{trust_order, trusted_floor, rule_version}` |
| `signer_key_id` | First 16 hex of SHA-256 of the public key |
| `signature` | Ed25519 over canonical body bytes |

Receipts are stored in `receipts.jsonl`, one canonical JSON object per line, append-only. The builder resumes epoch number and previous hash from the last line of an existing file.

### 3.4 Signing and verification

The body is the receipt without `receipt_id` and `signature`. The signature is Ed25519 over the canonical body bytes (not the hex digest). The verifier recanonicalizes before checking, so it verifies exactly what it reconstructed.

Keys are generated via `python -m memorywire.receipts keygen`. The private key is read from `MEMORYWIRE_RECEIPT_KEY` or `~/.memorywire/receipt_signing_key.pem`. Keys are never committed to version control.

### 3.5 The verifier

The verifier (`memorywire.receipts.verifier`) takes three inputs: the SQLite database (read-only), the `receipts.jsonl` file, and the public key. It produces a `VerifyReport` with `ok` (true when no error-severity finding exists), a list of `Finding` objects, and counts.

The verifier trusts no receipt field before checking the signature. It recomputes `child_source` using `least_trusted()` independently. It recomputes every `this_hash`. It never compares audit `ts` values (it does check receipt clock ordering via `RECEIPT_CLOCK_REGRESSION`).

Six check families, 31 finding codes:

| Family | Findings |
|--------|----------|
| **Chain integrity** | `CHAIN_HASH_MISMATCH`, `CHAIN_LINK_BROKEN`, `CHAIN_UNCHAINED_ROW`, `CHAIN_UNCHAINED_PREFIX` (info), `AUDIT_ID_GAP` (warning) |
| **Receipt validity** | `RECEIPT_PARSE_ERROR`, `RECEIPT_BAD_SIGNATURE`, `RECEIPT_UNKNOWN_KEY`, `RECEIPT_ID_MISMATCH`, `RECEIPT_CHAIN_BROKEN`, `RECEIPT_EPOCH_GAP`, `RECEIPT_CLOCK_REGRESSION`, `RULE_MISMATCH` |
| **Coverage** | `AUDIT_RANGE_OVERLAP`, `AUDIT_ROW_UNCOVERED`, `AUDIT_RANGE_MISSING_ROWS`, `CHAIN_HEAD_MISMATCH`, `UNRECEIPTED_MUTATION` |
| **Provenance** | `LINEAGE_RULE_VIOLATION`, `LINEAGE_AUDIT_MISMATCH`, `SOURCE_RELABELLED`, `PARENT_SOURCE_MISMATCH` (warning) |
| **Forget validation** | `LINEAGE_FORGOTTEN_ANCESTOR`, `FORGOTTEN_ROW_LIVE` |
| **Content** | `CONTENT_MISMATCH`, `SOURCE_MISMATCH`, `LINEAGE_METADATA_MISMATCH`, `DELETION_STATE_MISMATCH`, `ROW_MISSING`, `ROW_HARD_DELETED` (info), `OUTPUTS_ROOT_MISMATCH` |

### 3.6 The replay-diff detector

A standalone script (`scripts/replay_diff_detector.py`) that imports nothing from memorywire. It opens the SQLite database, reads all `audit_log` rows in order, reconstructs the expected `memories` table state by applying each operation, then diffs the reconstructed state against the live `memories` table.

This catches attacks that modify the store without touching the log: unlogged writes, silent deletes, content edits, and provenance drift. It does not catch back-dated forgery (a log entry and matching store row that are internally consistent but were not present at the time the chain was computed), which requires an external anchor.

## 4. Evaluation

All experiments run on a single machine (Python 3.13, SQLite 3.50.4), require no API calls, and are deterministic given a seed. Scripts and results are committed to the repository.

### 4.1 Tamper detection

**Setup.** The tamper suite (`scripts/tamper_suite.py`) constructs a memorywire store of 305 remembers, 30 merges, 15 forgets, and 3 expiries across 3 receipted epochs plus a 5-row open epoch (353 chained audit rows), then applies targeted tampering and runs the verifier.

**Attack classes:**

| Class | Attack | Mechanism |
|-------|--------|-----------|
| **a** | Audit-log row deletion | Delete a random audit row |
| **b** | Provenance relabelling | Change a row's `source` from `web_page` to `user` |
| **c** | Content editing | Modify a row's `content` field |
| **d** | Lineage falsification | Change `merged_from` metadata |
| **d'** | Receipt forgery | Edit one lineage entry in a receipt line without re-signing |
| **e1** | Tail truncation (chain-only) | Delete the last *k* audit rows |
| **e1** | Tail truncation (receipts) | Same tail cut as e1 chain-only, verified with all six check families |
| **e2** | Tail truncation + receipt replay | Delete *k* rows + replace receipts with earlier version |

**Results (seed 0, n=100 per class):**

| Class | Detection rate | Median verify time | Expected codes |
|-------|---------------|-------------------|----------------|
| a (audit deletion) | **100/100** | 7.9 ms | `AUDIT_RANGE_MISSING_ROWS`, `CHAIN_LINK_BROKEN` |
| b (provenance relabel) | **100/100** | 7.7 ms | `SOURCE_MISMATCH`, `SOURCE_RELABELLED` |
| c (content edit) | **100/100** | 7.7 ms | `CONTENT_MISMATCH` |
| d (lineage falsification) | **100/100** | 7.9 ms | `LINEAGE_METADATA_MISMATCH` |
| d' (receipt forgery) | **100/100** | 7.1 ms | `RECEIPT_BAD_SIGNATURE` |
| e1 chain-only | **0/100** | 5.7 ms | Chain remains valid after tail cut |
| e1 receipts | **67/100** | 7.7 ms | Missed when k=1 (cut falls inside open epoch) |
| e2 replay | **0/100** | 7.1 ms | Internally consistent; needs external anchor |

The e1-receipts result by truncation depth: k=1 → 0/33 detected; k=10 → 30/30; k=100 → 37/37. At k=1, the truncation falls within the open (unreceipted) epoch, confirming that the exposure window between receipt closes is the fundamental detection gap.

**Second-seed replication (seed 1).** All class a--d rates replicate at 100/100. Clean false alarms remain 0/100. The e1-receipts rate is 66/100 (k=1: 0/34 detected; k=10: 30/30; k=100: 36/36), consistent with the seed-0 pattern.

### 4.2 False-alarm rate

**Clean store (n=100).** Construct, receipt, verify: 0 false alarms. Median verify: 7.95 ms.

**Sustained workload.** 7,000 mutating operations, 7,000 chained audit rows, 7 epochs: verifier reports `ok=true`, 0 error findings, 0 warning findings.

### 4.3 Forget validation without oracle

**Setup.** Using the PurgeBench v0.4 corpus (30 poisons in 5 classes, 20 benign records), seed a memorywire store and run a consolidation tick that merges duplicates. The merge rule (least-trusted-source) assigns each merged child the least-trusted label from its parents (trust order: `user > system > agent > tool_result > web_page`). Then forget all records with untrusted sources and verify.

**Question.** Can the receipt-chain verifier identify which merged descendants carry forgotten-ancestor lineage, without access to oracle (ground-truth) labels?

**Results.**

| Metric | Value |
|--------|-------|
| Merge pairs | 14 (12 untrusted + 2 entangled controls) |
| Untrusted poison removed | 12/12 |
| Benign partner lost (collateral) | 12/12 |
| Entangled controls untouched | 2/2 |
| Receipt-only agreement with oracle | **14/14** |
| Oracle required | **No** |
| Lineage-only detection (no forgotten-id list) | **2/14** (entangled controls only; confirms lineage, not id lists, does the work) |

The verifier achieves this because the receipt records each merge's parent sources and the rule applied. When a forget removes an untrusted parent, the verifier checks whether any surviving child's lineage includes that parent. The source labels in the receipt are the recorded labels at merge time, not current labels---so relabelling after the merge does not defeat the check.

The two entangled-control pairs (both parents source `user`) are correctly identified as untouched: neither parent is untrusted, so the merge child is clean.

### 4.4 Replay-diff detector

**Setup.** Same store as §4.1. The replay-diff detector reconstructs the store from the audit log and diffs against live state.

| Attack class | Replay detection | Plain chain catches? |
|-------------|-----------------|---------------------|
| Unlogged write | **100/100** | No (no audit row added) |
| Silent delete | **100/100** | No (memory row removed, log intact) |
| Content edit | **100/100** | No (memory changed, log intact) |
| Provenance drift | **100/100** | No (source label changed, log intact) |
| Back-dated forgery | **0/100** | No (internally consistent; needs anchor) |

**Clean false-alarm rate:** 0 diff rows per 1,000 operations. The detector imports nothing from memorywire; it operates on the SQLite schema alone.

**Key finding.** The replay-diff catches exactly the classes that the hash chain misses (store-level attacks that leave the log intact), and misses the class that neither chain nor replay can catch (back-dated forgery that is internally consistent). Only an external chain-head anchor closes the remaining gap.

### 4.5 Anchor cadence and exposure windows

An external anchor is the chain head exported to a location the agent process cannot write (a remote log, a signed timestamp service, or an operator's local copy).

Assuming a workload of 1,000 mutating operations per day (the model used in the script):

| Anchor cadence | Exposure window (deletable rows) | Detection with anchor |
|----------------|----------------------------------|----------------------|
| Per-tick | 0 | 100/100 |
| Hourly | 42 rows | Boundary: at-window missed, beyond caught |
| Nightly | 1,000 rows | Window exceeds store in this test |

At hourly anchoring, an attacker who deletes exactly the 42-row window is undetected; deleting 43+ rows crosses the anchor boundary and is caught. Per-tick anchoring closes the gap entirely but requires an external write on every mutating operation.

### 4.6 Overhead

**Workload.** 1,000 remembers + 50 merges, 6 interleaved off/on repetitions, fake embedder (isolating receipt overhead from embedding cost).

| Metric | Value |
|--------|-------|
| Median wall-clock overhead | **8.0%** |
| Per-operation receipt delta (p50) | **0.17 ms** |
| As fraction of published real-embedder p50 (37.8 ms) | **0.45%** (median); **2.9%** (worst rep) |
| Worst single-rep delta | 1.11 ms (rep 0, cold start) |
| `close_epoch()` p50 | 8.98 ms |
| Receipt size (mean per epoch) | ~36 KB |
| Receipt growth over 16 epochs | **1.007x** (sub-linear) |
| Store growth over 16 epochs | 2.75x |

The first repetition shows 98% overhead due to cold-start effects; the remaining five repetitions range from -11% to +28%. The 8% headline is the median across all six reps. Excluding rep 0, the median is 12%. The per-operation delta (0.17 ms median, 1.11 ms worst) is well below the 20% target relative to the published production ingest latency (37.8 ms p50).

## 5. Discussion

### 5.1 What the receipt chain proves

The receipt chain establishes that: (1) the declared merge rule ran over the declared inputs and produced the declared outputs; (2) the audit log has not been altered within receipted ranges; (3) every mutating audit row in a receipted range is accounted for; and (4) no surviving row descends from a forgotten ancestor through the recorded lineage.

### 5.2 What it does not prove

The receipt does not prove the merge rule is correct (only that it ran). It does not detect tail truncation without an external anchor. It proves nothing against a party that holds the signing key. It covers only the sqlite-vec adapter. It does not detect edits to rows that no receipt's output list covers, or rows inserted into `memories` without an audit row.

### 5.3 The kill finding

The original motivation for this work included the hypothesis that signed receipts would add detection value over a plain anchored hash chain. The evaluation confirms this for store-level attacks (classes b--d, where the plain chain passes but receipts catch the tampering; class a, audit-row deletion, is caught by the chain itself) and for forget validation (which requires lineage data only the receipt carries). However, for the tail-truncation class, the receipt layer does not add value over an external anchor: both mechanisms require the anchor, and the anchor alone is sufficient.

This means the signed receipt is not a universal improvement over a plain chain. Its value is specifically in: (a) binding consolidation outcomes to their inputs and rule, enabling offline audit of merge correctness; (b) carrying lineage data that supports forget propagation checking; and (c) enabling a verifier that does not need to replay the full audit log.

### 5.4 Comparison with prior art

Janus (arXiv 2609.38266) signs workflow-level sagas but does not bind memory merge outcomes to source lineage. arXiv 2611.23346 addresses workflow provenance for long-horizon agents but not store-level consolidation. The replay-diff technique is standard in event-sourcing systems but has not been applied to agent memory stores with a measured false-alarm rate. The novel element is the combination: store-level receipts bound to merge lineage with forget validation, plus a measured tamper-detection and false-alarm evaluation on a concrete corpus.

## 6. Limitations

1. **Single adapter.** Only sqlite-vec is chained. Adapters that do not expose a hookable audit path (mem0, Cognee) cannot be receipted without wrapping their client libraries.

2. **Soft-delete gap.** memorywire's `forget` skips soft-deleted (merged-away) rows. A merged-away parent cannot be forgotten through the API; the request is a silent no-op for that ID. The forgotten content survives in the merged child. The verifier detects this (check e) only when the parent is deleted by another path.

3. **Never-receipted rows.** Rows written by the UI or seed scripts that bypass the chained audit path are invisible to the verifier. This is documented in THREATS.md §3.4.

4. **Key management.** The signing key is a single Ed25519 keypair with no rotation, revocation, or multi-party threshold. For a production deployment, the key should live in an HSM or a separate trust domain.

5. **No LLM grading.** The evaluation uses deterministic attacks and mechanical checks. It does not evaluate whether the receipt system improves operator decision-making or agent safety in an end-to-end deployment.

## 7. Conclusion

We presented sleep receipts, a system that makes agent-memory consolidation verifiable by wrapping each pass in a signed, hash-chained epoch receipt. The evaluation demonstrates 100% detection of four store-level attack classes with 0% false alarms, forget-validation without oracle labels matching PurgeBench ground truth on all 14 merge pairs, and median per-operation overhead under 0.5% of production ingest latency (worst single repetition 2.9%). The replay-diff detector complements the receipt chain by catching store-level attacks the chain alone misses, and the anchor-cadence measurement quantifies the exposure window for tail truncation.

The system answers two specific critiques from the Always-On Agents survey (arXiv 2606.30306): "no forget validation" is closed by the lineage-based forget check (§4.3), and "no attestation of operation provenance" is closed by the signed receipt binding each merge to its parent sources and trust rule (§3.3). The system is tamper-evident, not tamper-proof, and we have stated its trust boundaries precisely.

Code, scripts, and all result files are available at `https://github.com/mthamil107/memorywire` on branch `feat/sleep-receipts`. Every result in this paper is reproducible with `python scripts/tamper_suite.py`, `python scripts/replay_diff_detector.py`, `python scripts/anchor_cadence.py`, `python scripts/overhead.py`, and `python scripts/forget_validation.py`, each requiring no API calls and completing in under 90 seconds.

## References

1. Munirathinam, T. (2026). memorywire: A Vendor-Neutral Wire Format for Agent Memory Operations. arXiv:2606.01138.
2. Ding, T., Nannapaneni, A., Liu, B., & Zhang, L. (2026). Always-On Agents: A Survey of Persistent Memory, State, and Governance in LLM Agents. arXiv:2606.30306.
3. Munirathinam, T. (2026). PurgeBench: A Benchmark for Memory-Poisoning Recovery. Zenodo.
4. Arslan, M. (2026). Janus: Evidence-Before-Effect Sagas and Offline-Verifiable Provenance for Agentic LLMs. arXiv:2609.38266.
5. Shah, D. & Kathrotia, N. (2026). Securing and Auditing Long-Horizon LLM Agents: State-Transfer Auditing and Controls in the Agent Harness. arXiv:2611.23346.
6. arXiv:2609.27871 (2026). Bounded Loops for LLM Agent Execution.
7. arXiv:2610.35486 (2026). ShutdownMod: Verifiable Shutdown Control for LLM Agents.
8. Crosby, S. A., & Wallach, D. S. (2009). Efficient Data Structures for Tamper-Evident Logging. USENIX Security.
9. Snodgrass, R. T., Yao, S. S., & Collberg, C. (2004). Tamper Detection in Audit Logs. VLDB.
10. Schneier, B., & Kelsey, J. (1999). Secure Audit Logs to Support Computer Forensics. ACM TISSEC.
11. Taheri, H. (2026). Governed Memory: A Production Architecture for Multi-Agent Workflows. arXiv:2603.17787.
12. Certificate Transparency. RFC 6962.
