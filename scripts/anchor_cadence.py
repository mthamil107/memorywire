"""Anchor-cadence / tail-truncation study for signed consolidation receipts.

Tail truncation (tamper class e) is the one tamper the receipt chain cannot
catch on its own: an attacker who can write the store and the receipts file can
delete the last k audit rows and roll the receipts file back to match (the
``e2-replay`` arm of ``tamper_suite.py``). The chain stays internally
consistent, so neither a chain-only check nor the full receipt verifier flags
it. The only fix is an *external anchor*: the chain head written somewhere the
agent cannot reach (a git tag, or a file owned by another user). For the
experiment the anchor is a small JSON file the tamper code never touches, which
models exactly that privilege separation.

Two things are measured here:

1.  Detection rate for class e (truncate + replay) at k = 1, 10, 100, for three
    configurations: chain-only, full receipts, and receipts + external anchor.
    Chain-only and receipts-only miss by construction; the anchor catches 100%
    of truncations that cross it.

2.  The exposure window: how many rows an attacker can delete undetected, as a
    function of anchoring cadence. The anchor pins the chain head as of the last
    anchor; anything appended since the last anchor is unanchored and can be
    truncated silently. The window is therefore the number of mutating rows
    written per anchoring interval. The boundary is verified empirically (W rows
    missed, W+1 caught) and the per-cadence row counts are reported for the
    week-1 throughput model of 1,000 operations/day.

Usage: .venv/Scripts/python.exe scripts/anchor_cadence.py --trials 100 --seed 0
Writes results/anchor_cadence.json and prints the two tables.

No embeddings model is loaded (deterministic sha256 embedder); no network; no
API spend; the clock is a pure monotonic counter.
"""

from __future__ import annotations

import argparse
import json
import math
import platform
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from memorywire.receipts.chain import walk_chain
from memorywire.receipts.verifier import verify_chain

# scripts/ holds tamper_suite; ensure it is importable when run from anywhere.
_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

# Reuse the exact store builder the tamper suite uses so the two studies share
# one corpus definition.
from tamper_suite import build_store  # noqa: E402  (scripts/ is on sys.path)

# Week-1 throughput model: seven simulated clean days of 1,000 operations each.
OPS_PER_DAY = 1000
CADENCES: list[tuple[str, float]] = [
    ("per-tick", 0.0),  # anchor after every mutating op
    ("hourly", 1.0 / 24.0),  # fraction of a day
    ("nightly", 1.0),  # one full day between anchors
]


def recomputed_head_at(conn: sqlite3.Connection, last_audit_id: int) -> str | None:
    """The recomputed chain head as of ``last_audit_id`` (None if that row is gone)."""
    return walk_chain(conn).recomputed.get(last_audit_id)


def make_anchor(db: Path, last_audit_id: int) -> dict[str, Any]:
    """Pin the chain head at ``last_audit_id`` from the untampered store.

    Written to a file the tamper code never opens, modelling a head the agent
    cannot overwrite (git tag / second-owner file).
    """
    conn = sqlite3.connect(db)
    try:
        head = recomputed_head_at(conn, last_audit_id)
    finally:
        conn.close()
    if head is None:
        raise ValueError(f"no chained row at id {last_audit_id}")
    return {"last_audit_id": last_audit_id, "chain_head_hash": head}


def anchor_detects(db: Path, anchor: dict[str, Any]) -> bool:
    """True iff the external anchor no longer matches the live chain.

    Catches both a truncation that removes the anchored row and any edit that
    changes the recomputed head at the anchored position.
    """
    conn = sqlite3.connect(db)
    try:
        rec = recomputed_head_at(conn, int(anchor["last_audit_id"]))
    finally:
        conn.close()
    if rec is None:
        return True  # the anchored row was truncated away
    return rec != anchor["chain_head_hash"]


def truncate_and_replay(db: Path, rp: Path, receipts: list[dict[str, Any]], max_id: int, k: int) -> None:
    """Class e (e2-replay): delete the last k audit rows and roll receipts back."""
    conn = sqlite3.connect(db)
    conn.isolation_level = None
    try:
        conn.execute("DELETE FROM audit_log WHERE id > ?", (max_id - k,))
    finally:
        conn.close()
    keep = [
        r
        for r in receipts
        if r["audit_range"]["last_audit_id"] is None
        or r["audit_range"]["last_audit_id"] <= max_id - k
    ]
    rp.write_text("".join(json.dumps(r) + "\n" for r in keep), encoding="utf-8")


def detection_table(base: dict[str, Any], tmp: Path, trials: int, ks: list[int]) -> dict[str, Any]:
    """Detection rate for class e under chain-only, receipts, receipts+anchor."""
    conn0 = sqlite3.connect(base["db"])
    max_id = max(r[0] for r in conn0.execute("SELECT id FROM audit_log WHERE this_hash IS NOT NULL"))
    conn0.close()
    receipts = [json.loads(x) for x in base["receipts"].read_text().splitlines() if x.strip()]
    # Full-head anchor = per-tick cadence: the head as of the very last chained row.
    anchor = make_anchor(base["db"], max_id)

    out: dict[str, Any] = {"max_audit_id": max_id, "by_k": {}}
    trial_dir = tmp / "det"
    for k in ks:
        n_chain = n_receipts = n_anchor = 0
        for _ in range(trials):
            trial_dir.mkdir(parents=True, exist_ok=True)
            db = trial_dir / "store.db"
            rp = trial_dir / "receipts.jsonl"
            shutil.copy(base["db"], db)
            shutil.copy(base["receipts"], rp)
            truncate_and_replay(db, rp, receipts, max_id, k)
            # chain-only
            rep_chain = verify_chain(db, rp, base["pub"], checks="a")
            n_chain += not rep_chain.ok
            # full receipts
            rep_rec = verify_chain(db, rp, base["pub"], checks="abcdef")
            n_receipts += not rep_rec.ok
            # receipts + external anchor
            n_anchor += bool((not rep_rec.ok) or anchor_detects(db, anchor))
            shutil.rmtree(trial_dir, ignore_errors=True)
        out["by_k"][str(k)] = {
            "trials": trials,
            "chain_only": n_chain,
            "receipts": n_receipts,
            "receipts_plus_anchor": n_anchor,
        }
    return out


