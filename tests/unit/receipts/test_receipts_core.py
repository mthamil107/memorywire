"""Canonicalisation, signing, chain, atomicity and builder tests."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from memorywire.models import MemoryType, MergeRequest, MergeStrategy, RememberRequest
from memorywire.receipts import chain as chain_mod
from memorywire.receipts import generate_key, key_id, load_private_key, load_public_key
from memorywire.receipts.canonical import GENESIS, canonical
from memorywire.receipts.signing import save_private_key, sign, verify
from memorywire.receipts.verifier import verify_conn
from memorywire.store.sqlite_vec import SqliteVecStore
from tests.unit.receipts.conftest import AGENT, Env
from tests.unit.store.test_sqlite_vec import fake_embedder

# ---------------------------------------------------------------- canonical


def test_canonical_sorted_compact_utf8() -> None:
    assert canonical({"b": 1, "a": [1, "é"]}) == '{"a":[1,"é"],"b":1}'.encode()


@pytest.mark.parametrize("bad", [1.5, float("nan"), {"x": [0.0]}])
def test_canonical_rejects_floats(bad: object) -> None:
    with pytest.raises(TypeError):
        canonical(bad)


# ---------------------------------------------------------------- signing


def test_sign_roundtrip_and_wrong_key() -> None:
    k1, k2 = generate_key(), generate_key()
    sig = sign(k1, b"body")
    assert verify(k1.public_key(), b"body", sig)
    assert not verify(k2.public_key(), b"body", sig)
    assert not verify(k1.public_key(), b"bodY", sig)
    kid = key_id(k1)
    assert len(kid) == 16 and kid == key_id(k1.public_key())


def test_save_refuses_overwrite_and_loads_crlf(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "k" / "receipt_signing_key.pem"
    key = generate_key()
    save_private_key(key, path)
    with pytest.raises(FileExistsError):
        save_private_key(generate_key(), path)
    pub_path = tmp_path / "k" / "receipt_signing_key.pub.pem"
    crlf = pub_path.read_bytes().replace(b"\n", b"\r\n")
    pub_path.write_bytes(crlf)
    assert key_id(load_public_key(pub_path)) == key_id(key)
    monkeypatch.setenv("MEMORYWIRE_RECEIPT_KEY", str(path))
    assert key_id(load_private_key()) == key_id(key)


# ---------------------------------------------------------------- chain


def _chain_codes(conn: sqlite3.Connection) -> set[str]:
    return {f[0] for f in chain_mod.walk_chain(conn).findings}


def test_chain_genesis_and_intact(env: Env) -> None:
    for i in range(3):
        env.remember(f"m{i}")
    conn = env.store._conn
    first = conn.execute("SELECT prev_hash FROM audit_log ORDER BY id LIMIT 1").fetchone()[0]
    assert first == GENESIS
    assert _chain_codes(conn) == set()


def test_chain_detects_edit_and_delete(env: Env) -> None:
    for i in range(4):
        env.remember(f"m{i}")
    conn = env.store._conn
    conn.execute("UPDATE audit_log SET payload = payload || ' ' WHERE id = 2")
    assert "CHAIN_HASH_MISMATCH" in _chain_codes(conn)
    conn.execute("DELETE FROM audit_log WHERE id = 3")
    assert "CHAIN_LINK_BROKEN" in _chain_codes(conn)


def test_migration_of_old_schema_db(tmp_path: Path) -> None:
    db = tmp_path / "old.db"
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE audit_log (id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, "
        "operation TEXT NOT NULL, agent_id TEXT, user_id TEXT, memory_id TEXT, "
        "payload TEXT NOT NULL, result TEXT, approved_by TEXT, approval_at INTEGER)"
    )
    for i in range(2):
        conn.execute(
            "INSERT INTO audit_log(ts, operation, payload) VALUES (?, 'recall', '{}')", (i,)
        )
    conn.commit()
    conn.close()
    store = SqliteVecStore(db, embedder=fake_embedder)
    try:
        store._remember_sync(RememberRequest(agent_id=AGENT, content="x", type=MemoryType.SEMANTIC))
        walk = chain_mod.walk_chain(store._conn)
        assert walk.unchained_prefix == 2
        assert [f[1] for f in walk.findings] == ["info"]
    finally:
        store.close()


# ---------------------------------------------------------------- atomicity


def test_failing_audit_rolls_back_merge(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    a = env.remember("alpha", "user", "e")
    env.remember("beta", "web_page", "e")

    def boom(*_a: object, **_k: object) -> tuple[int, str]:
        raise RuntimeError("audit down")

    monkeypatch.setattr(chain_mod, "append_audit", boom)
    with pytest.raises(RuntimeError):
        env.store._merge_sync(
            MergeRequest(
                agent_id=AGENT,
                canonical="e",
                duplicates=["e"],
                strategy=MergeStrategy.MERGE_CONTENT,
            )
        )
    live = env.store._conn.execute(
        "SELECT COUNT(*) FROM memories WHERE deleted_at IS NULL"
    ).fetchone()[0]
    assert live == 2
    src = env.store._conn.execute("SELECT source FROM memories WHERE id=?", (a,)).fetchone()[0]
    assert src == "user"


def test_listener_receives_enriched_merge(env: Env) -> None:
    events = []
    env.store.set_audit_listener(events.append)
    a = env.remember("alpha", "user", "e")
    b = env.remember("beta", "web_page", "e")
    env.merge("e", "e")
    merge = next(e for e in events if e.operation == "merge")
    assert set(merge.result["parent_ids"]) == {a, b}
    assert merge.result["merged_source"] == "web_page"
    assert len(merge.result["deleted_ids"]) == 1


# ---------------------------------------------------------------- builder


def test_builder_misuse_and_epochs(env: Env) -> None:
    with pytest.raises(RuntimeError):
        env.builder.close_epoch()
    env.builder.begin_epoch()
    with pytest.raises(RuntimeError):
        env.builder.begin_epoch()
    env.remember("one", "user")
    r0 = env.builder.close_epoch()
    env.builder.begin_epoch()
    r1 = env.builder.close_epoch()  # empty epoch
    assert (r0.epoch, r1.epoch) == (0, 1)
    assert r1.data["prev_receipt_hash"] == r0.receipt_id
    assert r1.data["audit_range"]["first_audit_id"] is None
    rep = verify_conn(env.store._conn, env.receipts_path, env.key.public_key())
    assert rep.ok, rep.findings


def test_builder_resumes_from_file(env: Env) -> None:
    from memorywire.receipts import ReceiptBuilder

    env.builder.begin_epoch()
    env.remember("one", "user")
    r0 = env.builder.close_epoch()
    b2 = ReceiptBuilder(
        env.store, env.key, receipts_path=env.receipts_path, clock=env.builder.clock
    )
    b2.begin_epoch()
    env.remember("two", "user")
    r1 = b2.close_epoch()
    assert r1.epoch == 1 and r1.data["prev_receipt_hash"] == r0.receipt_id
    assert r1.data["audit_range"]["first_audit_id"] == r0.data["audit_range"]["last_audit_id"] + 1
    rep = verify_conn(env.store._conn, env.receipts_path, env.key.public_key(), strict=True)
    assert rep.ok, rep.findings


def test_builder_rejects_unsupported_store() -> None:
    from memorywire.receipts import ReceiptBuilder

    with pytest.raises(TypeError):
        ReceiptBuilder(object(), generate_key())


def test_receipt_has_no_floats(env: Env) -> None:
    env.builder.begin_epoch()
    env.remember("x", "user")
    r = env.builder.close_epoch()
    canonical(r.data)  # raises on any float
    assert json.loads(r.to_line()) == r.data
