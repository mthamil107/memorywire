"""Build and sign one receipt per consolidation epoch.

A receipt states that, during one epoch, the recorded provenance rule ran
over the recorded inputs and produced the recorded outputs, and binds that
statement to a range of the audit hash chain. It does not show that the rule
itself is the right rule, nor that a merge was semantically correct.

Inputs simplification (v0.2): ``inputs_root`` is computed at close time over
the leaves of merge parents, forgotten ids and expired ids. Soft-deleted rows
keep their content, so this matches the pre-mutation state for them; a
hard-deleted row contributes ``content_sha256=None``. A pre-mutation hook is
future work.
"""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from memorywire.receipts import chain as audit_chain
from memorywire.receipts.canonical import GENESIS, canonical, sha256_hex
from memorywire.receipts.models import (
    RECEIPT_FORMAT,
    RULE_VERSION,
    AuditEvent,
    Receipt,
    receipt_hash,
    rule_hash,
)
from memorywire.receipts.signing import key_id, sign

ClockFn = Callable[[], float]
MUTATING_OPERATIONS: frozenset[str] = frozenset({"remember", "forget", "merge", "expire"})


def _clock_ms(clock: ClockFn) -> int:
    return round(clock() * 1000)


class EpochAccumulator:
    """Collects audit events for one epoch (pure; no store access)."""

    def __init__(self) -> None:
        self.audit_ids: list[int] = []
        self.lineage: list[dict[str, Any]] = []
        self.forgotten: list[dict[str, Any]] = []
        self.expired: list[dict[str, Any]] = []
        self.touched: set[str] = set()
        self.input_ids: set[str] = set()

    def add(self, event: AuditEvent) -> None:
        if event.operation not in MUTATING_OPERATIONS:
            return
        self.audit_ids.append(event.audit_id)
        res = event.result
        if event.operation == "remember":
            rid = res.get("id")
            if isinstance(rid, str):
                self.touched.add(rid)
        elif event.operation == "merge":
            deleted = [str(i) for i in res.get("deleted_ids", [])]
            self.touched.update(deleted)
            self.input_ids.update(deleted)
            survivor = res.get("survivor_id")
            if isinstance(survivor, str):
                parent_ids = [str(i) for i in res.get("parent_ids", [])]
                self.touched.add(survivor)
                self.input_ids.update(parent_ids)
                self.lineage.append(
                    {
                        "child_id": survivor,
                        "parent_ids": parent_ids,
                        "parent_sources": list(res.get("parent_sources", [])),
                        "child_source": res.get("merged_source"),
                        "merged_from": [str(i) for i in res.get("merged_from", [])],
                        "rule": RULE_VERSION,
                        "audit_id": event.audit_id,
                    }
                )
        elif event.operation == "forget":
            hard = bool(res.get("hard_delete", False))
            reason = res.get("reason")
            for fid in res.get("forgotten_ids", []):
                self.touched.add(str(fid))
                self.input_ids.add(str(fid))
                self.forgotten.append(
                    {
                        "id": str(fid),
                        "reason": reason if isinstance(reason, str) else None,
                        "hard_delete": hard,
                        "audit_id": event.audit_id,
                    }
                )
        elif event.operation == "expire":
            action = str(res.get("action_taken", "forget"))
            for eid in res.get("expired_ids", []):
                self.touched.add(str(eid))
                self.input_ids.add(str(eid))
                self.expired.append({"id": str(eid), "action": action, "audit_id": event.audit_id})


def build_receipt(
    *,
    signing_key: Ed25519PrivateKey,
    epoch: int,
    prev_receipt_hash: str,
    clock_start_ms: int,
    clock_end_ms: int,
    first_audit_id: int | None,
    last_audit_id: int | None,
    chain_head_hash: str,
    acc: EpochAccumulator,
    inputs: list[dict[str, Any]],
    outputs: list[dict[str, Any]],
) -> Receipt:
    """Assemble, hash and sign one receipt. Pure: no store or clock access."""
    inputs_sorted = sorted(inputs, key=lambda leaf: str(leaf["id"]))
    outputs_sorted = sorted(outputs, key=lambda leaf: str(leaf["id"]))
    body: dict[str, Any] = {
        "format": RECEIPT_FORMAT,
        "epoch": epoch,
        "prev_receipt_hash": prev_receipt_hash,
        "clock_start_ms": clock_start_ms,
        "clock_end_ms": clock_end_ms,
        "audit_range": {
            "first_audit_id": first_audit_id,
            "last_audit_id": last_audit_id,
            "chain_head_hash": chain_head_hash,
        },
        "audit_ids": sorted(acc.audit_ids),
        "inputs_root": sha256_hex(canonical(inputs_sorted)),
        "outputs": outputs_sorted,
        "outputs_root": sha256_hex(canonical(outputs_sorted)),
        "lineage": sorted(acc.lineage, key=lambda e: (e["child_id"], e["audit_id"])),
        "forgotten": sorted(acc.forgotten, key=lambda e: (e["id"], e["audit_id"])),
        "expired": sorted(acc.expired, key=lambda e: (e["id"], e["audit_id"])),
        "rule_hash": rule_hash(),
        "signer_key_id": key_id(signing_key),
    }
    body_bytes = canonical(body)
    data = dict(body)
    data["receipt_id"] = sha256_hex(body_bytes)
    data["signature"] = sign(signing_key, body_bytes)
    return Receipt(data=data)


