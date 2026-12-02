# Changelog

All notable changes to memorywire are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project adheres
to [Semantic Versioning](https://semver.org/spec/v2.0.0.html). Until v1.0, breaking
changes may land between minor versions per the spec evolution policy in
[`docs/spec/v0.md`](docs/spec/v0.md).

## [Unreleased]

### Sleep receipts
- Added a hash chain on `audit_log` (`prev_hash`, `this_hash` columns). Existing databases are
  migrated in place; older rows keep NULL hashes and are reported as an unchained prefix.
- Added signed epoch receipts (`memorywire.receipt/1`, Ed25519, JSONL), emitted once per
  consolidation pass when a `ReceiptBuilder` is attached to the transformer.
- Added the `memorywire.receipts` package and a verifier CLI:
  `python -m memorywire.receipts keygen` and `python -m memorywire.receipts verify`.
- Changed `remember`, `merge`, `forget` and `expire`, and the recall-path audit writes, in the
  sqlite-vec adapter to run under `BEGIN IMMEDIATE`, so they are all-or-nothing. Before, the connection ran in autocommit and a
  failed audit insert left the mutation committed.
- Changed the audit append to fail closed: an audit write error now rolls back the operation.
- Added `SqliteVecStore.set_audit_listener`, and lineage fields in the logged `merge` and
  `expire` results (`deleted_ids`, `parent_ids`, `parent_sources`, `merged_source`,
  `merged_from`, `expired_ids`).
- Added `scripts/tamper_suite.py`, which measures detection and false-alarm rates.
- Known limits: tail truncation of the audit log is not detected without an external anchor;
  only the sqlite-vec adapter is chained. See `docs/THREATS.md` section 3.4.
- Design and schema: `docs/spec/v0.2-consolidate.md`.

### Fixed
- **`recover` no longer purges memories that have no `source`.** An absent `source` was
  normalised to `"unknown"`, failed the trusted-set membership test, and was classified
  `PURGE` — so running `memorywire recover` (which applies by default on the CLI) against a
  store written before 0.2.0, when `--source` landed on `remember`, soft-deleted every row
  while reporting `untrusted source 'unknown'`. Absence of provenance is not evidence of
  untrusted origin. Unsourced records are now kept, with the verdict reason
  `clean (no source recorded)` so they stay visible in the report, and are still passed to the
  content detectors — a directive hiding in an unsourced memory is quarantined as before.
  Records with an explicitly untrusted `source` are unaffected.
- `scripts/bump_version.py` read the pre-rename `src/amp/__init__.py` and crashed; it now reads
  `src/memorywire/__init__.py`.
- **`merge_content` no longer launders provenance.** The merged row holds every parent's text
  but kept one parent's `source`: sqlite-vec and pgvector kept the survivor's own label, and
  mem0, Letta and Cognee took the newest parent's. A `web_page` memory merged into a `user` row
  became `user`, so `forget(filter={"source": "web_page"})` missed it and `recover()` kept it.
  The merged row now takes the least-trusted parent source (`memorywire.provenance`).
  `keep_highest_confidence` and `keep_canonical` keep the survivor's own source, since only the
  survivor's text remains; on mem0, `keep_highest_confidence` now takes the winner's source
  instead of the newest parent's.
- **mem0 `forget(filter={"source": ...})` never matched.** `remember` stores the value as
  `amp_source` metadata, but the filter looked up `source`. `source` and `confidence` filter keys
  now map to the stored `amp_source` / `amp_confidence`.

### Added
- `memorywire.provenance`: `TRUST_ORDER` (`user` > `system` > `agent` > `tool_result` >
  `web_page`, then unknown labels) and `least_trusted()`, read at call time so changing the
  constant changes the merge rule. A missing source never hides an untrusted label (`{web_page,
  None}` gives `web_page`) and never promotes a row to a trusted label (`{user, None}` gives
  `None`). Merged rows record their parents in metadata keys `merged_from` (ids) and
  `merged_sources` (each parent's source); no wire-format change. Letta stores these as strings.
- [`docs/provenance-audit.md`](docs/provenance-audit.md): every code path that creates or rewrites
  a row, whether it carries `source`, and the test that covers it.
- Conformance scenarios `untrusted_source_survives_consolidation_and_merge_then_forget_by_source`
  and `merge_content_records_parent_lineage` (18 scenarios × 5 adapters). The pgvector conformance
  mock now evaluates filter clauses instead of matching every row.
- The package version is derived from `v[0-9]*` tags only, so a non-release tag (for example
  `provenance-v1`) cannot change it.
- `purge_unsourced` (default `False`) on `classify()`, `Recoverer`, and the MCP `recover` tool,
  plus `--purge-unsourced` on `memorywire recover`, to opt in to the previous stricter
  behaviour on stores where every legitimate write is known to be source-tagged.
- [`docs/recovery.md`](docs/recovery.md): a "Memories with no source" section, and a note that
  `--dry-run` is opt-in on the CLI while the MCP tool defaults to `dry_run=true`.
- **`quorum_k` on `MemoryRouter`** (default `None`, off). With `quorum_k=N`, `recall` drops any
  item returned by fewer than N distinct child stores before ranking, for `rrf`, `max` and
  `weighted`; the graph-hop boost cannot re-admit a dropped item. No request or response field
  changes. A store registered twice counts once; `quorum_k` above the number of distinct stores
  raises `ValueError`. Measured costs and limits (recall loss when stores disagree, colluding
  stores, ids must be shared across stores, ids are matched but not content):
  [`docs/THREATS.md`](docs/THREATS.md) section 3.3 and
  [`docs/quorum-design.md`](docs/quorum-design.md).
- `scripts/run_adversarial.py`: `--quorum-k`, `--arm cost` (each gold id present in each benign
  store with probability p) and `--arm collusion`. Results in
  `docs/adversarial-results.{rrf,max,weighted}.quorum2.json`, `docs/adversarial-quorum-cost.json`
  and `docs/adversarial-quorum-collusion.json`.

### Changed
- Adversarial-fusion benchmark now sweeps corpus size (50, 200, 1000, 5000) over 5 seeds. The
  earlier "RRF leak 0%" result held only at corpus 50; at corpus 5000 RRF leaks 0.40 with recall@5
  unchanged. Old files kept as `docs/adversarial-results.*.n50.json`; see `docs/benchmarks.md`.
- Paper revision (prepared for arXiv, not yet submitted), README and docs corrected to the new
  adversarial-fusion sweep, the router quorum and its limits, the merge-provenance fixes, the
  100-cell conformance matrix (18 scenarios plus two adapter-type checks) and the current PurgeBench
  figures; every changed number is listed in
  [`docs/paper/REVISION-v5.md`](docs/paper/REVISION-v5.md). Encoding damage repaired in
  `docs/benchmarks.md` and `docs/index.md`.

## [0.5.0] - 2026-08-10

### Added
- **Trust-graph report** (`memorywire graph`, `memorywire.graph`): renders the memory store as a
  self-contained HTML graph (inline SVG, no server/CDN/external calls). Memories are colored by
  recovery verdict (clean / quarantined / purged); sources are squares ringed by trust
  (green = trusted origin, red = untrusted); edges are provenance. Click an untrusted source to see
  its **blast radius** and **purge by provenance** with a live animation.
  - Colorblind-safe palette with redundant shape encoding; hardened against attacker-controlled
    memory content (no script break-out; content escaped everywhere).
  - CLI: `memorywire graph --report out.html [--trusted user,system] [--title ...]`.
- Docs: [`docs/graph.md`](docs/graph.md).

## [0.4.0] - 2026-07-27

### Added
- **LangChain integration** (`memorywire.integrations.langchain`): a drop-in
  `MemorywireChatMessageHistory` (`BaseChatMessageHistory`) that persists messages to memorywire
  with **automatic provenance** — the `source` is derived from the message role
  (`HumanMessage`→`user`, `SystemMessage`→`system`, `AIMessage`→`agent`,
  `ToolMessage`/`FunctionMessage`→`tool_result`). Because tool output (the usual injection vector)
  is auto-tagged untrusted, `recover` works with no manual tagging.
  - `.recover()` / `.arecover()` clean a session scoped to conversation trust
    (`{user, system, agent}`): purge tool-origin poison without deleting the conversation.
  - Sync and async (`aadd_messages`, `aget_messages`, `arecover`).
- `[langchain]` optional dependency group (`langchain-core>=0.3`).
- Docs: [`docs/langchain.md`](docs/langchain.md).

## [0.3.0] - 2026-07-17

### Added
- **MCP server** (`memorywire-mcp`, `memorywire.mcp`): exposes memorywire's operations —
  `remember`, `recall`, `forget`, `merge`, `expire`, and **`recover`** — as MCP tools over stdio.
  Any MCP-aware agent (Claude Desktop, IDE assistants, other clients) gains persistent,
  governable, recoverable memory by adding the server to its client config; no code changes.
  - `remember` exposes `source` (the provenance `recover` relies on).
  - `recover` defaults to `dry_run=true` (safe preview).
  - Configured via `MEMORYWIRE_STORE` / `MEMORYWIRE_AGENT` env vars.
- `[mcp]` optional dependency group and the `memorywire-mcp` console entry point.
- Docs: [`docs/mcp-server.md`](docs/mcp-server.md).

## [0.2.0] - 2026-07-16

### Added
- **Memory-poison recovery** (`memorywire.recovery`, `memorywire recover`): a
  detect → recover → verify capability for compromised agent memory.
  - Provenance is the primary lever — memories from untrusted sources are purged
    (soft-delete by default, `--hard` to hard-delete).
  - A directive hidden inside a **trusted** memory (the *entangled* case) is
    **quarantined** for human review, never silently deleted.
  - Pluggable content detectors: a built-in directive heuristic, any callable
    `content -> bool`, or an OWASP Agent Memory Guard detector.
  - `--dry-run` previews without mutating; `--expire-low-conf` adds a confidence sweep.
  - Library API: `memorywire.recovery.Recoverer`.
- `--source` flag on `memorywire remember` so provenance is set from the CLI.
- Docs: [`docs/recovery.md`](docs/recovery.md); concept + CLI demo GIFs.

### Notes
- Recovery is validated by the external
  [PurgeBench](https://github.com/mthamil107/purgebench) benchmark (provenance-based
  forget is the strongest recovery lever measured).

## [0.1.0] - 2026-06-10

### Added
- Initial public release of the memorywire.
- JSON Schema 2020-12 specification covering 5 operations
  (`remember`, `recall`, `forget`, `merge`, `expire`) over 4 memory types
  (semantic, episodic, procedural, emotional).
- Five backend adapters implementing the `MemoryStore` protocol:
  `sqlite-vec`, `mem0`, `Letta`, `Cognee`, and `pgvector`.
- Memory router with Reciprocal Rank Fusion (RRF, k=60) and an optional
  1-hop graph boost for cross-store recall fusion.
- FSM-based procedural-memory backend powered by `pytransitions`.
- Asynchronous STM &harr; LTM transformer for short-term to long-term
  memory consolidation.
- `amp` CLI exposing `remember`, `recall`, and `forget` subcommands.
- Apache-2.0 licensed protocol and reference implementation.
- Microbenchmark harness, adversarial-fusion sub-experiment, and a
  16-scenario cross-adapter conformance suite.
- 290+ tests passing by default; `ruff` and `mypy --strict` clean.

[Unreleased]: https://github.com/mthamil107/memorywire/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/mthamil107/memorywire/releases/tag/v0.1.0
