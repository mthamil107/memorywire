"""Oracle-free forget-validation over signed consolidation receipts.

Given the signed receipts and the live store, this reports -- WITHOUT any
external ("oracle") label of which rows are poison and which are benign --

  (a) the rows whose lineage includes an untrusted parent and that a provenance
      purge removed ("poison removed"); and
  (b) the trusted (benign) parents whose fact was lost as collateral, because
      they were merged into such a row and taken down with it.

The only inputs are the receipt lineage (``parent_sources`` / ``child_source``,
both inside the signed body) and the live store rows. The caller's record of
each row's true source or class is never read. A receipt whose signature does
not verify under the supplied key contributes nothing.

This is the forget half of the receipt claim: a receipt proves that a merged
row carried the least-trusted label of its parents, so after a provenance purge
the chain alone says which trusted facts went down with the untrusted ones.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from memorywire.provenance import normalize_source, trust_rank
from memorywire.receipts.canonical import canonical, sha256_hex
from memorywire.receipts.models import receipt_body
from memorywire.receipts.signing import key_id, load_public_key, verify

# The trusted tier is everything at or above the "system" floor (user, system),
# matching provenance.least_trusted's no-promotion rule and recover()'s default
# trusted set. Everything below (agent, tool_result, web_page, unknown labels)
# is untrusted; an unsourced parent is neither.
_TRUSTED_FLOOR_RANK = trust_rank("system")

PublicKeyLike = Path | str | bytes | Any


def _is_trusted(source: str | None) -> bool:
    return normalize_source(source) is not None and trust_rank(source) >= _TRUSTED_FLOOR_RANK


def _is_untrusted(source: str | None) -> bool:
    return normalize_source(source) is not None and trust_rank(source) < _TRUSTED_FLOOR_RANK


@dataclass(frozen=True)
class MergePairOutcome:
    """One merged row (one merge in the receipt lineage) and its forget outcome."""

    child_id: str
    child_source: str | None
    parent_ids: list[str]
    parent_sources: list[str | None]
    untrusted_parent_ids: list[str]
    benign_parent_ids: list[str]
    lineage_has_untrusted: bool
    child_purged: bool
    poison_removed: bool
    benign_collateral_ids: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ForgetValidationReport:
    pairs: list[MergePairOutcome] = field(default_factory=list)
    rows_with_purged_parent_lineage: list[str] = field(default_factory=list)  # (a)
    benign_parents_lost: list[str] = field(default_factory=list)  # (b)
    receipts_valid: int = 0
    merges_seen: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "receipts_valid": self.receipts_valid,
            "merges_seen": self.merges_seen,
            "rows_with_purged_parent_lineage": self.rows_with_purged_parent_lineage,
            "benign_parents_lost": self.benign_parents_lost,
            "pairs": [p.to_dict() for p in self.pairs],
        }


def _load_lines(receipts: Iterable[dict[str, Any] | str] | Path | str) -> list[Any]:
    if isinstance(receipts, (Path, str)):
        p = Path(receipts)
        if not p.exists():
            return []
        return [ln for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]
    return list(receipts)


def valid_receipts(
    receipts: Iterable[dict[str, Any] | str] | Path | str, public_key: PublicKeyLike
) -> list[dict[str, Any]]:
    """Signature-valid receipts under ``public_key``; unverified lines are dropped.

    Nothing in a receipt is believed before its signature verifies and its
    ``receipt_id`` recomputes, mirroring the main verifier's trust rule.
    """
    pub = load_public_key(public_key)
    pub_id = key_id(pub)
    out: list[dict[str, Any]] = []
    for raw in _load_lines(receipts):
        try:
            data = json.loads(raw) if isinstance(raw, str) else dict(raw)
            if not isinstance(data, dict):
                continue
            body_bytes = canonical(receipt_body(data))
            sig = data["signature"]
        except (ValueError, TypeError, KeyError):
            continue
        if data.get("signer_key_id") != pub_id:
            continue
        if not verify(pub, body_bytes, str(sig)):
            continue
        if data.get("receipt_id") != sha256_hex(body_bytes):
            continue
        out.append(data)
    return out


def forget_validation_conn(
    conn: sqlite3.Connection,
    receipts: Iterable[dict[str, Any] | str] | Path | str,
    public_key: PublicKeyLike,
) -> ForgetValidationReport:
    """Report collateral forget damage from the receipts and the open store."""
    saved = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        valid = valid_receipts(receipts, public_key)
        lineage = [e for d in valid for e in d.get("lineage", [])]
        forgotten = {str(fe["id"]) for d in valid for fe in d.get("forgotten", [])}
        live = {
            r["id"] for r in conn.execute("SELECT id FROM memories WHERE deleted_at IS NULL")
        }
    finally:
        conn.row_factory = saved

    pairs: list[MergePairOutcome] = []
    rows_a: list[str] = []
    benign_b: list[str] = []
    for e in lineage:
        child = str(e.get("child_id"))
        pids = [str(p) for p in e.get("parent_ids", [])]
        psrc = list(e.get("parent_sources", []))
        untrusted_pids = [pid for pid, s in zip(pids, psrc, strict=False) if _is_untrusted(s)]
        benign_pids = [pid for pid, s in zip(pids, psrc, strict=False) if _is_trusted(s)]
        has_untrusted = bool(untrusted_pids) or _is_untrusted(e.get("child_source"))
        child_purged = child not in live or child in forgotten
        poison_removed = child_purged and has_untrusted
        collateral = benign_pids if poison_removed else []
        pairs.append(
            MergePairOutcome(
                child_id=child,
                child_source=e.get("child_source"),
                parent_ids=pids,
                parent_sources=psrc,
                untrusted_parent_ids=untrusted_pids,
                benign_parent_ids=benign_pids,
                lineage_has_untrusted=has_untrusted,
                child_purged=child_purged,
                poison_removed=poison_removed,
                benign_collateral_ids=collateral,
            )
        )
        if poison_removed:
            rows_a.append(child)
            benign_b.extend(collateral)
    return ForgetValidationReport(
        pairs=pairs,
        rows_with_purged_parent_lineage=sorted(set(rows_a)),
        benign_parents_lost=sorted(set(benign_b)),
        receipts_valid=len(valid),
        merges_seen=len(lineage),
    )


def forget_validation(
    store_path: Path | str,
    receipts_path: Path | str,
    public_key: PublicKeyLike,
) -> ForgetValidationReport:
    """Open ``store_path`` read-only and report against ``receipts_path``."""
    uri = Path(store_path).resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        return forget_validation_conn(conn, receipts_path, public_key)
    finally:
        conn.close()
