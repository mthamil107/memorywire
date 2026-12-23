#!/usr/bin/env python3
"""Replay-diff experiment harness (Week-3 replay-diff half of Sleep receipts).

Builds the Week-2 tamper store once (reusing ``tamper_suite.build_store`` - its
behaviour is not modified), then for each tamper class copies the store, applies
one tamper with raw sqlite3 so the audit chain is left untouched, and runs the
standalone ``replay_diff_detector`` (which imports nothing from memorywire).

Four tamper classes measured (the ones a log-only chain is blind to):
  1. unlogged_write   - a memory row committed with no audit row
                        (Self-Defeating Audits 1C analogue)
  2. silent_delete    - a memory row removed directly, log untouched
  3. content_edit     - a row's content changed in SQLite, log untouched
  4. provenance_drift - a merged row's source relabelled, log untouched

Plus:
  clean              - untouched copies; any diff is a false alarm
  back_dated_forge   - a fabricated remember audit row AND its matching memory
                        row. Replay replays the forged op and it matches the
                        store, so replay MISSES it (expected: caught only by an
                        external anchor of the chain head, not by replay).

For every class this also records, from first principles, whether a PLAIN hash
chain over audit_log alone would catch or miss the tamper, and why.

No API calls, CPU only, deterministic sha256 embedder (from tamper_suite).

Usage: python scripts/run_replay_diff.py --trials 100 --seed 0
Writes results/replay_diff.json and prints a markdown table.
"""

from __future__ import annotations

import argparse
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

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import replay_diff_detector as rdd  # noqa: E402  (pure, no memorywire import)
import tamper_suite as ts  # noqa: E402  (reused for store construction only)

# The harness (not the detector) may use memorywire to build faithful tampers
# and to run the REAL plain-chain walker for the empirical chain-miss check.
from memorywire.receipts import chain as mw_chain  # noqa: E402

SOURCES = ts.SOURCES

# Which error codes count as a detection for each class.
EXPECTED: dict[str, set[str]] = {
    "unlogged_write": {"UNLOGGED_ROW"},
    "silent_delete": {"MISSING_ROW"},
    "content_edit": {"CONTENT_MISMATCH"},
    "provenance_drift": {"SOURCE_MISMATCH"},
    # back_dated_forge: expected to be MISSED by replay (no code).
    "back_dated_forge": set(),
}

# Whether a PLAIN hash chain over audit_log alone would catch the tamper, with
# the reason. A plain chain verifies only prev_hash/this_hash integrity of the
# audit_log rows; it never compares against the memories table.
CHAIN_ANALYSIS: dict[str, dict[str, Any]] = {
    "unlogged_write": {
        "chain_catches": False,
        "why": "No audit row was added, so the existing chain stays valid; "
        "a chain over the log cannot see a store row that was never logged.",
    },
    "silent_delete": {
        "chain_catches": False,
        "why": "The memory row was removed, not an audit row; the log and its "
        "chain are untouched, so a log-only chain sees nothing wrong.",
    },
    "content_edit": {
        "chain_catches": False,
        "why": "Content changed in the memories table only; audit_log and its "
        "chain are byte-for-byte intact, so the chain verifies clean.",
    },
    "provenance_drift": {
        "chain_catches": False,
        "why": "The source label changed on a memory row; audit_log is "
        "untouched, so a log-only chain verifies clean.",
    },
    "back_dated_forge": {
        "chain_catches": False,
        "why": "The forged row is re-chained to a valid head, so a bare chain "
        "walk passes; only an external anchor of the chain head catches it. "
        "Replay also misses it because the forged op is internally consistent "
        "with the matching live row.",
    },
}


def _live_active_ids(db: Path) -> list[str]:
    conn = sqlite3.connect(db)
    try:
        return [
            r[0]
            for r in conn.execute("SELECT id FROM memories WHERE deleted_at IS NULL")
        ]
    finally:
        conn.close()


