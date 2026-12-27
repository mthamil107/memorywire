# Router quorum (`quorum_k`): design note

## Decision

Option (a): the option lives on the router only, as `MemoryRouter(stores, quorum_k=None)`.

- Default off. `None`, or any value of 1 or less, means off, and the router behaves exactly as before.
- No request or response field. No change to the JSON Schemas in `src/memorywire/schemas/`, `docs/spec`,
  `scripts/verify_spec.py`, the conformance suite or the MCP server.
- Not exposed through the `Memory` facade, the CLI or MCP yet. Callers who want it build their own
  `MemoryRouter`.

The other options were (b) a `RecallRequest.quorum_k` field and (c) both, with the request overriding the
router. Both change the wire format.

## Status

This decision was taken in autopilot on 2026-11-11 (decision record D-1), not by the author, and can be
overturned. The upgrade path is (c): add `RecallRequest.quorum_k` later as a per-request override. The
router-level option and its tests stay valid either way.

## Semantics

- **Rule.** After the per-store lists are fused, every item that fewer than `quorum_k` distinct child stores
  returned is dropped. This happens before the graph-hop boost, sorting and truncation to k, so it applies
  the same way to `rrf`, `max` and `weighted`. Surviving items keep exactly the scores and order they would
  have had without quorum. The result may hold fewer than k items, or none; it is never padded.
- **Store identity.** One vote per registered store object (`id(store)`), not per backend name. A store
  registered twice votes once (its fusion contribution is still counted twice, as before). Two distinct
  objects with the same backend name vote separately. A nested `MemoryRouter` is one store and votes once;
  its own `quorum_k` applies inside it. Quorum assumes the registered stores are independent.
- **Errors (decision D-8).** `quorum_k` larger than the number of distinct child stores raises `ValueError`
  at construction. If type filtering leaves at least one but fewer than `quorum_k` eligible stores,
  `recall` raises `ValueError` before any store is called. Zero eligible stores still returns an empty
  result, as before. There is no silent fallback to "quorum off".
- **Stores that fail.** A store that raises during `recall` is logged and contributes no votes. If fewer than
  `quorum_k` stores answered, a WARNING is logged and the (probably empty) result is returned. This is
  fail-closed and never falls back to "quorum off".
- **Graph-hop boost.** The boost runs after the drop and only touches ids still in the fused set, so a
  dropped item can neither be boosted, nor re-admitted, nor serve as an anchor.
- **Bad values.** A `bool` or non-`int` `quorum_k` raises `TypeError`.

## Limits

- **Shared ids (decision D-6).** Quorum matches on `RecallHit.id`. The shipped adapters mint their own id on
  `remember`: sqlite-vec and pgvector use a random UUID (`uuid.uuid4().hex`), Cognee a synthesised id, mem0
  and Letta their native ids. One memory written through the router to two such stores therefore has two
  different ids, and `quorum_k >= 2` returns nothing for it. Quorum is usable only when the stores share an
  id space, for example replicas, or stores loaded with ids assigned upstream. RRF's "two benign stores
  agree" argument rests on the same assumption. A content-level match (for example an optional
  `quorum_key` callable over a content hash) is possible later work, not part of this change.
- **Recall cost.** An item that only one honest store returns is dropped too. When honest stores disagree,
  quorum costs recall (`docs/adversarial-quorum-cost.json`).
- **Collusion.** Rogue stores that return the same fabricated id are independent votes. Quorum holds only
  while fewer than `quorum_k` stores collude and at least `quorum_k` honest stores return the answer
  (`docs/adversarial-quorum-collusion.json`).
- **Ids, not content.** The fused row is copied from the first registered store that returned the id. A
  rogue store registered before an honest one can return a real id with altered content, and that row
  passes quorum if the honest store also returns the id.

Measured numbers: `docs/THREATS.md` section 3.3 and `docs/benchmarks.md`.

## Results files

- `docs/adversarial-results.{rrf,max,weighted}.quorum2.json`: the corpus-size sweep with `quorum_k=2`.
- `docs/adversarial-quorum-cost.json`: recall-cost arm.
- `docs/adversarial-quorum-collusion.json`: collusion arm.

Regenerate with the commands in the docstring of `scripts/run_adversarial.py`.
