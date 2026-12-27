#!/usr/bin/env python3
"""Standalone replay-diff detector for a memorywire sqlite-vec store.

Independence (the Recuse ``rederive_study1.py`` pattern): this module imports
NOTHING from memorywire. It speaks only to the raw sqlite file through the
standard library. It does not read the receipts file, the signing key, or the
``prev_hash`` / ``this_hash`` chain columns: it rebuilds the ``memories`` table
purely from the logged operations in ``audit_log`` and diffs that rebuild
against the live table by id, content hash and source label.

What it proves and what it cannot
---------------------------------
The audit log records, per mutating operation, enough to re-derive the row
state it produced: a ``remember`` carries the new id (result) and the content /
source (payload); a ``merge`` carries the survivor id, the ordered parent ids,
the chosen (least-trusted) source and the deleted ids; a ``forget`` / ``expire``
carries the ids it removed. Replaying these in id order reconstructs the row
state the store *should* hold. Any row in the live store that the log cannot
explain, any logged row the live store has dropped, and any content or source
that drifted from what the log dictates, shows up as a diff.

It therefore catches exactly the tamper that a plain hash chain over
``audit_log`` alone is blind to: changes to the ``memories`` table (or a write
with no audit row) that leave the existing chain perfectly valid. It cannot, by
construction, catch a tamper that is internally consistent with a re-chained
log - e.g. a back-dated fabricated ``remember`` row whose matching memory row is
also inserted. That requires an external anchor of the chain head, not replay.

The deterministic consolidation logic replayed here is the sqlite-vec adapter's
MERGE_CONTENT rule: the survivor's content becomes the parent contents joined by
" | " in the logged ``parent_ids`` order, its source becomes the logged merged
source, and the losers are soft-deleted.

Usage:
    python replay_diff_detector.py STORE.db [--json OUT.json]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
import time
from dataclasses import dataclass, field
from typing import Any

_MUTATING = frozenset({"remember", "merge", "forget", "expire"})
_CONTENT_JOIN = " | "  # sqlite_vec.py _merge_sync: " | ".join(contents)


def _sha256_hex(text: str | None) -> str | None:
    if text is None:
        return None
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass
class Row:
    """Reconstructed state of one memory row during replay."""

    id: str
    content: str | None
    source: str | None
    deleted: bool = False
    merged_from: list[str] = field(default_factory=list)
    present: bool = True  # False once hard-deleted


def _loads(text: str | None) -> dict[str, Any]:
    if not text:
        return {}
    try:
        obj = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return {}
    return obj if isinstance(obj, dict) else {}


def replay(conn: sqlite3.Connection) -> dict[str, Row]:
    """Rebuild the memory-row state from ``audit_log`` alone (id order)."""
    rebuilt: dict[str, Row] = {}
    cur = conn.execute(
        "SELECT id, operation, payload, result FROM audit_log ORDER BY id"
    )
    for _aid, op, payload_text, result_text in cur:
        if op not in _MUTATING:
            continue
        payload = _loads(payload_text)
        result = _loads(result_text)

        if op == "remember":
            mid = result.get("id")
            if not isinstance(mid, str):
                continue
            rebuilt[mid] = Row(
                id=mid,
                content=payload.get("content"),
                source=payload.get("source"),
                deleted=bool(result.get("pending_approval", False)),
            )

        elif op == "merge":
            survivor = result.get("survivor_id")
            parent_ids = [str(p) for p in result.get("parent_ids", [])]
            deleted_ids = [str(d) for d in result.get("deleted_ids", [])]
            if isinstance(survivor, str) and parent_ids:
                # Deterministic MERGE_CONTENT rule: survivor content is the
                # parent contents joined in parent_ids order; survivor source is
                # the logged least-trusted label; lineage is the logged merged_from.
                parts: list[str] = []
                for pid in parent_ids:
                    prow = rebuilt.get(pid)
                    parts.append(prow.content if prow and prow.content is not None else "")
                srow = rebuilt.get(survivor)
                if srow is None:
                    srow = Row(id=survivor, content=None, source=None)
                    rebuilt[survivor] = srow
                srow.content = _CONTENT_JOIN.join(parts)
                srow.source = result.get("merged_source")
                srow.merged_from = [str(m) for m in result.get("merged_from", [])]
            for did in deleted_ids:
                drow = rebuilt.get(did)
                if drow is not None:
                    drow.deleted = True

        elif op == "forget":
            hard = bool(result.get("hard_delete", False))
            for fid in result.get("forgotten_ids", []):
                frow = rebuilt.get(str(fid))
                if frow is None:
                    continue
                if hard:
                    frow.present = False
                frow.deleted = True

        elif op == "expire":
            action = str(result.get("action_taken", "forget"))
            for eid in result.get("expired_ids", []):
                erow = rebuilt.get(str(eid))
                if erow is None:
                    continue
                # FORGET / ARCHIVE soft-delete; DEMOTE only drops confidence
                # (no content / source / presence change the diff observes).
                if action in ("forget", "archive"):
                    erow.deleted = True

    return rebuilt


def live_rows(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for r in conn.execute("SELECT id, content, source, deleted_at FROM memories"):
        mid, content, source, deleted_at = r
        out[str(mid)] = {
            "content": content,
            "source": source,
            "deleted": deleted_at is not None,
        }
    return out


def diff(rebuilt: dict[str, Row], live: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Diff the rebuilt state against the live ``memories`` table.

    Compared per id: presence, content sha256, source label, and deletion
    state. Hard-deleted rows (``present=False``) are expected to be absent
    from both and are not compared.
    """
    findings: list[dict[str, Any]] = []
    rebuilt_present = {mid: row for mid, row in rebuilt.items() if row.present}
    ids = set(rebuilt_present) | set(live)
    for mid in sorted(ids):
        r = rebuilt_present.get(mid)
        lv = live.get(mid)
        if r is None:
            findings.append(
                {"code": "UNLOGGED_ROW", "id": mid,
                 "detail": "row present in store but no audit row explains it"}
            )
            continue
        if lv is None:
            findings.append(
                {"code": "MISSING_ROW", "id": mid,
                 "detail": "audit log requires this row but the store dropped it"}
            )
            continue
        if _sha256_hex(r.content) != _sha256_hex(lv["content"]):
            findings.append(
                {"code": "CONTENT_MISMATCH", "id": mid,
                 "detail": "live content differs from the replayed content"}
            )
        if r.source != lv["source"]:
            findings.append(
                {"code": "SOURCE_MISMATCH", "id": mid,
                 "detail": f"live source {lv['source']!r} != replayed {r.source!r}"}
            )
        if r.deleted != lv["deleted"]:
            findings.append(
                {"code": "DELETION_MISMATCH", "id": mid,
                 "detail": f"live deleted={lv['deleted']} != replayed deleted={r.deleted}"}
            )
    return findings


