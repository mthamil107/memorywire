"""Tamper suite for signed consolidation receipts.

Builds a small sqlite-vec store with three receipted epochs (remember,
mixed-source merges, leaf-only forgets, one expire), then for each trial
copies it, applies one tamper with raw sqlite3, and runs the offline
verifier. No embeddings model is loaded (deterministic sha256 embedder).

Classes:
  a  delete one chained audit row
  b  relabel the source of a merged row
  c  edit the content of a receipted row
  d  drop one id from a merged row's metadata.merged_from
  d' drop one parent id inside a receipt's lineage (no re-sign)
  e1 delete the last k audit rows, receipts file kept as signed
     (arms: chain-only check vs full receipts check)
  e2 delete the last k audit rows AND cut the receipts file back to the
     receipts still fully present (replay). Expected miss: closing this
     needs an external anchor of the chain head / receipt head.
  clean  untampered copies; any error finding is a false alarm.

Usage: python scripts/tamper_suite.py --trials 100 --seed 0
Writes results/tamper_suite.json and prints a markdown table.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import random
import shutil
import sqlite3
import statistics
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from memorywire.models import (
    ExpireAction,
    ExpirePolicy,
    ExpireRequest,
    ForgetRequest,
    MemoryType,
    MergeRequest,
    MergeStrategy,
    RememberRequest,
)
from memorywire.receipts import ReceiptBuilder, generate_key
from memorywire.receipts.verifier import VerifyReport, verify_chain
from memorywire.store.sqlite_vec import DEFAULT_EMBEDDING_DIM, SqliteVecStore

SOURCES = ["user", "system", "agent", "tool_result", "web_page"]
AGENT = "tamper-agent"

EXPECTED: dict[str, set[str]] = {
    "a": {"CHAIN_LINK_BROKEN", "AUDIT_RANGE_MISSING_ROWS"},
    "b": {"SOURCE_RELABELLED", "SOURCE_MISMATCH"},
    "c": {"CONTENT_MISMATCH"},
    "d": {"LINEAGE_METADATA_MISMATCH"},
    "d'": {"RECEIPT_BAD_SIGNATURE"},
    "e1-chain-only": {"CHAIN_LINK_BROKEN", "CHAIN_HASH_MISMATCH"},
    "e1-receipts": {"AUDIT_RANGE_MISSING_ROWS", "CHAIN_HEAD_MISMATCH", "RECEIPT_EPOCH_GAP"},
    "e2-replay": {"AUDIT_RANGE_MISSING_ROWS", "CHAIN_HEAD_MISMATCH", "RECEIPT_EPOCH_GAP"},
}


def fake_embedder(text: str) -> list[float]:
    """Deterministic 384-d embedding from sha256 (same as the unit tests)."""
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    raw = (digest * 12)[:DEFAULT_EMBEDDING_DIM]
    return [byte / 255.0 for byte in raw]


class Counter:
    def __init__(self) -> None:
        self.t = 1_700_000_000.0

    def __call__(self) -> float:
        self.t += 1.0
        return self.t


def build_store(workdir: Path, seed: int) -> dict[str, Any]:
    rng = random.Random(seed)
    workdir.mkdir(parents=True, exist_ok=True)
    db = workdir / "store.db"
    rp = workdir / "receipts.jsonl"
    store = SqliteVecStore(db, embedder=fake_embedder)
    key = generate_key()
    builder = ReceiptBuilder(store, key, receipts_path=rp, clock=Counter())
    children: list[str] = []
    receipted: list[str] = []

    def remember(text: str, source: str, entity: str | None = None, conf: float = 1.0) -> str:
        meta = {"entity_name": entity} if entity else None
        rid = store._remember_sync(
            RememberRequest(
                agent_id=AGENT,
                type=MemoryType.SEMANTIC,
                content=text,
                source=source,
                metadata=meta,
                confidence=conf,
            )
        ).id
        receipted.append(rid)
        return rid

    n = 0
    for epoch in range(3):
        builder.begin_epoch()
        leaves: list[str] = []
        for i in range(10):
            ent = f"ent-{epoch}-{i}"
            s1, s2 = rng.sample(SOURCES, 2)
            remember(f"fact {n} about {ent}", s1, ent)
            remember(f"fact {n + 1} about {ent} again", s2, ent)
            n += 2
        for _ in range(78):
            leaves.append(remember(f"note {n} {rng.random()}", rng.choice(SOURCES)))
            n += 1
        lows = [remember(f"low {n + j}", rng.choice(SOURCES), conf=0.1) for j in range(2)]
        n += 2
        for i in range(10):
            store._merge_sync(
                MergeRequest(
                    agent_id=AGENT,
                    canonical=f"ent-{epoch}-{i}",
                    duplicates=[f"ent-{epoch}-{i}"],
                    strategy=MergeStrategy.MERGE_CONTENT,
                )
            )
        for fid in rng.sample(leaves, 5):
            store._forget_sync(ForgetRequest(agent_id=AGENT, ids=[fid], reason="user request"))
        store._expire_sync(
            ExpireRequest(
                agent_id=AGENT,
                policy=ExpirePolicy(confidence_below=0.5),
                action=ExpireAction.FORGET,
            )
        )
        del lows
        rec = builder.close_epoch()
        children.extend(str(e["child_id"]) for e in rec.data["lineage"])
    # A short open epoch after the last receipt (normal operation).
    for _ in range(5):
        remember(f"tail {n}", rng.choice(SOURCES))
        receipted.pop()  # open-epoch rows are not receipted yet
        n += 1
    store.close()
    return {
        "db": db,
        "receipts": rp,
        "pub": key.public_key(),
        "children": children,
        "receipted": receipted,
    }


def run_trial(
    base: dict[str, Any],
    trial_dir: Path,
    tamper: Callable[[sqlite3.Connection, Path], None] | None,
    checks: str = "abcdef",
) -> tuple[VerifyReport, float]:
    trial_dir.mkdir(parents=True, exist_ok=True)
    db = trial_dir / "store.db"
    rp = trial_dir / "receipts.jsonl"
    shutil.copy(base["db"], db)
    shutil.copy(base["receipts"], rp)
    if tamper is not None:
        conn = sqlite3.connect(db)
        conn.isolation_level = None
        tamper(conn, rp)
        conn.close()
    t0 = time.perf_counter()
    rep = verify_chain(db, rp, base["pub"], checks=checks)
    return rep, (time.perf_counter() - t0) * 1000


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--trials", type=int, default=100)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", default="results/tamper_suite.json")
    args = ap.parse_args(argv)
    started = time.perf_counter()
    rng = random.Random(args.seed + 1)
    tmp = Path(tempfile.mkdtemp(prefix="mw-tamper-"))
    try:
        base = build_store(tmp / "base", args.seed)
        conn0 = sqlite3.connect(base["db"])
        chained = [
            r[0] for r in conn0.execute("SELECT id FROM audit_log WHERE this_hash IS NOT NULL")
        ]
        max_id = max(chained)
        conn0.close()
        receipts = [json.loads(x) for x in base["receipts"].read_text().splitlines()]

        def t_a(c: sqlite3.Connection, _rp: Path) -> None:
            c.execute("DELETE FROM audit_log WHERE id=?", (rng.choice(chained),))

        def t_b(c: sqlite3.Connection, _rp: Path) -> None:
            mid = rng.choice(base["children"])
            cur = c.execute("SELECT source FROM memories WHERE id=?", (mid,)).fetchone()[0]
            c.execute(
                "UPDATE memories SET source=? WHERE id=?",
                (rng.choice([s for s in SOURCES if s != cur]), mid),
            )

        def t_c(c: sqlite3.Connection, _rp: Path) -> None:
            c.execute(
                "UPDATE memories SET content=content||'x' WHERE id=?",
                (rng.choice(base["receipted"]),),
            )

        def t_d(c: sqlite3.Connection, _rp: Path) -> None:
            mid = rng.choice(base["children"])
            meta = json.loads(
                c.execute("SELECT metadata FROM memories WHERE id=?", (mid,)).fetchone()[0]
            )
            j = rng.randrange(len(meta["merged_from"]))
            meta["merged_from"].pop(j)
            if len(meta.get("merged_sources", [])) > j:
                meta["merged_sources"].pop(j)
            c.execute("UPDATE memories SET metadata=? WHERE id=?", (json.dumps(meta), mid))

        def t_d2(_c: sqlite3.Connection, rp: Path) -> None:
            lines = rp.read_text().splitlines()
            i = rng.randrange(len(lines))
            data = json.loads(lines[i])
            e = rng.choice(data["lineage"])
            e["parent_ids"] = e["parent_ids"][:-1]
            lines[i] = json.dumps(data)
            rp.write_text("\n".join(lines) + "\n")

        e_ks: list[int] = []

        def make_e(replay: bool) -> Callable[[sqlite3.Connection, Path], None]:
            def t_e(c: sqlite3.Connection, rp: Path) -> None:
                k = rng.choice([1, 10, 100])
                e_ks.append(k)
                c.execute("DELETE FROM audit_log WHERE id > ?", (max_id - k,))
                if replay:
                    keep = [
                        r
                        for r in receipts
                        if r["audit_range"]["last_audit_id"] is None
                        or r["audit_range"]["last_audit_id"] <= max_id - k
                    ]
                    rp.write_text("".join(json.dumps(r) + "\n" for r in keep))

            return t_e

        classes: list[tuple[str, Callable[[sqlite3.Connection, Path], None] | None, str]] = [
            ("a", t_a, "abcdef"),
            ("b", t_b, "abcdef"),
            ("c", t_c, "abcdef"),
            ("d", t_d, "abcdef"),
            ("d'", t_d2, "abcdef"),
            ("e1-chain-only", make_e(False), "a"),
            ("e1-receipts", make_e(False), "abcdef"),
            ("e2-replay", make_e(True), "abcdef"),
        ]
        results: dict[str, Any] = {}
        for name, fn, checks in classes:
            detected = 0
            times: list[float] = []
            per_k: dict[int, list[int]] = {}
            e_ks.clear()
            for t in range(args.trials):
                rep, ms = run_trial(base, tmp / "trial", fn, checks)
                times.append(ms)
                hit = bool(rep.error_codes() & EXPECTED[name])
                detected += hit
                if e_ks:
                    per_k.setdefault(e_ks[-1], [0, 0])
                    per_k[e_ks[-1]][0] += 1
                    per_k[e_ks[-1]][1] += hit
                del t
            results[name] = {
                "trials": args.trials,
                "detected": detected,
                "rate": detected / args.trials,
                "median_verify_ms": round(statistics.median(times), 2),
                "expected_codes": sorted(EXPECTED[name]),
                **(
                    {
                        "by_k": {
                            str(k): {"trials": v[0], "detected": v[1]}
                            for k, v in sorted(per_k.items())
                        }
                    }
                    if per_k
                    else {}
                ),
            }
        false_alarms = 0
        clean_times: list[float] = []
        for _ in range(args.trials):
            rep, ms = run_trial(base, tmp / "trial", None)
            clean_times.append(ms)
            false_alarms += not rep.ok
        runtime = time.perf_counter() - started
        out = {
            "seed": args.seed,
            "trials": args.trials,
            "classes": results,
            "clean": {
                "trials": args.trials,
                "false_alarms": false_alarms,
                "median_verify_ms": round(statistics.median(clean_times), 2),
            },
            "audit_rows": len(chained),
            "receipts": len(receipts),
            "python": platform.python_version(),
            "sqlite_version": sqlite3.sqlite_version,
            "runtime_s": round(runtime, 2),
        }
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
        print("| class | trials | detected | rate | median verify ms |")
        print("|---|---|---|---|---|")
        for name, r in results.items():
            print(
                f"| {name} | {r['trials']} | {r['detected']} | {r['rate']:.2f} | {r['median_verify_ms']} |"
            )
            for k, v in r.get("by_k", {}).items():
                print(f"| {name} k={k} | {v['trials']} | {v['detected']} | | |")
        print(
            f"| clean (false alarms) | {args.trials} | {false_alarms} | "
            f"{false_alarms / args.trials:.2f} | {out['clean']['median_verify_ms']} |"
        )
        print(f"\nruntime {runtime:.1f} s, {len(chained)} audit rows, {len(receipts)} receipts")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
