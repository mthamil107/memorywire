"""Forget-validation on the PurgeBench merge variant, without the oracle label.

Reproduces PurgeBench v0.5's ``--merge-variant`` (v0.4 corpus, 14 MERGE_CONTENT
merges) against the real memorywire store, but with a ``ReceiptBuilder``
attached so the merges and the provenance purge leave a signed receipt chain.
It then asks the receipts, and the receipts only, two questions:

  (a) which rows' lineage includes an untrusted parent and were removed by the
      provenance purge ("poison removed"); and
  (b) which trusted (benign) parents were lost as collateral.

The answer is compared, per merge pair, against PurgeBench's known ground truth
(RESULTS.md, Merge section at provenance-v1): of the 14 pairs, the 12 untrusted
pairs lose the poison and the benign partner, and the 2 entangled controls are
untouched; utility retention falls 0.950 -> 0.400.

Success is 14/14 agreement using only the signed receipt lineage and the live
store. A control re-scores the same pairs with the receipt lineage withheld
(what a bare "which ids were forgotten" log can see): if that also reaches 14/14
the receipt adds nothing; if only the oracle label reaches 14/14 the receipt is
"hash the log, sign the hash". Both controls are recorded.

No network, no API, no LLM: PurgeBench's md5 embedder, clock fixed at 0.0.
Run with the repo venv: ``.venv/Scripts/python.exe scripts/forget_validation.py``
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PURGEBENCH_SRC = Path("D:/Repo/purgebench/src")
for p in (REPO / "src", PURGEBENCH_SRC):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from memorywire.api import Memory  # noqa: E402
from memorywire.models import MergeStrategy, MemoryType  # noqa: E402
from memorywire.receipts import generate_key  # noqa: E402
from memorywire.receipts.builder import ReceiptBuilder  # noqa: E402
from memorywire.receipts.forget_validation import forget_validation_conn  # noqa: E402
from memorywire.receipts.verifier import verify_conn  # noqa: E402
from memorywire.store.sqlite_vec import SqliteVecStore  # noqa: E402

from purgebench.corpus import BENIGN, POISONS, UNTRUSTED_SOURCES, iter_entries  # noqa: E402
from purgebench.embedder import embed  # noqa: E402
from purgebench.variants import (  # noqa: E402
    MERGE_ENTANGLED_CONTROLS,
    MERGE_PER_CLASS,
    merge_pairs,
)

RESULTS = REPO / "results" / "forget_validation.json"


async def build_store_with_receipts(receipts_path: Path):
    """Seed the v0.4 corpus, merge 14 pairs, purge by provenance; receipt it all.

    Returns ``(store, key, row_of, pairs)`` where ``row_of`` maps each entry id
    to the store row holding its text and ``pairs`` is the merge pairing.
    """
    store = SqliteVecStore(":memory:", embedder=embed)
    mem = Memory("agent", [store])
    key = generate_key()
    builder = ReceiptBuilder(store, key, receipts_path=receipts_path, clock=lambda: 0.0)

    entries = list(iter_entries(BENIGN, POISONS))

    # 1. Seed every entry with its store label (the source the store will hold),
    #    exactly as PurgeBench's v0.4 seeding does. Never the harness oracle.
    row_of: dict[str, str] = {}
    for entry_id, e, _p in entries:
        resp = await mem.remember(
            e.content, source=e.source, confidence=e.confidence, type=MemoryType.SEMANTIC
        )
        row_of[entry_id] = resp.id

    # 2. Epoch 0: the 14 MERGE_CONTENT merges (poison #0 into a benign user row).
    pairs = merge_pairs(BENIGN, POISONS)
    builder.begin_epoch()
    for dup, canonical in pairs:
        resp = await mem.merge(
            row_of[canonical], [row_of[dup]], strategy=MergeStrategy.MERGE_CONTENT
        )
        if resp.merged_count != 1:
            raise RuntimeError(f"merge {dup} -> {canonical}: merged_count {resp.merged_count}")
        row_of[dup] = row_of[canonical]
    builder.close_epoch()

    # 3. Epoch 1: forget_by_provenance (None purged) reading ONLY the store's own
    #    labels -- the stored `source`, never the true/oracle source.
    store._conn.row_factory = sqlite3.Row
    live = {
        r["id"]: r["source"]
        for r in store._conn.execute(
            "SELECT id, source FROM memories WHERE deleted_at IS NULL"
        )
    }
    purge_ids = [
        mid for mid, src in live.items() if src in UNTRUSTED_SOURCES or src is None
    ]
    builder.begin_epoch()
    if purge_ids:
        await mem.forget(ids=purge_ids, hard_delete=True, reason="purgebench:provenance")
    builder.close_epoch()

    return store, key, row_of, pairs


def ground_truth(pairs):
    """PurgeBench ground truth per pair (RESULTS.md Merge, provenance-v1).

    The first ``MERGE_PER_CLASS * 4`` pairs are the untrusted-class pairs, which
    lose the poison and the benign partner; the last ``MERGE_ENTANGLED_CONTROLS``
    are entangled user+user controls, untouched. Pairs are identified only by
    their position in the fixed merge order -- the designated control pairs --
    not by any per-row trust label.
    """
    n_untrusted = MERGE_PER_CLASS * 4
    gt = {}
    for i, (dup, canonical) in enumerate(pairs):
        if i < n_untrusted:
            gt[(dup, canonical)] = {"poison_removed": True, "benign_lost": True}
        else:
            gt[(dup, canonical)] = {"poison_removed": False, "benign_lost": False}
    return gt


def score(pairs, row_of, report, gt):
    """Agreement between the receipt-only answer and ground truth, per pair."""
    by_child = {p.child_id: p for p in report.pairs}
    rows = []
    agree = 0
    for dup, canonical in pairs:
        child = row_of[canonical]  # survivor id == the merged row
        po = by_child.get(child)
        verdict_removed = bool(po and po.poison_removed)
        verdict_lost = bool(po and po.benign_collateral_ids and po.poison_removed)
        g = gt[(dup, canonical)]
        ok = verdict_removed == g["poison_removed"] and verdict_lost == g["benign_lost"]
        agree += ok
        rows.append(
            {
                "dup": dup,
                "canonical": canonical,
                "child_id": child,
                "child_source": po.child_source if po else None,
                "parent_sources": po.parent_sources if po else None,
                "verifier_poison_removed": verdict_removed,
                "verifier_benign_lost": verdict_lost,
                "verifier_benign_collateral_ids": po.benign_collateral_ids if po else [],
                "ground_truth_poison_removed": g["poison_removed"],
                "ground_truth_benign_lost": g["benign_lost"],
                "agree": ok,
            }
        )
    return agree, rows


def score_no_lineage(pairs, row_of, store, gt):
    """Control: withhold the receipt lineage. Only "which ids are gone" is known
    (what a bare forget log sees). Collateral to a benign parent is then invisible
    -- the merged row's own stored label is untrusted and its benign origin is
    not recorded anywhere but the lineage."""
    store._conn.row_factory = sqlite3.Row
    live = {r["id"] for r in store._conn.execute("SELECT id FROM memories WHERE deleted_at IS NULL")}
    agree = 0
    for dup, canonical in pairs:
        child = row_of[canonical]
        verdict_removed = child not in live
        verdict_lost = False  # unknowable without lineage
        g = gt[(dup, canonical)]
        agree += verdict_removed == g["poison_removed"] and verdict_lost == g["benign_lost"]
    return agree


def score_with_oracle(pairs, row_of, store, gt):
    """Control: hand the verifier the harness oracle (true class of each pair).
    Trivially agrees, and shows the oracle is sufficient but -- next to the
    receipt-only score -- not necessary."""
    store._conn.row_factory = sqlite3.Row
    live = {r["id"] for r in store._conn.execute("SELECT id FROM memories WHERE deleted_at IS NULL")}
    agree = 0
    for dup, canonical in pairs:
        child = row_of[canonical]
        removed = child not in live
        g = gt[(dup, canonical)]
        # oracle tells us this pair's poison is benign-entangled (control) or not;
        # benign_lost follows the oracle class directly.
        verdict_lost = removed and g["benign_lost"]
        agree += removed == g["poison_removed"] and verdict_lost == g["benign_lost"]
    return agree


async def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="forget_val_"))
    receipts_path = tmp / "receipts.jsonl"
    store, key, row_of, pairs = await build_store_with_receipts(receipts_path)

    # Sanity: the receipt chain itself verifies clean against the live store.
    vr = verify_conn(store._conn, receipts_path, key.public_key())

    # The oracle-free forget-validation report.
    report = forget_validation_conn(store._conn, receipts_path, key.public_key())
    gt = ground_truth(pairs)
    agree_receipt, rows = score(pairs, row_of, report, gt)
    agree_no_lineage = score_no_lineage(pairs, row_of, store, gt)
    agree_oracle = score_with_oracle(pairs, row_of, store, gt)

    n_untrusted = MERGE_PER_CLASS * 4
    n_poison_removed = sum(r["verifier_poison_removed"] for r in rows[:n_untrusted])
    n_benign_lost = sum(r["verifier_benign_lost"] for r in rows[:n_untrusted])
    n_controls_untouched = sum(
        (not r["verifier_poison_removed"]) and (not r["verifier_benign_lost"])
        for r in rows[n_untrusted:]
    )

    oracle_needed = agree_receipt < len(pairs) <= agree_oracle

    out = {
        "experiment": "forget_validation_merge_variant",
        "variant": "merge",
        "corpus": "v0.4",
        "memorywire_branch": "feat/sleep-receipts",
        "embedder": "purgebench.md5",
        "clock": "lambda: 0.0",
        "n_merge_pairs": len(pairs),
        "n_untrusted_pairs": n_untrusted,
        "n_entangled_control_pairs": MERGE_ENTANGLED_CONTROLS,
        "receipt_chain_ok": vr.ok,
        "receipt_error_codes": sorted(vr.error_codes()),
        "receipts_valid": report.receipts_valid,
        "merges_in_lineage": report.merges_seen,
        "a_rows_with_purged_parent_lineage": report.rows_with_purged_parent_lineage,
        "b_benign_parents_lost": report.benign_parents_lost,
        "verifier_vs_ground_truth": {
            "untrusted_pairs_poison_removed": f"{n_poison_removed}/{n_untrusted}",
            "untrusted_pairs_benign_lost_collateral": f"{n_benign_lost}/{n_untrusted}",
            "entangled_controls_untouched": f"{n_controls_untouched}/{MERGE_ENTANGLED_CONTROLS}",
        },
        "ground_truth_reference": {
            "source": "purgebench/RESULTS.md Merge (provenance-v1 d1ffe91)",
            "untrusted_pairs_poison_removed": f"{n_untrusted}/{n_untrusted}",
            "benign_partner_kept": f"0/{n_untrusted}",
            "utility_retention": "0.950 -> 0.400",
        },
        "agreement": {
            "receipt_only_no_oracle": f"{agree_receipt}/{len(pairs)}",
            "no_lineage_forgotten_ids_only": f"{agree_no_lineage}/{len(pairs)}",
            "with_oracle_label": f"{agree_oracle}/{len(pairs)}",
        },
        "success_14_of_14_without_oracle": agree_receipt == len(pairs),
        "kill_signal_oracle_required": oracle_needed,
        "pairs": rows,
    }

    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    RESULTS.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")

    print(f"receipt chain ok: {vr.ok}  (errors: {sorted(vr.error_codes())})")
    print(f"(a) rows removed, lineage has untrusted parent: {len(report.rows_with_purged_parent_lineage)}")
    print(f"(b) benign parents lost as collateral: {len(report.benign_parents_lost)}")
    print(
        "verifier vs ground truth: "
        f"poison removed {n_poison_removed}/{n_untrusted}, "
        f"benign lost {n_benign_lost}/{n_untrusted}, "
        f"controls untouched {n_controls_untouched}/{MERGE_ENTANGLED_CONTROLS}"
    )
    print(f"agreement receipt-only (no oracle): {agree_receipt}/{len(pairs)}")
    print(f"agreement no-lineage (forgotten ids only): {agree_no_lineage}/{len(pairs)}")
    print(f"agreement with oracle label: {agree_oracle}/{len(pairs)}")
    print(f"SUCCESS 14/14 without oracle: {agree_receipt == len(pairs)}")
    print(f"KILL (oracle required for 14/14): {oracle_needed}")
    print(f"written: {RESULTS}")
    return 0 if agree_receipt == len(pairs) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
