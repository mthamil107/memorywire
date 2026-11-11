# Provenance audit

Every code path that creates or rewrites a memory row, whether the row keeps a correct
`source`, and which test proves it. Purges by provenance (`forget(filter={"source": ...})`
and `recover()`) are only as good as this table: a row that loses or upgrades its `source`
on the way into long-term memory cannot be found by either.

Audited on branch `fix/leak-quorum-provenance` (provenance-v1). Paths are given by module
and function rather than line number, so the table does not go stale on the next edit.

## The rule for merged rows

A row is *merged* when its content comes from more than one parent. Only
`MergeStrategy.MERGE_CONTENT` does that; `keep_canonical` and `keep_highest_confidence` keep
one parent's text.

| Strategy | Content of the surviving row | `source` written |
|---|---|---|
| `merge_content` | every parent, joined with `" \| "` | `least_trusted(parents)` |
| `keep_highest_confidence` | the winner's only | the winner's own source |
| `keep_canonical` | the canonical's only (no rewrite) | the canonical's own source |

`least_trusted()` and the order it uses live in one place,
[`src/memorywire/provenance.py`](../src/memorywire/provenance.py):

- `TRUST_ORDER = ("user", "system", "agent", "tool_result", "web_page")`, most trusted first.
  Any other label (including the literal `"unknown"`) ranks below `web_page`. The constant is
  read at call time, so changing it changes the merge rule in every adapter.
- Among labelled parents, the least-trusted label wins. Ties keep the first parent (adapters
  pass the canonical first).
- A missing source (`None`, `""`, whitespace) **never hides a label that a purge needs**:
  `{web_page, None}` gives `web_page`, and `{agent, None}` gives `agent`.
- A missing source **never lets a row be promoted** to a label that `recover()` trusts by
  default (`user`, `system`): `{user, None}` gives `None`. An unsourced row is kept by
  `recover()` by default, which is what it would have been without the merge.
- Ranking strips surrounding whitespace, as `recover()` does, and is case-sensitive, as
  `recover()` is; `"User"` is an unknown label. The chosen parent's original string is
  written unchanged, so existing exact-match filters keep working.

Merged rows also record their lineage in two metadata keys (no wire-format change; `metadata`
accepts any keys):

- `merged_from`: parent memory ids, including the survivor's own id. A parent's own
  `merged_from` is carried forward, so a merge of merges keeps the full list.
- `merged_sources`: each parent's original `source`, in the same order.

The keys are not `amp_`-prefixed because the Letta adapter drops caller keys with that prefix
and mem0 reserves it for its own overlay.

## Audit table

Verdicts: **yes** = the path keeps a correct `source` and a test proves it; **SKIP** = the path
does not exist, writes no row, or the backend cannot express the operation, with the reason.