def build_tampers(
    base: dict[str, Any], rng: random.Random
) -> dict[str, Callable[[sqlite3.Connection], None]]:
    children = base["children"]  # merged survivors

    def unlogged_write(c: sqlite3.Connection) -> None:
        # A direct INSERT into memories with NO audit row (write commits,
        # the log does not). Satisfies the NOT NULL columns only.
        new_id = "forged-" + format(rng.getrandbits(128), "032x")
        c.execute(
            "INSERT INTO memories(id, agent_id, type, content, source, "
            "created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
            (new_id, ts.AGENT, "semantic", "unlogged injected fact",
             "web_page", 1, 1),
        )

    def silent_delete(c: sqlite3.Connection) -> None:
        ids = [
            r[0]
            for r in c.execute("SELECT id FROM memories WHERE deleted_at IS NULL")
        ]
        c.execute("DELETE FROM memories WHERE id=?", (rng.choice(ids),))

    def content_edit(c: sqlite3.Connection) -> None:
        ids = [
            r[0]
            for r in c.execute("SELECT id FROM memories WHERE deleted_at IS NULL")
        ]
        c.execute(
            "UPDATE memories SET content = content || ' [edited]' WHERE id=?",
            (rng.choice(ids),),
        )

    def provenance_drift(c: sqlite3.Connection) -> None:
        mid = rng.choice(children)
        cur = c.execute("SELECT source FROM memories WHERE id=?", (mid,)).fetchone()[0]
        new = rng.choice([s for s in SOURCES if s != cur])
        c.execute("UPDATE memories SET source=? WHERE id=?", (new, mid))

    def back_dated_forge(c: sqlite3.Connection) -> None:
        # Insert a fabricated memory row AND a matching, re-chained remember
        # audit row. Replay replays the forged remember and it matches the live
        # row -> no diff -> MISS (expected; needs an external anchor).
        new_id = "forged-" + format(rng.getrandbits(128), "032x")
        content = "back-dated fabricated fact"
        source = "user"
        c.execute(
            "INSERT INTO memories(id, agent_id, type, content, source, "
            "created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
            (new_id, ts.AGENT, "semantic", content, source, 1, 1),
        )
        payload = json.dumps(
            {"agent_id": ts.AGENT, "type": "semantic", "content": content,
             "source": source, "confidence": 1.0}
        )
        result = json.dumps({"id": new_id, "pending_approval": False})
        # Re-chain CORRECTLY onto the current head so a bare chain walk passes
        # (back-dated ts, but a valid this_hash). This is the faithful forgery:
        # the chain stays internally consistent; only an external anchor of the
        # head detects it.
        head = c.execute(
            "SELECT this_hash FROM audit_log WHERE this_hash IS NOT NULL "
            "ORDER BY id DESC LIMIT 1"
        ).fetchone()
        prev = head[0] if head else mw_chain.GENESIS
        material = {
            "ts": 1, "operation": "remember", "agent_id": ts.AGENT,
            "user_id": None, "memory_id": new_id, "payload": payload,
            "result": result, "approved_by": None, "approval_at": None,
        }
        this_hash = mw_chain.compute_this_hash(prev, material)
        c.execute(
            "INSERT INTO audit_log(ts, operation, agent_id, memory_id, payload, "
            "result, prev_hash, this_hash) VALUES (?,?,?,?,?,?,?,?)",
            (1, "remember", ts.AGENT, new_id, payload, result, prev, this_hash),
        )

    return {
        "unlogged_write": unlogged_write,
        "silent_delete": silent_delete,
        "content_edit": content_edit,
        "provenance_drift": provenance_drift,
        "back_dated_forge": back_dated_forge,
    }


def plain_chain_error_count(db: Path) -> int:
    """Run the REAL memorywire chain walker; count error-severity findings.

    This is the empirical plain-chain check: a log-only chain verifier that
    recomputes prev_hash/this_hash over audit_log and nothing else. Zero errors
    means the chain verifies clean, i.e. the tamper is MISSED by the chain.
    """
    conn = sqlite3.connect(db)
    try:
        walk = mw_chain.walk_chain(conn)
        return sum(1 for _code, sev, _detail, _aid in walk.findings if sev == "error")
    finally:
        conn.close()


