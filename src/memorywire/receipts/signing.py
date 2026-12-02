"""Ed25519 signing for receipts.

The private key never lives in the repository. Default location:
``$MEMORYWIRE_RECEIPT_KEY`` or ``~/.memorywire/receipt_signing_key.pem``
(PKCS8 PEM, unencrypted unless ``MEMORYWIRE_RECEIPT_KEY_PASSPHRASE`` is set).

``key_id`` is a 64-bit label for humans, not an identity: verifiers always
check against the key they were given, never one chosen by id.
"""

from __future__ import annotations

import base64
import contextlib
import os
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from memorywire.receipts.canonical import sha256_hex

KEY_ENV = "MEMORYWIRE_RECEIPT_KEY"
PASSPHRASE_ENV = "MEMORYWIRE_RECEIPT_KEY_PASSPHRASE"


def default_key_path() -> Path:
    env = os.environ.get(KEY_ENV)
    if env:
        return Path(env)
    return Path.home() / ".memorywire" / "receipt_signing_key.pem"


def public_key_path_for(private_path: Path) -> Path:
    name = private_path.name
    stem = name[: -len(".pem")] if name.endswith(".pem") else name
    return private_path.with_name(stem + ".pub.pem")


def generate_key() -> Ed25519PrivateKey:
    return Ed25519PrivateKey.generate()


def _passphrase() -> bytes | None:
    p = os.environ.get(PASSPHRASE_ENV)
    return p.encode("utf-8") if p else None


def save_private_key(
    key: Ed25519PrivateKey, path: Path | None = None, *, force: bool = False
) -> Path:
    """Write ``key`` (PKCS8 PEM) and its public key next to it. Refuses to overwrite."""
    path = Path(path) if path is not None else default_key_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(path.parent, 0o700)
    pw = _passphrase()
    enc: serialization.KeySerializationEncryption = (
        serialization.BestAvailableEncryption(pw) if pw else serialization.NoEncryption()
    )
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, enc)
    flags = os.O_CREAT | os.O_WRONLY | getattr(os, "O_BINARY", 0)
    if force:
        flags |= os.O_TRUNC
    else:
        flags |= os.O_EXCL
    fd = os.open(path, flags, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(pem)
    pub_path = public_key_path_for(path)
    pub_pem = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    pub_path.write_bytes(pub_pem)
    return path


def load_private_key(path: Path | None = None) -> Ed25519PrivateKey:
    path = Path(path) if path is not None else default_key_path()
    key = serialization.load_pem_private_key(path.read_bytes(), password=_passphrase())
    if not isinstance(key, Ed25519PrivateKey):
        raise TypeError(f"{path} is not an Ed25519 private key")
    return key


def load_public_key(
    src: Path | str | bytes | Ed25519PublicKey | Ed25519PrivateKey,
) -> Ed25519PublicKey:
    """Load a public key from a PEM path, raw 32 bytes, PEM bytes, or a key object."""
    if isinstance(src, Ed25519PublicKey):
        return src
    if isinstance(src, Ed25519PrivateKey):
        return src.public_key()
    if isinstance(src, bytes):
        if len(src) == 32:
            return Ed25519PublicKey.from_public_bytes(src)
        key = serialization.load_pem_public_key(src)
    else:
        key = serialization.load_pem_public_key(Path(src).read_bytes())
    if not isinstance(key, Ed25519PublicKey):
        raise TypeError("not an Ed25519 public key")
    return key


def public_key_bytes(key: Ed25519PublicKey | Ed25519PrivateKey) -> bytes:
    pub = key.public_key() if isinstance(key, Ed25519PrivateKey) else key
    return pub.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def key_id(key: Ed25519PublicKey | Ed25519PrivateKey) -> str:
    return sha256_hex(public_key_bytes(key))[:16]


def sign(key: Ed25519PrivateKey, body: bytes) -> str:
    """Sign canonical body bytes; return standard padded base64."""
    return base64.b64encode(key.sign(body)).decode("ascii")


def verify(pub: Ed25519PublicKey, body: bytes, signature_b64: str) -> bool:
    try:
        sig = base64.b64decode(signature_b64.encode("ascii"), validate=True)
        pub.verify(sig, body)
    except (InvalidSignature, ValueError, TypeError):
        return False
    return True