| # | Code path | Creates / rewrites a row? | Carries `source`? | Covering test | Verdict |
|---|---|---|---|---|---|
| 1 | `transformer.py` `STMToLTMTransformer.tick` (consolidate) | Creates one row per STM item via `remember`; never combines items, never calls an LLM | yes: `source=item.source` (since 8ab7219) | `test_transformer.py::test_consolidation_carries_source_to_ltm`; end to end over a real store: `test_provenance_regression.py::test_consolidated_untrusted_row_is_reached_by_forget_by_source`, `::test_consolidated_untrusted_row_is_purged_by_applied_recover` | yes |
| 2 | `transformer.py` `tick` (evict) | No: drops the STM item and fires `on_evict` | n/a (no row written) | `test_transformer.py::test_tick_evicts_low_importance_aged_item` | yes |
| 3 | `store/sqlite_vec.py` `_merge_sync`, `keep_canonical` / `keep_highest_confidence` | No new content; soft-deletes the losers | yes: survivor untouched | `test_sqlite_vec.py::test_merge_keep_canonical_collapses_duplicates`; `test_merge_provenance.py::test_keep_highest_confidence_keeps_winner_source[sqlite-vec]` | yes |
| 4 | `store/sqlite_vec.py` `_merge_sync`, `merge_content` | **Rewrites the survivor** in place (content, metadata, confidence, `source`) | yes, **fixed in T3**: was the survivor's own source (poison merged into a `user` row stayed `user`); now `least_trusted`, plus lineage | `test_merge_provenance.py::test_merge_content_takes_least_trusted_source[*-sqlite-vec]`, `::test_forget_by_source_reaches_merged_row[sqlite-vec]`, `::test_sqlite_merge_of_merges_keeps_full_lineage`; `test_provenance_regression.py::test_merged_untrusted_content_is_*`; conformance `untrusted_source_survives_consolidation_and_merge_then_forget_by_source[sqlite-vec]` | yes |
| 5 | `store/pgvector_adapter.py` `merge`, `keep_canonical` / `keep_highest_confidence` | No new content; soft-deletes | yes: survivor untouched | `test_pgvector_adapter.py::test_merge_keep_canonical_soft_deletes_duplicates`, `::test_merge_keep_highest_confidence_picks_winner`; `test_merge_provenance.py::test_keep_highest_confidence_keeps_winner_source[pgvector]` | yes |
| 6 | `store/pgvector_adapter.py` `merge`, `merge_content` | **Rewrites the survivor** in place | yes, **fixed in T3**: `_resolve_entity` did not even select `source`; it now does, and the UPDATE writes `least_trusted` plus lineage | `test_pgvector_adapter.py::test_merge_content_writes_concatenated_survivor`; `test_merge_provenance.py::*[pgvector]`; conformance cell `[pgvector]` (mock now honours filters, see row 7) | yes |
| 7 | `store/pgvector_adapter.py` `forget(filter=...)` | Deletes | yes: real SQL is `source = $N` | `test_merge_provenance.py::test_pgvector_mock_forget_honours_source_filter`. The conformance mock used to ignore every filter clause and delete all rows; **fixed in T3** (tests only) | yes |
| 8 | `store/mem0_adapter.py` `merge`, `keep_canonical` | No: deletes the duplicates | yes: canonical untouched | `test_mem0_adapter.py::test_merge_keep_canonical_deletes_only_duplicates` | yes |
| 9 | `store/mem0_adapter.py` `merge` / `_apply_strategy`, `keep_highest_confidence` | **Creates a new row** via `client.add`, deletes the originals | yes, **fixed in T3**: content came from the winner but `amp_source` from the newest sourced parent (metadata union); now the winner's | `test_mem0_adapter.py::test_merge_keep_highest_confidence_picks_top_row`; `test_merge_provenance.py::test_keep_highest_confidence_keeps_winner_source[mem0]` | yes |
| 10 | `store/mem0_adapter.py` `merge` / `_apply_strategy`, `merge_content` | **Creates a new row** via `client.add`, deletes the originals | yes, **fixed in T3**: was the newest sourced parent; now `least_trusted`, plus lineage. `amp_source` is popped, never stored as `None` | `test_mem0_adapter.py::test_merge_content_writes_new_canonical_with_joined_content`; `test_merge_provenance.py::*[mem0]`; conformance cell `[mem0]` | yes |
| 11 | `store/mem0_adapter.py` `forget(filter=...)` / `_record_matches_filter` | Deletes | yes, **fixed in T3**: the filter looked up `metadata["source"]` but `remember` stores `amp_source`, so forget-by-source never matched anything, merge or no merge. `source` and `confidence` keys now map to `amp_source` / `amp_confidence` | `test_merge_provenance.py::test_mem0_forget_by_source_matches_amp_source`, `::test_mem0_forget_by_confidence_matches_amp_confidence` | yes |
| 12 | `store/mem0_adapter.py` `expire` archive / demote | Updates metadata in place (`client.update` with a copy of the existing metadata) | yes: `amp_source` copied, never rebuilt | read-only check (the dict is copied from the record, then one flag or `amp_confidence` is changed) | yes |
| 13 | `store/letta_adapter.py` `merge`, `keep_canonical` | No: deletes the duplicates | yes | `test_letta_adapter.py::test_merge_keep_canonical_deletes_only_duplicates` | yes |
| 14 | `store/letta_adapter.py` `merge` / `_apply_strategy`, `keep_highest_confidence` / `merge_content` | **Creates a new passage**, deletes the originals | yes, **fixed in T3** for `merge_content`: was the newest parent's source (`None` if that parent had none); now `least_trusted`. `keep_highest_confidence` already used the winner's. Lineage is stored but **lossy**: Letta keeps metadata as `amp_kv:<key>=<str(value)>` tags, so the lists come back as strings | `test_letta_adapter.py::test_merge_content_writes_new_canonical_with_joined_content`; `test_merge_provenance.py::*[letta]`; conformance cell `[letta]`. Lineage conformance cell SKIPs for the lossy encoding | yes |
| 15 | `store/letta_adapter.py` `expire` archive / demote | **Re-creates** the passage | yes: `source=overlay.get("source")` | `test_merge_provenance.py::test_expire_rewrite_keeps_source[*-letta]` | yes |
| 16 | `store/cognee_adapter.py` `merge` / `_apply_strategy`, all strategies | `keep_canonical`: no write. Others: **create a new row** via `self.remember`; deleting the originals is a no-op for adapter-synthetic `cog:` ids | yes, **fixed in T3** for `merge_content` (was the newest parent's); lineage kept as JSON lists | `test_cognee_adapter.py::test_merge_content_writes_new_canonical_with_joined_content`, `::test_merge_keep_canonical_does_not_write_new_row`; `test_merge_provenance.py::*[cognee]`; lineage conformance cell `[cognee]` | yes |
| 17 | `store/cognee_adapter.py` `forget(filter={"source": ...})` | Would delete | Cognee stores `source` (AMP_META header) but `forget` accepts only `{"data_id": <uuid>}` filters and raises `ValueError` otherwise | `test_merge_provenance.py::test_cognee_forget_by_source_is_not_supported`; the conformance cell is in `SKIP_OVERRIDES` with this reason | **SKIP**: source-filtered forget is not expressible on this backend (CogneeStore.forget spec-gap) |
| 18 | `store/cognee_adapter.py` `expire` archive / demote | **Re-creates** the row | yes: `source=overlay.get("source")` | `test_merge_provenance.py::test_expire_rewrite_keeps_source[*-cognee]` | yes |
| 19 | `recovery/engine.py` `Recoverer.recover` | No create; purges and quarantines through `Memory.forget` / `Memory.expire` | yes (reads it): enumerates `source` from `SqliteVecStore` rows. Other adapters enumerate nothing unless `records=` is passed | `test_recovery.py::test_applied_recover_does_not_wipe_an_unsourced_store`, `::test_applied_recover_with_purge_unsourced_still_purges`; `test_provenance_regression.py::test_consolidated_untrusted_row_is_purged_by_applied_recover`, `::test_merged_untrusted_content_is_purged_by_applied_recover` | yes |
| 20 | `recovery/strategies.py` `classify` | No | yes (reads it): strips whitespace, compares to the trusted set case-sensitively, keeps `""` / `None` by default | `test_recovery.py` classification tests | yes |
| 21 | `api.py` `Memory.remember` / `forget` / `merge` | Pass through to the router | yes: `source=` on `remember` | `test_graph.py::test_build_graph_nodes_edges_and_trust` (remembers with sources); `test_provenance_regression.py` (all four) | yes |
| 22 | `router.py` `remember` / `forget` / `merge` | Fan-out; builds no rows | yes: the request is passed unchanged | `test_provenance_regression.py` (transformer target is `Memory.router`); `test_router.py` | yes |
| 23 | UI `services.approve` (`ui/src/memorywire_ui/services.py`) | Clears `deleted_at` on a pending row; content and `source` untouched | yes | `ui/tests/test_approvals.py::test_approve_flips_deleted_at_to_null` | yes |
| 24 | UI `services.reject` | Soft-deletes | n/a (no row written) | `ui/tests/test_approvals.py::test_reject_soft_deletes_the_row` | yes |
| 25 | UI `services.apply_co_memorize` (forget / merge ops) | Soft-deletes the secondary only (keep-canonical semantics); no content is combined | yes: primary untouched. No lineage recorded (the UI writes SQLite directly) | `ui/tests/test_co_memorize.py` | yes |
| 26 | UI "reconcile" | **No such path.** No `reconcile` in `ui/`, `src/` or `docs/` | n/a | n/a | **SKIP**: not implemented |
| 27 | `governance/` | Empty package (docstring only) | n/a | n/a | **SKIP**: no code |
| 28 | `mcp/server.py` `remember` | Through `Memory.remember` | yes: `source` parameter | `test_mcp_server.py::test_remember_recall_recover_roundtrip` | yes |
| 29 | `mcp/server.py` `merge` | Through `Memory.merge` to the adapter merges | inherits rows 3-16 | rows 3-16 | yes |
| 30 | `mcp/server.py` `recover` | Through `Recoverer` | inherits rows 19-20 (default trusted set `{user, system}`) | `test_mcp_server.py::test_remember_recall_recover_roundtrip` | yes |
| 31 | `integrations/langchain.py` `aadd_messages` | Through `Memory.remember` | yes: role map human→`user`, system→`system`, ai→`agent`, tool/function→`tool_result`, other→`"unknown"` | `test_langchain.py::test_role_to_source_mapping` | yes |
| 32 | `graph.py` `build_graph` | No (read-only render) | yes (reads it; `None` shown as `unknown`) | `test_graph.py::test_build_graph_nodes_edges_and_trust` | yes |
| 33 | `cli.py` `remember --source` | Through `Memory.remember` | yes | `test_cli.py::test_cli_remember_passes_source_through` | yes |

**Totals: 33 rows; 30 yes, 3 SKIP** (17 cognee forget-by-source, 26 UI reconcile, 27
governance).

## Known limits (not fixed here)

1. **One column, many labels.** A merged row carries one `source`. `{tool_result, web_page}`
   gives `web_page`, so `forget(filter={"source": "tool_result"})` does not reach it.
   `merged_sources` keeps every label, and `recover()` still purges the row because its
   `source` is untrusted.
2. **Soft-deleted parents keep their text.** sqlite-vec and pgvector merges soft-delete the
   losers; `forget(filter=...)` only looks at live rows, so a later hard purge by source does not
   hard-delete those parents.
3. **Merges do not re-embed.** sqlite-vec re-syncs FTS only; pgvector re-syncs nothing. The
   merged row keeps the survivor's old embedding. This affects recall quality, not provenance.
4. **Real mem0 may split a merged row.** With `infer=True`, `client.add` can extract several
   memories from the joined text; the adapter names only the first. Every extracted row gets the
   same metadata (including `amp_source`), but only the first id is returned. The mocks do not
   model this.
5. **`recover()` enumerates SQLite only.** For other adapters pass `records=` explicitly.
6. **Following lineage is not automatic.** `merged_from` lets a later purge find rows derived
   from a purged id; no purge does that yet.

## Paths that need a paid or remote service

None of the tests above. The transformer, `SqliteVecStore` with an injected embedder, the
recovery engine, the router, the UI services and `graph.py` run offline. Real mem0 (OpenAI
embeddings and extraction), real Cognee (`cognify` / `search`) and a Letta server are needed
only for the integration tests, which skip without credentials.
