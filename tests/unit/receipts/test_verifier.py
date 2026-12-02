"""Verifier checks (a)-(f), the CLI, and the transformer hook."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from memorywire.models import MemoryType
from memorywire.receipts import ReceiptBuilder, generate_key
from memorywire.receipts.__main__ import main as cli_main
from memorywire.receipts.canonical import GENESIS, canonical, sha256_hex
from memorywire.receipts.chain import compute_this_hash
from memorywire.receipts.models import receipt_body
from memorywire.receipts.signing import save_private_key, sign
from memorywire.receipts.verifier import VerifyReport, verify_chain, verify_conn
from memorywire.transformer import STMToLTMTransformer
from tests.unit.receipts.conftest import Counter, Env


def _verify(env: Env, **kw: object) -> VerifyReport:
    return verify_conn(env.store._conn, env.receipts_path, env.key.public_key(), **kw)  # type: ignore[arg-type]


def _epoch_with_merge(env: Env) -> tuple[str, str]:
    env.builder.begin_epoch()
    a = env.remember("alpha", "user", "e")
    b = env.remember("beta", "web_page", "e")
    env.merge("e", "e")
    env.builder.close_epoch()
    return a, b


def _survivor(env: Env) -> str:
    rec = json.loads(env.receipts_path.read_text().splitlines()[-1])
    return str(rec["lineage"][0]["child_id"])


def test_clean_store_verifies(env: Env) -> None:
    _epoch_with_merge(env)
    rep = _verify(env, strict=True)
    assert rep.ok, rep.findings
    assert rep.receipts_checked == 1


# (a)
def test_a_chain_tamper(env: Env) -> None:
    _epoch_with_merge(env)
    env.store._conn.execute("UPDATE audit_log SET result = '{}' WHERE id = 1")
    assert "CHAIN_HASH_MISMATCH" in _verify(env).error_codes()


# (b)
def test_b_bad_signature_and_unknown_key(env: Env) -> None:
    _epoch_with_merge(env)
    line = json.loads(env.receipts_path.read_text())
    line["lineage"][0]["parent_ids"] = line["lineage"][0]["parent_ids"][:1]
    env.receipts_path.write_text(json.dumps(line) + "\n")
    assert "RECEIPT_BAD_SIGNATURE" in _verify(env).error_codes()
    rep = verify_conn(env.store._conn, env.receipts_path, generate_key().public_key())
    assert "RECEIPT_UNKNOWN_KEY" in rep.error_codes()


def test_b_epoch_gap_and_parse_error(env: Env) -> None:
    for _ in range(3):
        env.builder.begin_epoch()
        env.remember("x", "user")
        env.builder.close_epoch()
    lines = env.receipts_path.read_text().splitlines()
    env.receipts_path.write_text(lines[0] + "\n" + lines[2] + "\nnot json\n")
    codes = _verify(env).error_codes()
    assert {"RECEIPT_EPOCH_GAP", "RECEIPT_CHAIN_BROKEN", "RECEIPT_PARSE_ERROR"} <= codes


# (c)
def test_c_unreceipted_mutation(env: Env) -> None:
    env.store.set_audit_listener(None)  # a write the builder did not witness
    env.remember("outside", "user")  # begin_epoch re-attaches the builder
    env.builder.begin_epoch()
    env.remember("inside", "user")
    env.builder.close_epoch()
    assert "UNRECEIPTED_MUTATION" in _verify(env).error_codes()


def test_c_open_epoch_warning_vs_strict(env: Env) -> None:
    env.builder.begin_epoch()
    env.remember("inside", "user")
    env.builder.close_epoch()
    env.remember("after", "user")
    rep = _verify(env)
    assert rep.ok and "AUDIT_ROW_UNCOVERED" in rep.codes()
    assert "AUDIT_ROW_UNCOVERED" in _verify(env, strict=True).error_codes()


def test_c_missing_rows_and_head(env: Env) -> None:
    _epoch_with_merge(env)
    last = env.store._conn.execute("SELECT MAX(id) FROM audit_log").fetchone()[0]
    env.store._conn.execute("DELETE FROM audit_log WHERE id = ?", (last,))
    codes = _verify(env).error_codes()
    assert {"AUDIT_RANGE_MISSING_ROWS", "CHAIN_HEAD_MISMATCH"} <= codes


def test_c_between_epoch_writes_go_to_next_receipt(env: Env) -> None:
    env.builder.begin_epoch()
    env.remember("in epoch 0", "user")
    env.builder.close_epoch()
    a = env.remember("between 1", "user")
    b = env.remember("between 2", "agent")
    env.builder.begin_epoch()
    r1 = env.builder.close_epoch()
    assert _verify(env, strict=True).ok
    ids = {leaf["id"] for leaf in r1.data["outputs"]}
    assert {a, b} <= ids


def test_c_edit_and_recompute_chain_forward(env: Env) -> None:
    _epoch_with_merge(env)
    conn = env.store._conn
    conn.execute("UPDATE audit_log SET payload = payload || ' ' WHERE id = 1")
    prev = GENESIS
    for row in list(conn.execute("SELECT * FROM audit_log ORDER BY id")):
        this = compute_this_hash(prev, row)
        conn.execute(
            "UPDATE audit_log SET prev_hash=?, this_hash=? WHERE id=?", (prev, this, row["id"])
        )
        prev = this
    rep = _verify(env)
    assert "CHAIN_HEAD_MISMATCH" in rep.error_codes()
    assert "CHAIN_HASH_MISMATCH" not in rep.codes()


# (d)
def test_d_relabel(env: Env) -> None:
    _epoch_with_merge(env)
    env.store._conn.execute("UPDATE memories SET source='user' WHERE id=?", (_survivor(env),))
    codes = _verify(env).error_codes()
    assert {"SOURCE_RELABELLED", "SOURCE_MISMATCH"} <= codes


def test_d_forged_receipt_rule_violation(env: Env) -> None:
    _epoch_with_merge(env)
    data = json.loads(env.receipts_path.read_text())
    data["lineage"][0]["child_source"] = "user"  # wrong under least_trusted
    body = receipt_body(data)
    data["receipt_id"] = sha256_hex(canonical(body))
    data["signature"] = sign(env.key, canonical(body))  # signed by the real key
    env.receipts_path.write_text(json.dumps(data) + "\n")
    assert "LINEAGE_RULE_VIOLATION" in _verify(env).error_codes()


# (e)
def test_e_forgotten_ancestor_and_hard_delete(env: Env) -> None:
    a, b = _epoch_with_merge(env)
    survivor = _survivor(env)
    parent = b if survivor == a else a
    # forget() skips soft-deleted rows, so a merged-away parent cannot be
    # forgotten through the API; revive it first to model the policy gap.
    env.store._conn.execute("UPDATE memories SET deleted_at = NULL WHERE id=?", (parent,))
    env.builder.begin_epoch()
    env.forget(parent, hard=True)
    env.builder.close_epoch()
    rep = _verify(env)
    assert "LINEAGE_FORGOTTEN_ANCESTOR" in rep.error_codes()
    assert "ROW_HARD_DELETED" in rep.codes()
    assert "ROW_MISSING" not in rep.codes()


def test_e_forgotten_row_live(env: Env) -> None:
    env.builder.begin_epoch()
    a = env.remember("x", "user")
    env.forget(a)
    env.builder.close_epoch()
    env.store._conn.execute("UPDATE memories SET deleted_at = NULL WHERE id=?", (a,))
    codes = _verify(env).error_codes()
    assert {"FORGOTTEN_ROW_LIVE", "DELETION_STATE_MISMATCH"} <= codes


# (f)
def test_f_content_metadata_missing(env: Env) -> None:
    _epoch_with_merge(env)
    s = _survivor(env)
    conn = env.store._conn
    conn.execute("UPDATE memories SET content = content || 'x' WHERE id=?", (s,))
    meta = json.loads(conn.execute("SELECT metadata FROM memories WHERE id=?", (s,)).fetchone()[0])
    meta["merged_from"] = meta["merged_from"][:1]
    conn.execute("UPDATE memories SET metadata=? WHERE id=?", (json.dumps(meta), s))
    other = conn.execute("SELECT id FROM memories WHERE id != ?", (s,)).fetchone()[0]
    conn.execute("DELETE FROM memories WHERE id=?", (other,))
    codes = _verify(env).error_codes()
    assert {"CONTENT_MISMATCH", "LINEAGE_METADATA_MISMATCH", "ROW_MISSING"} <= codes


# file-based verify + CLI
def test_cli_exit_codes(env: Env, tmp_path: Path) -> None:
    _epoch_with_merge(env)
    env.store.close()
    keyp = tmp_path / "k" / "receipt_signing_key.pem"
    save_private_key(env.key, keyp)
    pub = tmp_path / "k" / "receipt_signing_key.pub.pem"
    assert verify_chain(env.db_path, env.receipts_path, pub).ok
    args = [
        "verify",
        "--store",
        str(env.db_path),
        "--receipts",
        str(env.receipts_path),
        "--pubkey",
        str(pub),
    ]
    assert cli_main(args) == 0
    other = tmp_path / "o" / "receipt_signing_key.pem"
    save_private_key(generate_key(), other)
    bad = [*args[:-1], str(tmp_path / "o" / "receipt_signing_key.pub.pem")]
    assert cli_main(bad) == 1
    assert cli_main(["verify"]) == 2


# transformer hook
@pytest.mark.anyio
async def test_transformer_tick_emits_receipt(env: Env) -> None:
    clock = Counter()
    builder = ReceiptBuilder(env.store, env.key, receipts_path=env.receipts_path)
    t = STMToLTMTransformer(env.store, clock=clock, receipt_builder=builder, scorer=lambda _i: 1.0)
    await t.push(content="hello", agent_id="a1", type=MemoryType.SEMANTIC, importance=1.0)
    res = await t.tick()
    assert res.receipt is not None and res.consolidated == 1
    assert res.receipt.data["clock_start_ms"] >= 1_700_000_000_000
    assert len(res.receipt.data["audit_ids"]) == 1
    assert _verify(env, strict=True).ok
    plain = STMToLTMTransformer(env.store, clock=clock)
    assert (await plain.tick()).receipt is None