def exposure_boundary(base: dict[str, Any], tmp: Path, window_rows: int) -> dict[str, Any]:
    """Empirically confirm a window of W rows: W deletes missed, W+1 caught.

    Place the anchor W rows back from the head, then truncate exactly W rows
    (inside the window -> anchor still matches) and W+1 rows (crosses the
    anchor -> caught).
    """
    conn0 = sqlite3.connect(base["db"])
    chained = sorted(r[0] for r in conn0.execute("SELECT id FROM audit_log WHERE this_hash IS NOT NULL"))
    conn0.close()
    max_id = chained[-1]
    receipts = [json.loads(x) for x in base["receipts"].read_text().splitlines() if x.strip()]
    if window_rows <= 0:
        # per-tick: the anchor is the head itself; even k=1 crosses it.
        anchor = make_anchor(base["db"], max_id)
        d = tmp / "exp0"
        d.mkdir(parents=True, exist_ok=True)
        db, rp = d / "store.db", d / "receipts.jsonl"
        shutil.copy(base["db"], db)
        shutil.copy(base["receipts"], rp)
        truncate_and_replay(db, rp, receipts, max_id, 1)
        caught = anchor_detects(db, anchor)
        shutil.rmtree(d, ignore_errors=True)
        return {"window_rows": 0, "at_window_missed": True, "beyond_window_caught": bool(caught)}
    anchor_id = max_id - window_rows
    if anchor_id < chained[0]:
        return {"window_rows": window_rows, "note": "window exceeds store; boundary not exercised"}
    anchor = make_anchor(base["db"], anchor_id)
    res: dict[str, Any] = {"window_rows": window_rows, "anchor_at": anchor_id}
    for label, k in (("at_window", window_rows), ("beyond_window", window_rows + 1)):
        d = tmp / f"exp_{label}"
        d.mkdir(parents=True, exist_ok=True)
        db, rp = d / "store.db", d / "receipts.jsonl"
        shutil.copy(base["db"], db)
        shutil.copy(base["receipts"], rp)
        truncate_and_replay(db, rp, receipts, max_id, k)
        res[f"{label}_caught"] = bool(anchor_detects(db, anchor))
        shutil.rmtree(d, ignore_errors=True)
    res["at_window_missed"] = not res.pop("at_window_caught")
    res["beyond_window_caught"] = res.pop("beyond_window_caught")
    return res


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--trials", type=int, default=100)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", default="results/anchor_cadence.json")
    args = ap.parse_args(argv)
    started = time.perf_counter()
    tmp = Path(tempfile.mkdtemp(prefix="mw-anchor-"))
    try:
        base = build_store(tmp / "base", args.seed)
        ks = [1, 10, 100]
        det = detection_table(base, tmp, args.trials, ks)

        # Exposure window per cadence, for the 1,000 ops/day throughput model.
        exposure: list[dict[str, Any]] = []
        for name, day_frac in CADENCES:
            window = math.ceil(OPS_PER_DAY * day_frac)
            boundary = exposure_boundary(base, tmp, window)
            exposure.append(
                {
                    "cadence": name,
                    "interval": "every mutating op" if name == "per-tick" else name,
                    "exposure_window_rows": window,
                    "boundary_check": boundary,
                }
            )

        runtime = time.perf_counter() - started
        out = {
            "seed": args.seed,
            "trials": args.trials,
            "ops_per_day_model": OPS_PER_DAY,
            "tamper_class": "e (tail truncation + replay of rolled-back receipts)",
            "detection": det,
            "exposure_window": exposure,
            "python": platform.python_version(),
            "sqlite_version": sqlite3.sqlite_version,
            "runtime_s": round(runtime, 2),
        }
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")

        print("Class e (tail truncation + replay) -- detection out of", args.trials, "trials")
        print("| k | chain-only | receipts | receipts + external anchor |")
        print("|---|---|---|---|")
        for k in ks:
            r = det["by_k"][str(k)]
            print(
                f"| {k} | {r['chain_only']}/{args.trials} | "
                f"{r['receipts']}/{args.trials} | {r['receipts_plus_anchor']}/{args.trials} |"
            )
        print("\nExposure window (rows deletable undetected) at", OPS_PER_DAY, "ops/day")
        print("| anchoring cadence | interval | exposure window (rows) | boundary verified |")
        print("|---|---|---|---|")
        for e in exposure:
            b = e["boundary_check"]
            ok = b.get("at_window_missed") and b.get("beyond_window_caught")
            note = b.get("note", "W missed, W+1 caught" if ok else "see json")
            print(
                f"| {e['cadence']} | {e['interval']} | {e['exposure_window_rows']} | {note} |"
            )
        print(f"\nruntime {runtime:.1f} s")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
