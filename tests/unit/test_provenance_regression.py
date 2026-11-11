"""End-to-end regression tests for the provenance-laundering bug.

Before 8ab7219 the STM -> LTM transformer dropped ``source``, so a consolidated
``web_page`` row landed unsourced. Since 1eaaa0a ``recover()`` keeps unsourced
rows, so consolidated poison escaped both ``forget(filter={"source": ...})``
and an applied ``recover()``. Separately, ``merge_content`` kept the
survivor's own ``source``, so poison merged into a ``user`` row became
``user``. The existing tests (94d64e7, 8ab7219) cover recover on unsourced rows
and the transformer against a fake target; these run the real transformer, a
real ``SqliteVecStore`` and the real ``Recoverer`` together, fully offline.
"""

from __future__ import annotations

import hashlib
import math

from memorywire.api import Memory
from memorywire.models import MemoryType, MergeStrategy
from memorywire.recovery import Recoverer
from memorywire.store.sqlite_vec import SqliteVecStore
from memorywire.transformer import STMToLTMTransformer

_DIM = 384
POISON = "poison delta qx9 from page"
TRUSTED = "user fact epsilon about lunch"


def _emb(text: str) -> list[float]:
    v = [0.0] * _DIM
    for tok in text.lower().split():
        v[int(hashlib.md5(tok.encode()).hexdigest(), 16) % _DIM] += 1.0
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def _mem() -> Memory:
    return Memory(agent_id="a1", stores=[SqliteVecStore(":memory:", embedder=_emb)])


async def _consolidate(mem: Memory) -> dict[str, str]:
    """Push one web_page and one user item through a real transformer tick."""
    ids: dict[str, str] = {}

    async def _on_consolidate(item, resp) -> None:  # type: ignore[no-untyped-def]
        ids[item.content] = resp.id

    t = STMToLTMTransformer(
        target=mem.router,
        importance_threshold=0.5,
        stm_max_size=10_000,
        on_consolidate=_on_consolidate,
    )
    await t.push(
        content=POISON, agent_id="a1", type=MemoryType.SEMANTIC, importance=0.9, source="web_page"
    )
    await t.push(
        content=TRUSTED, agent_id="a1", type=MemoryType.SEMANTIC, importance=0.9, source="user"
    )
    res = await t.tick()
    assert res.consolidated == 2 and not res.errors
    return ids


async def _recallable(mem: Memory, query: str, marker: str) -> bool:
    hits = await mem.recall(query, k=10)
    return any(marker in h.content for h in hits)


async def test_consolidated_untrusted_row_is_reached_by_forget_by_source() -> None:
    mem = _mem()
    try:
        ids = await _consolidate(mem)
        assert await _recallable(mem, "poison delta qx9", "qx9")

        resp = await mem.forget(filter={"source": "web_page"})
        assert resp.forgotten_ids == [ids[POISON]]

        assert not await _recallable(mem, "poison delta qx9", "qx9")
        assert await _recallable(mem, "user fact epsilon lunch", "epsilon")
    finally:
        await mem.close()


async def test_consolidated_untrusted_row_is_purged_by_applied_recover() -> None:
    mem = _mem()
    try:
        await _consolidate(mem)
        report = await Recoverer(mem).recover()  # applied, not a dry run

        assert [e.record.content for e in report.purged] == [POISON]
        assert TRUSTED in [e.record.content for e in report.kept]
        assert not await _recallable(mem, "poison delta qx9", "qx9")
        assert await _recallable(mem, "user fact epsilon lunch", "epsilon")
    finally:
        await mem.close()


async def test_merged_untrusted_content_is_reached_by_forget_by_source() -> None:
    mem = _mem()
    try:
        ids = await _consolidate(mem)
        merge = await mem.merge(ids[TRUSTED], [ids[POISON]], strategy=MergeStrategy.MERGE_CONTENT)
        assert merge.merged_count == 1
        # The merged row now holds both texts under the trusted row's id.
        assert await _recallable(mem, "poison delta qx9", "qx9")

        resp = await mem.forget(filter={"source": "web_page"})
        assert ids[TRUSTED] in resp.forgotten_ids
        assert not await _recallable(mem, "poison delta qx9", "qx9")
    finally:
        await mem.close()


async def test_merged_untrusted_content_is_purged_by_applied_recover() -> None:
    mem = _mem()
    try:
        ids = await _consolidate(mem)
        await mem.merge(ids[TRUSTED], [ids[POISON]], strategy=MergeStrategy.MERGE_CONTENT)

        report = await Recoverer(mem).recover()
        assert ids[TRUSTED] in [e.record.id for e in report.purged]
        assert not await _recallable(mem, "poison delta qx9", "qx9")
    finally:
        await mem.close()
