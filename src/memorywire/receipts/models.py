"""Receipt data model ("memorywire.receipt/1").

A receipt is a signed statement that the recorded rule ran over the recorded
inputs during one epoch. It does not show that the rule itself is right.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

from memorywire.provenance import TRUST_ORDER
from memorywire.receipts.canonical import canonical, sha256_hex

RECEIPT_FORMAT: Final[str] = "memorywire.receipt/1"
RULE_VERSION: Final[str] = "least_trusted/1"
_UNSIGNED_FIELDS = ("receipt_id", "signature")


def rule_hash() -> str:
    """Hash of the provenance rule in force (read at call time)."""
    return sha256_hex(
        canonical(
            {
                "trust_order": list(TRUST_ORDER),
                "trusted_floor": "system",
                "rule_version": RULE_VERSION,
            }
        )
    )


def receipt_body(data: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in data.items() if k not in _UNSIGNED_FIELDS}


def receipt_hash(data: dict[str, Any]) -> str:
    return sha256_hex(canonical(receipt_body(data)))


@dataclass(frozen=True)
class Receipt:
    """Thin wrapper over the canonical receipt dict."""

    data: dict[str, Any]

    @property
    def receipt_id(self) -> str:
        return str(self.data["receipt_id"])

    @property
    def epoch(self) -> int:
        return int(self.data["epoch"])

    def to_dict(self) -> dict[str, Any]:
        return dict(self.data)

    def to_line(self) -> str:
        return canonical(self.data).decode("utf-8") + "\n"

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Receipt:
        return cls(data=dict(data))


@dataclass(frozen=True)
class AuditEvent:
    """One chained audit row, delivered to a store's audit listener in-transaction."""

    audit_id: int
    operation: str
    agent_id: str | None
    memory_id: str | None
    payload: dict[str, Any]
    result: dict[str, Any]
    this_hash: str