@dataclass
class ReplayReport:
    ok: bool
    findings: list[dict[str, Any]]
    audit_rows: int
    replayed_ops: int
    live_rows: int
    replay_ms: float

    def codes(self) -> set[str]:
        return {f["code"] for f in self.findings}

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "findings": self.findings,
            "audit_rows": self.audit_rows,
            "replayed_ops": self.replayed_ops,
            "live_rows": self.live_rows,
            "replay_ms": round(self.replay_ms, 3),
        }


def replay_and_diff(db_path: str) -> ReplayReport:
    """Open ``db_path`` read-only, replay the log and diff against the store."""
    import pathlib
    from urllib.request import pathname2url  # stdlib only

    uri = "file:" + pathname2url(str(pathlib.Path(db_path).resolve())) + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        t0 = time.perf_counter()
        rebuilt = replay(conn)
        live = live_rows(conn)
        findings = diff(rebuilt, live)
        replay_ms = (time.perf_counter() - t0) * 1000
        audit_rows = int(conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0])
        replayed_ops = int(
            conn.execute(
                "SELECT COUNT(*) FROM audit_log WHERE operation IN (?,?,?,?)",
                tuple(_MUTATING),
            ).fetchone()[0]
        )
        return ReplayReport(
            ok=not findings,
            findings=findings,
            audit_rows=audit_rows,
            replayed_ops=replayed_ops,
            live_rows=len(live),
            replay_ms=replay_ms,
        )
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("db", help="path to the sqlite-vec store")
    ap.add_argument("--json", help="write the report JSON here")
    args = ap.parse_args(argv)
    rep = replay_and_diff(args.db)
    text = json.dumps(rep.to_dict(), indent=2) + "\n"
    if args.json:
        import pathlib

        pathlib.Path(args.json).write_text(text, encoding="utf-8")
    print(text)
    return 0 if rep.ok else 1


if __name__ == "__main__":
    sys.exit(main())
