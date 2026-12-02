"""Shared fixtures for receipt tests. Keys are generated per test, never stored."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from memorywire.models import (
    ForgetRequest,
    MemoryType,
    MergeRequest,
    MergeStrategy,
    RememberRequest,
)
from memorywire.receipts import ReceiptBuilder, generate_key
from memorywire.store.sqlite_vec import SqliteVecStore
from tests.unit.store.test_sqlite_vec import fake_embedder

AGENT = "a1"


@dataclass
class Env:
    store: SqliteVecStore
    key: Ed25519PrivateKey
    builder: ReceiptBuilder
    receipts_path: Path
    db_path: Path

    def remember(self, text: str, source: str | None = None, entity: str | None = None) -> str:
        meta = {"entity_name": entity} if entity else None
        return self.store._remember_sync(
            RememberRequest(
                agent_id=AGENT,
                type=MemoryType.SEMANTIC,
                content=text,
                source=source,
                metadata=meta,
            )
        ).id

    def merge(self, canonical: str, *dups: str) -> None:
        self.store._merge_sync(
            MergeRequest(
                agent_id=AGENT,
                canonical=canonical,
                duplicates=list(dups),
                strategy=MergeStrategy.MERGE_CONTENT,
            )
        )

    def forget(self, *ids: str, hard: bool = False) -> None:
        self.store._forget_sync(ForgetRequest(agent_id=AGENT, ids=list(ids), hard_delete=hard))


class Counter:
    def __init__(self) -> None:
        self.t = 1_700_000_000.0

    def __call__(self) -> float:
        self.t += 1.0
        return self.t


@pytest.fixture
def env(tmp_path: Path) -> Iterator[Env]:
    db = tmp_path / "s.db"
    store = SqliteVecStore(db, embedder=fake_embedder)
    key = generate_key()
    rp = tmp_path / "receipts.jsonl"
    builder = ReceiptBuilder(store, key, receipts_path=rp, clock=Counter())
    yield Env(store, key, builder, rp, db)
    store.close()
