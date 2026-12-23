"""Signed consolidation receipts, audit hash chain and offline verifier.

A receipt proves that the recorded provenance rule ran over the recorded
inputs in one epoch and binds that to the audit hash chain. It does not prove
that a merge was semantically correct. It is tamper-evident only against a
party that does not hold the signing key.

Public names are loaded lazily so the sqlite-vec store can use the chain
(``canonical``, ``chain``, ``models``) without importing ``cryptography``.
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from memorywire.receipts.builder import ReceiptBuilder, build_receipt
    from memorywire.receipts.models import AuditEvent, Receipt
    from memorywire.receipts.signing import (
        generate_key,
        key_id,
        load_private_key,
        load_public_key,
        save_private_key,
    )
    from memorywire.receipts.forget_validation import (
        ForgetValidationReport,
        MergePairOutcome,
        forget_validation,
        forget_validation_conn,
    )
    from memorywire.receipts.verifier import Finding, VerifyReport, verify_chain, verify_conn

_LAZY: dict[str, str] = {
    "AuditEvent": "models",
    "Receipt": "models",
    "ReceiptBuilder": "builder",
    "build_receipt": "builder",
    "generate_key": "signing",
    "key_id": "signing",
    "load_private_key": "signing",
    "load_public_key": "signing",
    "save_private_key": "signing",
    "Finding": "verifier",
    "VerifyReport": "verifier",
    "verify_chain": "verifier",
    "verify_conn": "verifier",
    "ForgetValidationReport": "forget_validation",
    "MergePairOutcome": "forget_validation",
    "forget_validation": "forget_validation",
    "forget_validation_conn": "forget_validation",
}

__all__ = [
    "AuditEvent",
    "Finding",
    "ForgetValidationReport",
    "MergePairOutcome",
    "Receipt",
    "ReceiptBuilder",
    "VerifyReport",
    "build_receipt",
    "forget_validation",
    "forget_validation_conn",
    "generate_key",
    "key_id",
    "load_private_key",
    "load_public_key",
    "save_private_key",
    "verify_chain",
    "verify_conn",
]


def __getattr__(name: str) -> Any:
    mod = _LAZY.get(name)
    if mod is None:
        raise AttributeError(f"module 'memorywire.receipts' has no attribute {name!r}")
    return getattr(importlib.import_module(f"memorywire.receipts.{mod}"), name)
