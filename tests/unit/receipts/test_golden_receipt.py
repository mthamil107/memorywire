"""Golden receipt: fixed key, fixed clock, hand-written events, no live store.

The key below is a public test vector (bytes 0..31). It is never a default
and signs nothing outside this test. Regenerate the fixture only with
MEMORYWIRE_UPDATE_GOLDEN=1.
"""

from __future__ import annotations

import os
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from memorywire.receipts.builder import EpochAccumulator, build_receipt
from memorywire.receipts.canonical import GENESIS, canonical, sha256_hex
from memorywire.receipts.models import AuditEvent

FIXTURE = Path(__file__).parent / "fixtures" / "golden_receipt.jsonl"


def _leaf(
    mid: str, content: str | None, source: str | None, deleted: bool, mf: list[str]
) -> dict[str, object]:
    return {
        "id": mid,
        "content_sha256": sha256_hex(content.encode()) if content is not None else None,
        "source": source,
        "deleted": deleted,
        "merged_from_sha256": sha256_hex(canonical(mf)),
    }


def _build() -> str:
    key = Ed25519PrivateKey.from_private_bytes(bytes(range(32)))
    acc = EpochAccumulator()
    acc.add(AuditEvent(1, "remember", "a1", "m1", {}, {"id": "m1"}, "h1"))
    acc.add(AuditEvent(2, "remember", "a1", "m2", {}, {"id": "m2"}, "h2"))
    acc.add(AuditEvent(3, "recall", "a1", None, {}, {"matched": 1}, "h3"))
    acc.add(
        AuditEvent(
            4,
            "merge",
            "a1",
            "m1",
            {},
            {
                "deleted_ids": ["m2"],
                "survivor_id": "m1",
                "parent_ids": ["m1", "m2"],
                "parent_sources": ["user", "web_page"],
                "merged_source": "web_page",
                "merged_from": ["m1", "m2"],
            },
            "h4",
        )
    )
    outputs = [
        _leaf("m1", "alpha | beta", "web_page", False, ["m1", "m2"]),
        _leaf("m2", "beta", "web_page", True, []),
    ]
    inputs = [_leaf("m2", "beta", "web_page", True, [])]
    r = build_receipt(
        signing_key=key,
        epoch=0,
        prev_receipt_hash=GENESIS,
        clock_start_ms=1_700_000_000_000,
        clock_end_ms=1_700_000_001_000,
        first_audit_id=1,
        last_audit_id=4,
        chain_head_hash="ab" * 32,
        acc=acc,
        inputs=inputs,
        outputs=outputs,
    )
    return r.to_line()


def test_golden_receipt_bytes() -> None:
    line = _build()
    if os.environ.get("MEMORYWIRE_UPDATE_GOLDEN") == "1":
        FIXTURE.parent.mkdir(parents=True, exist_ok=True)
        FIXTURE.write_bytes(line.encode("utf-8"))
    assert FIXTURE.read_bytes() == line.encode("utf-8")
