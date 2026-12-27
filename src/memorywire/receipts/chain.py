"""Hash chain over the sqlite ``audit_log`` table.

Each chained row stores ``prev_hash`` (the ``this_hash`` of the previous
chained row, or :data:`GENESIS`) and
``this_hash = sha256(prev_hash || "|" || canonical(row material))``.
The payload and result columns are hashed exactly as stored TEXT; they are
never re-parsed. Rows written before the chain existed keep NULL hashes and
form an "unchained prefix".
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from typing import Any

from memorywire.receipts.canonical import GENESIS, canonical, sha256_hex

_MATERIAL_COLUMNS = (
    "ts",
    "operation",
    "agent_id",
    "user_id",
    "memory_id",
    "payload",
    "result",
    "approved_by",
    "approval_at",
)


def row_material(row: Any) -> bytes:
    """Canonical bytes of the hashed columns of an audit row (mapping or sqlite3.Row)."""
    return canonical([row[c] for c in _MATERIAL_COLUMNS])


def compute_this_hash(prev_hash: str, row: Any) -> str:
    return sha256_hex(prev_hash.encode("ascii") + b"|" + row_material(row))


def ensure_chain_columns(conn: sqlite3.Connection) -> None:
    """Add ``prev_hash`` / ``this_hash`` to an existing ``audit_log`` (idempotent)."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(audit_log)")}
    if "prev_hash" not in cols:
        conn.execute("ALTER TABLE audit_log ADD COLUMN prev_hash TEXT")
    if "this_hash" not in cols:
        conn.execute("ALTER TABLE audit_log ADD COLUMN this_hash TEXT")


def chain_head(conn: sqlite3.Connection) -> str:
    row = conn.execute(
        "SELECT this_hash FROM audit_log WHERE this_hash IS NOT NULL ORDER BY id DESC LIMIT 1"
    ).fetchone()
    return str(row[0]) if row is not None else GENESIS


def append_audit(
    conn: sqlite3.Connection,
    *,
    ts: int,
    operation: str,
    agent_id: str | None,
    user_id: str | None,
    memory_id: str | None,
    payload_text: str,
    result_text: str | None,
    approved_by: str | None = None,
    approval_at: int | None = None,
) -> tuple[int, str]:
    """Insert one chained audit row and return ``(audit_id, this_hash)``.

    Call inside a write transaction (``BEGIN IMMEDIATE``) so reading the
    previous head and inserting cannot interleave with another writer.
    Raises on failure; nothing is swallowed.
    """
    prev = chain_head(conn)
    material = {
        "ts": ts,
        "operation": operation,
        "agent_id": agent_id,
        "user_id": user_id,
        "memory_id": memory_id,
        "payload": payload_text,
        "result": result_text,
        "approved_by": approved_by,
        "approval_at": approval_at,
    }
    this = compute_this_hash(prev, material)
    cur = conn.execute(
        "INSERT INTO audit_log(ts, operation, agent_id, user_id, memory_id, payload, result, "
        "approved_by, approval_at, prev_hash, this_hash) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            ts,
            operation,
            agent_id,
            user_id,
            memory_id,
            payload_text,
            result_text,
            approved_by,
            approval_at,
            prev,
            this,
        ),
    )
    return int(cur.lastrowid or 0), this


@dataclass
class ChainWalk:
    """Result of walking the audit chain in id order."""

    findings: list[tuple[str, str, str, int | None]] = field(default_factory=list)
    """(code, severity, detail, audit_id) tuples."""
    unchained_prefix: int = 0
    rows_checked: int = 0
    recomputed: dict[int, str] = field(default_factory=dict)
    """audit_id -> recomputed this_hash for every chained row."""
    rows: dict[int, dict[str, Any]] = field(default_factory=dict)


def walk_chain(conn: sqlite3.Connection) -> ChainWalk:
    """Recompute the chain from stored columns; never trusts a stored ``this_hash``."""
    walk = ChainWalk()
    cur = conn.execute(
        "SELECT id, ts, operation, agent_id, user_id, memory_id, payload, result, "
        "approved_by, approval_at, prev_hash, this_hash FROM audit_log ORDER BY id"
    )
    cols = [d[0] for d in cur.description]
    in_prefix = True
    prev_recomputed = GENESIS
    prev_id: int | None = None
    for raw in cur:
        row = dict(zip(cols, raw, strict=True))
        aid = int(row["id"])
        walk.rows_checked += 1
        walk.rows[aid] = row
        if row["this_hash"] is None and row["prev_hash"] is None:
            if in_prefix:
                walk.unchained_prefix += 1
            else:
                walk.findings.append(
                    (
                        "CHAIN_UNCHAINED_ROW",
                        "error",
                        "row written after the chain began has no hash",
                        aid,
                    )
                )
            prev_id = aid
            continue
        if not in_prefix and prev_id is not None and aid != prev_id + 1:
            walk.findings.append(
                ("AUDIT_ID_GAP", "warning", f"audit id jumps from {prev_id} to {aid}", aid)
            )
        in_prefix = False
        if row["prev_hash"] != prev_recomputed:
            walk.findings.append(
                ("CHAIN_LINK_BROKEN", "error", "prev_hash does not match the previous row", aid)
            )
        recomputed = compute_this_hash(str(row["prev_hash"] or ""), row)
        if recomputed != row["this_hash"]:
            walk.findings.append(
                ("CHAIN_HASH_MISMATCH", "error", "row content does not match its this_hash", aid)
            )
        walk.recomputed[aid] = recomputed
        # Continue from the recomputed value so one edit does not cascade.
        prev_recomputed = str(row["this_hash"]) if row["this_hash"] else recomputed
        prev_id = aid
    if walk.unchained_prefix:
        walk.findings.insert(
            0,
            (
                "CHAIN_UNCHAINED_PREFIX",
                "info",
                f"{walk.unchained_prefix} audit rows predate the chain",
                None,
            ),
        )
    return walk