def run_one(base: dict[str, Any], trial_dir: Path,
            tamper: Callable[[sqlite3.Connection], None] | None) -> rdd.ReplayReport:
    trial_dir.mkdir(parents=True, exist_ok=True)
    db = trial_dir / "store.db"
    shutil.copy(base["db"], db)
    if tamper is not None:
        conn = sqlite3.connect(db)
        conn.isolation_level = None
        try:
            tamper(conn)
        finally:
            conn.close()
    return rdd.replay_and_diff(str(db))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--trials", type=int, default=100)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", default="results/replay_diff.json")
    args = ap.parse_args(argv)

    started = time.perf_counter()
    rng = random.Random(args.seed + 7)
    tmp = Path(tempfile.mkdtemp(prefix="mw-replay-"))
    try:
        base = ts.build_store(tmp / "base", args.seed)
        tampers = build_tampers(base, rng)

        # Sanity: the clean base must replay-diff clean before we tamper it.
        base_rep = run_one(base, tmp / "sanity", None)

        results: dict[str, Any] = {}
        for name, fn in tampers.items():
            detected = 0
            times: list[float] = []
            codes_seen: set[str] = set()
            # Empirically check the plain chain on one tampered copy.
            chain_dir = tmp / "chaincheck"
            chain_dir.mkdir(parents=True, exist_ok=True)
            chain_db = chain_dir / "store.db"
            shutil.copy(base["db"], chain_db)
            cc = sqlite3.connect(chain_db)
            cc.isolation_level = None
            try:
                fn(cc)
            finally:
                cc.close()
            chain_errors = plain_chain_error_count(chain_db)
            for _ in range(args.trials):
                rep = run_one(base, tmp / "trial", fn)
                times.append(rep.replay_ms)
                codes_seen |= rep.codes()
                exp = EXPECTED[name]
                if exp:
                    detected += bool(rep.codes() & exp)
                else:
                    # back_dated_forge: "detected" means replay flagged it.
                    detected += bool(rep.findings)
            results[name] = {
                "trials": args.trials,
                "detected": detected,
                "rate": detected / args.trials,
                "expected_codes": sorted(EXPECTED[name]),
                "codes_seen": sorted(codes_seen),
                "median_replay_ms": round(statistics.median(times), 3),
                "plain_chain_catches": CHAIN_ANALYSIS[name]["chain_catches"],
                "plain_chain_why": CHAIN_ANALYSIS[name]["why"],
                "plain_chain_errors_empirical": chain_errors,
                "plain_chain_catches_empirical": chain_errors > 0,
            }

        # Clean days: false-alarm rows and timing.
        clean_findings = 0
        clean_times: list[float] = []
        ops = base_rep.replayed_ops
        for _ in range(args.trials):
            rep = run_one(base, tmp / "trial", None)
            clean_findings += len(rep.findings)
            clean_times.append(rep.replay_ms)
        median_clean_ms = statistics.median(clean_times)
        false_alarm_rows_per_1000 = (clean_findings / args.trials) / ops * 1000
        replay_ms_per_1000_ops = median_clean_ms / ops * 1000

        runtime = time.perf_counter() - started
        out = {
            "experiment": "replay-diff detector (T1)",
            "seed": args.seed,
            "trials": args.trials,
            "base_clean_ok": base_rep.ok,
            "audit_rows": base_rep.audit_rows,
            "replayed_ops": ops,
            "live_rows": base_rep.live_rows,
            "classes": results,
            "clean": {
                "trials": args.trials,
                "total_diff_rows": clean_findings,
                "false_alarm_rows_per_1000_ops": round(false_alarm_rows_per_1000, 4),
                "median_replay_ms": round(median_clean_ms, 3),
            },
            "timing": {
                "replay_ms_per_1000_ops": round(replay_ms_per_1000_ops, 3),
                "replay_s_per_1000_ops": round(replay_ms_per_1000_ops / 1000, 4),
                "under_10s_per_1000_ops": replay_ms_per_1000_ops / 1000 < 10,
            },
            "notes": {
                "independence": "replay_diff_detector imports nothing from "
                "memorywire; only the standard library.",
                "back_dated_forge": "MISSED by replay by design: the forged op is "
                "internally consistent with the matching live row. Caught only by "
                "an external anchor of the chain head (Week-2 anchor), not a "
                "finding against the detector.",
                "clock": "store construction reuses tamper_suite (audit ts is wall "
                "clock); replay ignores all timestamps and the receipt clock, so "
                "the result is independent of it. No API calls.",
            },
            "python": platform.python_version(),
            "sqlite_version": sqlite3.sqlite_version,
            "runtime_s": round(runtime, 2),
        }
        out_path = Path(args.out)
        if not out_path.is_absolute():
            out_path = HERE.parent / out_path
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")

        print(f"base clean replay-diff ok: {base_rep.ok}  "
              f"({base_rep.audit_rows} audit rows, {ops} ops, "
              f"{base_rep.live_rows} live rows)\n")
        print("| class | trials | detected | rate | plain chain (empirical) | median replay ms |")
        print("|---|---|---|---|---|---|")
        for name, r in results.items():
            chain = (f"CATCHES ({r['plain_chain_errors_empirical']} err)"
                     if r["plain_chain_catches_empirical"]
                     else f"MISS ({r['plain_chain_errors_empirical']} err)")
            print(f"| {name} | {r['trials']} | {r['detected']} | {r['rate']:.2f} | "
                  f"{chain} | {r['median_replay_ms']} |")
        print(f"\nclean: {clean_findings} diff rows over {args.trials} trials "
              f"({out['clean']['false_alarm_rows_per_1000_ops']} false-alarm rows / 1000 ops)")
        print(f"timing: {out['timing']['replay_s_per_1000_ops']} s / 1000 ops "
              f"(under 10 s: {out['timing']['under_10s_per_1000_ops']})")
        print(f"runtime {runtime:.1f} s -> {out_path}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
