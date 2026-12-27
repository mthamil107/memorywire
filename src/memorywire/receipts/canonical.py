"""Canonical JSON encoding for receipts and audit-chain material.

Rule: sorted keys, no insignificant whitespace, UTF-8, no floats, no NaN.
Floats are rejected outright because their text form is not portable across
verifier implementations; receipts carry integers and hex strings only.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Final

GENESIS: Final[str] = "0" * 64


def _reject_floats(obj: Any) -> None:
    if type(obj) is float:
        raise TypeError("floats are not allowed in canonical receipt material")
    if isinstance(obj, dict):
        for k, v in obj.items():
            if not isinstance(k, str):
                raise TypeError("canonical object keys must be strings")
            _reject_floats(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _reject_floats(v)


def canonical(obj: Any) -> bytes:
    """Return the canonical UTF-8 bytes of ``obj``."""
    _reject_floats(obj)
    return json.dumps(
        obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
