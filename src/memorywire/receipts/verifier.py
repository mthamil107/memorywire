"""Offline verifier for the audit hash chain and signed receipts.

Reads only the sqlite file (read-only; tables ``memories`` and
``audit_log``), the receipts JSONL file and the public key. It never trusts a
receipt field before that receipt's signature verifies, never trusts a
stored ``this_hash`` (it recomputes), never trusts row metadata lineage (it
compares it), and recomputes the provenance label itself.

What a clean report means: the recorded rule (``least_trusted``) ran over the
recorded inputs, the live rows match the signed outputs, and the chain is
intact over receipted ranges. It does not mean the merges were semantically
right. Deleting the log tail together with the last receipt line(s), or
truncating inside the still-open epoch, needs an external anchor to detect.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from memorywire.provenance import least_trusted
from memorywire.receipts.builder import MUTATING_OPERATIONS
from memorywire.receipts.canonical import GENESIS, canonical, sha256_hex
from memorywire.receipts.chain import walk_chain
from memorywire.receipts.models import RECEIPT_FORMAT, receipt_body, rule_hash
from memorywire.receipts.signing import key_id, load_public_key, verify

Severity = Literal["error", "warning", "info"]
Check = Literal["a", "b", "c", "d", "e", "f"]
PublicKeyLike = Path | str | bytes | Ed25519PublicKey | Ed25519PrivateKey


@dataclass(frozen=True)
class Finding:
    code: str
    severity: Severity
    check: Check
    detail: str
    audit_id: int | None = None
    memory_id: str | None = None
    epoch: int | None = None


@dataclass
class VerifyReport:
    ok: bool
    findings: list[Finding] = field(default_factory=list)
    receipts_checked: int = 0
    audit_rows_checked: int = 0
    unchained_prefix: int = 0
    live_rows_checked: int = 0

    def codes(self) -> set[str]:
        return {f.code for f in self.findings}

    def error_codes(self) -> set[str]:
        return {f.code for f in self.findings if f.severity == "error"}

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["findings"] = [asdict(f) for f in self.findings]
        return d


def _leaf_from_live(row: sqlite3.Row) -> dict[str, Any]:
    meta: Any = None
    if row["metadata"]:
        try:
            meta = json.loads(row["metadata"])
        except json.JSONDecodeError:
            meta = None
    merged_from = meta.get("merged_from", []) if isinstance(meta, dict) else []
    content = row["content"]
    return {
        "id": row["id"],
        "content_sha256": sha256_hex(content.encode("utf-8")) if content is not None else None,
        "source": row["source"],
        "deleted": row["deleted_at"] is not None,
        "merged_from_sha256": sha256_hex(canonical(merged_from)),
    }


def _load_receipt_lines(receipts: Iterable[dict[str, Any] | str] | Path | str) -> list[Any]:
    if isinstance(receipts, (Path, str)):
        p = Path(receipts)
        if not p.exists():
            return []
        return [ln for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]
    return list(receipts)


def verify_conn(
    conn: sqlite3.Connection,
    receipts: Iterable[dict[str, Any] | str] | Path | str,
    public_key: PublicKeyLike,
    *,
    strict: bool = False,
    checks: str = "abcdef",
) -> VerifyReport:
    """Verify an open connection against receipts. ``checks`` limits which checks run."""
    saved_factory = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        return _verify(conn, receipts, public_key, strict=strict, checks=checks)
    finally:
        conn.row_factory = saved_factory


def _verify(
    conn: sqlite3.Connection,
    receipts: Iterable[dict[str, Any] | str] | Path | str,
    public_key: PublicKeyLike,
    *,
    strict: bool,
    checks: str,
) -> VerifyReport:
    pub = load_public_key(public_key)
    pub_id = key_id(pub)
    findings: list[Finding] = []

    def add(code: str, sev: Severity, check: Check, detail: str, **kw: Any) -> None:
        findings.append(Finding(code, sev, check, detail, **kw))

    # (a) chain
    walk = walk_chain(conn)
    if "a" in checks:
        for code, sev, detail, aid in walk.findings:
            add(code, sev, "a", detail, audit_id=aid)  # type: ignore[arg-type]

    # (b) receipts: signature first, then nothing else is believed.
    valid: list[dict[str, Any]] = []
    raw_lines = _load_receipt_lines(receipts)
    expected_epoch = 0
    prev_hash = GENESIS
    prev_end: int | None = None
    local_rule = rule_hash()
    for idx, raw in enumerate(raw_lines):
        try:
            data = json.loads(raw) if isinstance(raw, str) else dict(raw)
            if not isinstance(data, dict):
                raise ValueError("receipt is not an object")
            body = receipt_body(data)
            body_bytes = canonical(body)
            sig = data["signature"]
            epoch = int(data["epoch"])
        except (ValueError, TypeError, KeyError) as exc:
            if "b" in checks:
                add("RECEIPT_PARSE_ERROR", "error", "b", f"line {idx}: {exc}")
            continue
        if data.get("signer_key_id") != pub_id:
            if "b" in checks:
                add(
                    "RECEIPT_UNKNOWN_KEY",
                    "error",
                    "b",
                    f"line {idx}: signer is not the supplied key",
                    epoch=epoch,
                )
            continue
        if not verify(pub, body_bytes, str(sig)):
            if "b" in checks:
                add(
                    "RECEIPT_BAD_SIGNATURE",
                    "error",
                    "b",
                    f"line {idx}: signature invalid",
                    epoch=epoch,
                )
            continue
        if "b" in checks:
            this_hash = sha256_hex(body_bytes)
            if data.get("receipt_id") != this_hash:
                add("RECEIPT_ID_MISMATCH", "error", "b", "receipt_id != hash of body", epoch=epoch)
            if data.get("format") != RECEIPT_FORMAT:
                add("RECEIPT_PARSE_ERROR", "error", "b", "unknown format", epoch=epoch)
            if epoch != expected_epoch:
                add(
                    "RECEIPT_EPOCH_GAP",
                    "error",
                    "b",
                    f"expected epoch {expected_epoch}, got {epoch}",
                    epoch=epoch,
                )
            if data.get("prev_receipt_hash") != prev_hash:
                add(
                    "RECEIPT_CHAIN_BROKEN",
                    "error",
                    "b",
                    "prev_receipt_hash does not link",
                    epoch=epoch,
                )
            start = int(data.get("clock_start_ms", 0))
            if prev_end is not None and start < prev_end:
                add(
                    "RECEIPT_CLOCK_REGRESSION",
                    "error",
                    "b",
                    "clock_start before previous clock_end",
                    epoch=epoch,
                )
            if data.get("rule_hash") != local_rule:
                add(
                    "RULE_MISMATCH",
                    "error",
                    "b",
                    "receipt rule differs from local rule",
                    epoch=epoch,
                )
            if sha256_hex(canonical(data.get("outputs", []))) != data.get("outputs_root"):
                add(
                    "OUTPUTS_ROOT_MISMATCH",
                    "error",
                    "f",
                    "outputs_root does not match outputs",
                    epoch=epoch,
                )
        expected_epoch = epoch + 1
        prev_hash = sha256_hex(body_bytes)
        prev_end = int(data.get("clock_end_ms", 0))
        valid.append(data)

    rows = walk.rows
    chained_ids = sorted(a for a, r in rows.items() if r["this_hash"] is not None)
    first_chained = chained_ids[0] if chained_ids else None

    # (c) coverage
    if "c" in checks:
        expected_first = first_chained
        last_covered: int | None = None
        prev_head = GENESIS
        for data in valid:
            ep = int(data["epoch"])
            rng = data.get("audit_range", {})
            fa, la = rng.get("first_audit_id"), rng.get("last_audit_id")
            head = rng.get("chain_head_hash")
            if fa is None or la is None:
                if head != prev_head:
                    add("CHAIN_HEAD_MISMATCH", "error", "c", "empty epoch head differs", epoch=ep)
                continue
            fa, la = int(fa), int(la)
            if expected_first is not None:
                if fa < expected_first:
                    add(
                        "AUDIT_RANGE_OVERLAP",
                        "error",
                        "c",
                        f"range starts at {fa}, expected {expected_first}",
                        epoch=ep,
                    )
                elif fa > expected_first:
                    add(
                        "AUDIT_ROW_UNCOVERED",
                        "error",
                        "c",
                        f"ids {expected_first}..{fa - 1} in no receipt",
                        epoch=ep,
                    )
            missing = [i for i in range(fa, la + 1) if i not in rows]
            if missing:
                add(
                    "AUDIT_RANGE_MISSING_ROWS",
                    "error",
                    "c",
                    f"{len(missing)} receipted audit rows missing (first {missing[0]})",
                    audit_id=missing[0],
                    epoch=ep,
                )
            recomputed_head = walk.recomputed.get(la)
            if recomputed_head is None or recomputed_head != head:
                add(
                    "CHAIN_HEAD_MISMATCH",
                    "error",
                    "c",
                    f"chain head at {la} does not match receipt",
                    audit_id=la,
                    epoch=ep,
                )
            listed = {int(x) for x in data.get("audit_ids", [])}
            for aid in range(fa, la + 1):
                arow_c = rows.get(aid)
                if (
                    arow_c is not None
                    and arow_c["operation"] in MUTATING_OPERATIONS
                    and aid not in listed
                ):
                    add(
                        "UNRECEIPTED_MUTATION",
                        "error",
                        "c",
                        f"{arow_c['operation']} not listed in receipt",
                        audit_id=aid,
                        epoch=ep,
                    )
            for aid in listed:
                if aid < fa or aid > la:
                    add(
                        "AUDIT_RANGE_OVERLAP",
                        "error",
                        "c",
                        f"listed audit id {aid} outside range",
                        audit_id=aid,
                        epoch=ep,
                    )
            expected_first = la + 1
            last_covered = la
            prev_head = str(head)
        tail = [a for a in chained_ids if last_covered is None or a > last_covered]
        if tail:
            add(
                "AUDIT_ROW_UNCOVERED",
                "error" if strict else "warning",
                "c",
                f"{len(tail)} audit rows after the last receipt (open epoch)",
                audit_id=tail[0],
            )

    # Live rows
    live: dict[str, sqlite3.Row] = {
        r["id"]: r
        for r in conn.execute("SELECT id, content, source, metadata, deleted_at FROM memories")
    }

    lineage = [(int(d["epoch"]), e) for d in valid for e in d.get("lineage", [])]
    touched_after: dict[str, int] = {}
    for d in valid:
        for leaf in d.get("outputs", []):
            touched_after[str(leaf["id"])] = int(d["epoch"])

    # (d) provenance
    if "d" in checks:
        for ep, e in lineage:
            child = str(e.get("child_id"))
            expected = least_trusted(list(e.get("parent_sources", [])))
            if expected != e.get("child_source"):
                add(
                    "LINEAGE_RULE_VIOLATION",
                    "error",
                    "d",
                    f"child_source {e.get('child_source')!r} != least_trusted {expected!r}",
                    memory_id=child,
                    epoch=ep,
                )
            aid = e.get("audit_id")
            arow = rows.get(int(aid)) if aid is not None else None
            if arow is not None:
                try:
                    res = json.loads(arow["result"] or "{}")
                except json.JSONDecodeError:
                    res = {}
                if res.get("parent_ids") != e.get("parent_ids") or res.get(
                    "parent_sources"
                ) != e.get("parent_sources"):
                    add(
                        "LINEAGE_AUDIT_MISMATCH",
                        "error",
                        "d",
                        "receipt lineage differs from chained audit row",
                        audit_id=int(aid),
                        memory_id=child,
                        epoch=ep,
                    )
            row = live.get(child)
            if row is not None and touched_after.get(child, ep) <= ep and row["source"] != expected:
                add(
                    "SOURCE_RELABELLED",
                    "error",
                    "d",
                    f"live source {row['source']!r} != {expected!r}",
                    memory_id=child,
                    epoch=ep,
                )
            for pid, psrc in zip(
                e.get("parent_ids", []), e.get("parent_sources", []), strict=False
            ):
                prow = live.get(str(pid))
                if prow is not None and pid != child and prow["source"] != psrc:
                    add(
                        "PARENT_SOURCE_MISMATCH",
                        "warning",
                        "d",
                        f"parent {pid} source changed",
                        memory_id=str(pid),
                        epoch=ep,
                    )

    # (e) forget validation
    forgotten: dict[str, dict[str, Any]] = {}
    for d in valid:
        for fe in d.get("forgotten", []):
            forgotten[str(fe["id"])] = fe
    if "e" in checks:
        parents: dict[str, set[str]] = {}
        for _, e in lineage:
            child = str(e.get("child_id"))
            parents.setdefault(child, set()).update(
                str(p) for p in e.get("parent_ids", []) if str(p) != child
            )
        for mid, row in live.items():
            if row["deleted_at"] is not None:
                continue
            if mid in forgotten:
                add(
                    "FORGOTTEN_ROW_LIVE", "error", "e", "forgotten row is live again", memory_id=mid
                )
                continue
            seen: set[str] = set()
            stack = list(parents.get(mid, ()))
            while stack:
                p = stack.pop()
                if p in seen:
                    continue
                seen.add(p)
                stack.extend(parents.get(p, ()))
            hit = sorted(seen & forgotten.keys())
            if hit:
                add(
                    "LINEAGE_FORGOTTEN_ANCESTOR",
                    "error",
                    "e",
                    f"descends from forgotten {hit}",
                    memory_id=mid,
                )

    # (f) content
    report_live = 0
    if "f" in checks:
        expected_leaf: dict[str, tuple[int, dict[str, Any]]] = {}
        for d in valid:
            for leaf in d.get("outputs", []):
                expected_leaf[str(leaf["id"])] = (int(d["epoch"]), leaf)
        for mid, (ep, leaf) in sorted(expected_leaf.items()):
            row = live.get(mid)
            if row is None:
                fe = forgotten.get(mid)
                if fe is not None and fe.get("hard_delete"):
                    add(
                        "ROW_HARD_DELETED",
                        "info",
                        "f",
                        "hard-deleted by a signed forget",
                        memory_id=mid,
                        epoch=ep,
                    )
                elif leaf.get("content_sha256") is not None:
                    add(
                        "ROW_MISSING",
                        "error",
                        "f",
                        "receipted row is missing",
                        memory_id=mid,
                        epoch=ep,
                    )
                continue
            report_live += 1
            got = _leaf_from_live(row)
            if got["content_sha256"] != leaf.get("content_sha256"):
                add(
                    "CONTENT_MISMATCH",
                    "error",
                    "f",
                    "content differs from receipt",
                    memory_id=mid,
                    epoch=ep,
                )
            if got["source"] != leaf.get("source"):
                add(
                    "SOURCE_MISMATCH",
                    "error",
                    "f",
                    "source differs from receipt",
                    memory_id=mid,
                    epoch=ep,
                )
            if got["merged_from_sha256"] != leaf.get("merged_from_sha256"):
                add(
                    "LINEAGE_METADATA_MISMATCH",
                    "error",
                    "f",
                    "metadata.merged_from differs from receipt",
                    memory_id=mid,
                    epoch=ep,
                )
            if got["deleted"] != leaf.get("deleted"):
                add(
                    "DELETION_STATE_MISMATCH",
                    "error",
                    "f",
                    "deletion state differs from receipt",
                    memory_id=mid,
                    epoch=ep,
                )

    return VerifyReport(
        ok=not any(f.severity == "error" for f in findings),
        findings=findings,
        receipts_checked=len(valid),
        audit_rows_checked=walk.rows_checked,
        unchained_prefix=walk.unchained_prefix,
        live_rows_checked=report_live,
    )


def verify_chain(
    store_path: Path | str,
    receipts_path: Path | str,
    public_key: PublicKeyLike,
    *,
    strict: bool = False,
    checks: str = "abcdef",
) -> VerifyReport:
    """Open ``store_path`` read-only and verify it against ``receipts_path``."""
    uri = Path(store_path).resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        return verify_conn(conn, receipts_path, public_key, strict=strict, checks=checks)
    finally:
        conn.close()