def read_receipts(path: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            out.append(json.loads(line))
    return out


def _last_id_before(receipts: Iterable[dict[str, Any]]) -> int | None:
    last: int | None = None
    for r in receipts:
        v = r.get("audit_range", {}).get("last_audit_id")
        if v is not None:
            last = int(v)
    return last


class ReceiptBuilder:
    """Attach to a store, observe one epoch of audit events, emit a signed receipt.

    Usage::

        builder = ReceiptBuilder(store, key, receipts_path=Path("receipts.jsonl"))
        builder.begin_epoch()
        ...  # merge / forget / expire / remember on the store
        receipt = builder.close_epoch()

    The store must expose ``set_audit_listener``, ``row_leaves`` and ``_tx``
    (the sqlite-vec adapter does). Other adapters are rejected with
    ``TypeError``.
    """

    def __init__(
        self,
        store: Any,
        signing_key: Ed25519PrivateKey,
        *,
        receipts_path: Path | str | None = None,
        clock: ClockFn | None = None,
    ) -> None:
        for attr in ("set_audit_listener", "row_leaves", "_tx", "_conn"):
            if not hasattr(store, attr):
                raise TypeError(
                    f"{type(store).__name__} does not support receipts (missing {attr})"
                )
        self._store = store
        self._key = signing_key
        self._path = Path(receipts_path) if receipts_path is not None else None
        self.clock: ClockFn | None = clock
        self._acc: EpochAccumulator | None = None
        # Events seen between epochs; carried into the next epoch.
        self._pending = EpochAccumulator()
        self._start_ms = 0
        self._next_epoch = 0
        self._prev_hash = GENESIS
        self._prev_last_audit_id: int | None = None
        if self._path is not None:
            existing = read_receipts(self._path)
            if existing:
                last = existing[-1]
                self._next_epoch = int(last["epoch"]) + 1
                self._prev_hash = receipt_hash(last)
                self._prev_last_audit_id = _last_id_before(existing)
        # Listen for the store's whole life so mutations made between epochs
        # are attributed to the next receipt.
        store.set_audit_listener(self.on_audit)

    @property
    def in_epoch(self) -> bool:
        return self._acc is not None

    def _now_ms(self) -> int:
        return _clock_ms(self.clock if self.clock is not None else time.time)

    def begin_epoch(self) -> None:
        if self._acc is not None:
            raise RuntimeError("begin_epoch called while an epoch is open")
        self._acc, self._pending = self._pending, EpochAccumulator()
        self._start_ms = self._now_ms()
        self._store.set_audit_listener(self.on_audit)

    def on_audit(self, event: AuditEvent) -> None:
        """Store audit listener; dispatches by operation."""
        (self._acc if self._acc is not None else self._pending).add(event)

    # Explicit entry points for callers feeding events by hand (same effect).
    record_remember = on_audit
    record_merge = on_audit
    record_forget = on_audit
    record_expire = on_audit

    def close_epoch(self) -> Receipt:
        if self._acc is None:
            raise RuntimeError("close_epoch called without begin_epoch")
        acc = self._acc
        self._acc = None
        conn: sqlite3.Connection = self._store._conn
        with self._store._tx():
            if self._prev_last_audit_id is None:
                row = conn.execute(
                    "SELECT MIN(id) FROM audit_log WHERE this_hash IS NOT NULL"
                ).fetchone()
                first = int(row[0]) if row and row[0] is not None else None
            else:
                first = self._prev_last_audit_id + 1
            row = conn.execute(
                "SELECT MAX(id) FROM audit_log WHERE this_hash IS NOT NULL"
            ).fetchone()
            max_id = int(row[0]) if row and row[0] is not None else None
            head = audit_chain.chain_head(conn)
            first_id: int | None = None
            last_id: int | None = None
            if first is not None and max_id is not None and max_id >= first:
                first_id, last_id = first, max_id
            outputs = self._store.row_leaves(acc.touched)
            inputs = self._store.row_leaves(acc.input_ids)
        receipt = build_receipt(
            signing_key=self._key,
            epoch=self._next_epoch,
            prev_receipt_hash=self._prev_hash,
            clock_start_ms=self._start_ms,
            clock_end_ms=self._now_ms(),
            first_audit_id=first_id,
            last_audit_id=last_id,
            chain_head_hash=head,
            acc=acc,
            inputs=inputs,
            outputs=outputs,
        )
        if self._path is not None:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("a", encoding="utf-8", newline="\n") as fh:
                fh.write(receipt.to_line())
        self._next_epoch += 1
        self._prev_hash = receipt_hash(receipt.data)
        if last_id is not None:
            self._prev_last_audit_id = last_id
        return receipt
