---
title: "memorywire: A Vendor-Neutral Wire Format for Agent Memory Operations"
authors: ["Thamilvendhan Munirathinam (Independent Researcher, mthamil107@gmail.com)"]
venue_target: "arXiv preprint (cs.DC primary; cs.AI + cs.SE secondary). USENIX ATC 2026 / NSDI 2027 follow-on."
status: "revision corrected 2026-11-11 (see docs/paper/REVISION-v5.md); not yet submitted to arXiv"
date: 2026-11-11
artifacts: https://github.com/mthamil107/memorywire
---

# memorywire: A Vendor-Neutral Wire Format for Agent Memory Operations

## Abstract

<!-- source (abstract): docs/adversarial-results.rrf.json (commit ac2a620); docs/adversarial-results.*.quorum2.json and docs/adversarial-quorum-cost.json (commit 629e2dd); pytest tests/conformance at commit d1ffe91 (86 passed, 14 skipped, 0 failed); PurgeBench v0.5 (commit fa706cb) results/noise-summary.json -->
Agent-memory frameworks --- mem0, Letta/MemGPT, Cognee, Zep/Graphiti, MemoryOS, MemTensor --- each ship their own SDK, storage layout, and operational vocabulary. There is no shared wire format: every integration is bespoke, every migration rebuilds memory from scratch, and no framework ships a governance surface that lets a human review writes before they enter long-term storage. We present `memorywire`[^prior-work], a JSON-Schema 2020-12 wire format for five memory operations (`remember`, `recall`, `forget`, `merge`, `expire`) over four memory types (semantic, episodic, procedural, emotional), with a `MemoryStore` interface, a fan-out router, and an optional HITL governance channel. We describe an open-source reference implementation with five backend adapters (sqlite-vec, mem0, Letta, Cognee, pgvector); a microbenchmark on a 100-fact / 50-query labelled corpus (42 with non-empty gold ids + 8 no-match probes) achieving recall@5 = 1.000 on the 42 gold-id queries with ingest p50 = 37.8 ms and recall p50 = 40.6 ms; an adversarial-fusion experiment in which one rogue store of three never displaces a gold id under Reciprocal Rank Fusion yet fills 40% of the fused top-5 at corpus size 5,000 (0% only at the 50-memory corpus of earlier versions), and an opt-in `quorum_k` that removes this leak for stores sharing item ids, at a recall cost when honest stores disagree; and a cross-adapter conformance suite passing 86 of 100 cells with zero failures. The contribution is not a new algorithm; it is a packaging of established components into a venue-neutral protocol with an empirically validated reference, positioned to compose with the Model Context Protocol rather than compete with it. We further show that memorywire's provenance field is the strongest lever for *recovering* a poisoned store once it is compromised, when its source labels are accurate, evaluated with our companion benchmark PurgeBench.

## 1. Introduction

### 1.1 The problem: islanded memory frameworks

Agent runtimes that maintain memory across sessions are now a category. Open-source frameworks include mem0, Letta (formerly MemGPT), Cognee, Zep/Graphiti, MemoryOS, and MemTensor MemOS; closed commercial offerings include Oracle's AI Agent Memory and the memory layers shipped inside major hosted-agent platforms. What the category has not produced is a shared wire format. Each framework defines its own SDK surface, JSON shape for memory records, embedding-provider integration, taxonomy (or absence of taxonomy) for memory types, and implicit lifecycle for record creation and deletion. The heterogeneity is non-trivial to bridge: mem0 stores records under a `memories[]` list keyed by `user_id` with a heterogeneous `created_at` representation; Letta stores archival memory keyed by `agent_id` and exposes a `tags` list as the only structured-metadata sink; Cognee mints internal `data_id` UUIDs that are not surfaced through its public `add` API, making per-record deletion impossible from outside the pipeline; sqlite-vec stores tables keyed by an opaque string id (the reference implementation mints a uuid4 hex; the format is not part of the contract); pgvector exposes records through an application-chosen SQL schema. Re-platforming an agent from one framework to another therefore requires a bespoke migrator and field-level losses where the source framework encodes more state than the target's data model holds.

The same heterogeneity means there is no shared *governance* surface. Each framework provides a write API and a read API; none mediate the write with a "diff against current state, present to a human, commit only on approval" workflow. Production governance work such as Taheri's *Governed Memory* (arXiv:2603.17787) enforces write policy automatically across autonomous agents rather than through such a human-approval gate, so this human-in-the-loop workflow has no production implementation an off-the-shelf agent can drop in. Operators who want auditability over what enters long-term memory must build it themselves and accept that the framework can bypass them.

This is the gap memorywire addresses. It is not "we need a better retrieval algorithm" Ã¢â‚¬â€ the algorithms in the category (vector search, hybrid lexical-semantic RRF fusion, graph hop boosts, FSM-encoded procedures, STM/LTM consolidation) are well understood. It is "we need a shared protocol so any client can talk to any backend, any agent can carry its memory across runtimes, and any write can be diffed and approved." Structurally it is the gap MCP closed for *tool use*, applied to *memory*.

### 1.2 Contributions

This paper makes five contributions:

- **C1.** A wire format for five memory operations over four memory types, expressed as JSON Schema 2020-12 (`docs/spec/v0.md`). The operations are `remember`, `recall`, `forget`, `merge`, `expire`; the types are `semantic`, `episodic`, `procedural`, `emotional`. The schemas are vendor-neutral, transport-agnostic (REST-friendly request/response idiom that translates mechanically to JSON-RPC), and explicitly versioned with a breaking-change policy through v0.5.
- **C2.** A reference implementation in Python 3.11+ with five production-backend adapters (sqlite-vec, mem0, Letta, Cognee, pgvector), all implementing a single `MemoryStore` Protocol. The reference includes a memory router that fans operations across N stores in parallel and fuses recall results via Reciprocal Rank Fusion (k=60) with an optional one-hop graph boost, plus a tolerant partial-failure model where a single rogue or unavailable backend cannot crash the operation.
- **C3.** A governance UI implementing a human-in-the-loop diff-and-approve workflow over `remember`, `forget`, and `merge`. Writes flagged `approval_required` are staged behind a `PENDING_APPROVAL_DELETED_AT = -1` sentinel and remain invisible to `recall` until a reviewer commits or rejects them through the UI. The same audit log is the single source of truth for all governance and mutation events.
<!-- source: scripts/run_adversarial.py (sweep mode; commits ac2a620, 629e2dd); tests/conformance/scenarios.py, tests/conformance/test_conformance.py, tests/conformance/conftest.py (mocks); pytest tests/conformance at commit d1ffe91: 86 passed / 14 skipped / 0 failed -->
- **C4.** An empirical evaluation comprising (a) a microbenchmark on 100 hand-authored facts x 50 labelled queries against a real sentence-transformer embedder, (b) an adversarial-fusion experiment that sweeps a 1-of-$N$ rank-0 injection attack across three fusion algorithms (RRF, MAX, weighted), four corpus sizes and five seeds, with and without an optional router quorum, and (c) a cross-adapter conformance suite of 18 protocol-invariant scenarios and two adapter-type checks run against all five shipped adapters (86 PASS / 14 SKIP / 0 FAIL out of 100 cells; sqlite-vec against the real store, the other four against in-process mocks of their client libraries).
- **C5.** A six-adversary threat model with line-level mitigation citations into the reference implementation, plus an open-data artifact (`docs/adversarial-results.{rrf,max,weighted}.json` for the corpus-size sweep and the matching `.quorum2.json` files with quorum on, `docs/adversarial-quorum-cost.json`, `docs/adversarial-quorum-collusion.json`, the original corpus-50 runs as `docs/adversarial-results.*.n50.json`, `docs/provenance-audit.md`, the labelled microbench corpus, the conformance scenario list) sufficient to reproduce every empirical claim without re-running paid evaluators.

### 1.3 Limitations, front-loaded

We state up front what this paper is *not*. It is not a new algorithm: RRF is from Cormack et al. (2009), the four-type taxonomy is from Tulving (1972) and Squire (1992), procedural FSMs use `pytransitions`, and STM/LTM consolidation predates the frameworks we cite Ã¢â‚¬â€ the contribution is composition and standardization, not new substrate. It is not an LLM contribution: we do not train models, propose model-dependent heuristics, or run LongMemEval/LoCoMo/BEAM in v0 (those require gated GPT-4-class graders and are the largest v0.2 deliverable per Ã‚Â§8). And it is not a stabilization paper: memorywire v0 reserves the right to break wire-format compatibility through v0.5 (Ã‚Â§3.7); the IETF Internet-Draft and MCP-WG extension paths in Ã‚Â§2 and Ã‚Â§8 are intent, not commitment.

### 1.4 Paper roadmap

Section 2 places memorywire against prior work in agent memory frameworks, cross-vendor protocols (particularly MCP), and prior production work on memory governance. Section 3 specifies the wire format: operations, types, the `MemoryStore` Protocol, router semantics, and the governance channel. Section 4 describes the reference implementation including the five backend adapters, the procedural-memory FSM backend, the STMÃ¢â€ â€LTM transformer, and the governance UI. Section 5 reports the empirical evaluation. Section 6 is the threat model. Section 7 details the relationship to MCP. Sections 8 and 9 lay out future work and the bet we are making.

<!-- source: docs/paper/REVISION-v5.md (every changed number, old and new value, reason, source file, evidence commit) -->
**Changes in this revision.** This revision corrects the adversarial-fusion result: the 0.00 attacker leak under RRF that earlier versions reported held only at the 50-memory corpus they used; the result is now reported across corpus sizes with five seeds, alongside an optional router quorum with its measured cost and limits (Section 5.2). It also corrects the PurgeBench figures and their caveats, the conformance matrix (now 100 cells), and the RRF consensus arithmetic, and it reports provenance defects in merge that were found and fixed (Section 5.4). The full list of changed numbers, with old and new values and source files, is in `docs/paper/REVISION-v5.md`.

## 2. Background and Related Work

### 2.1 Memory in LLM agents

The first wave of LLM-agent frameworks treated memory as a side-effect of the conversation log; the next externalized it into a vector store ("RAG over your own logs"); the current wave, beginning roughly with MemGPT (Packer et al.) and continuing through mem0, Cognee, Zep/Graphiti, MemoryOS, and MemTensor, separates memory into named tiers (short-term working, long-term semantic, episodic, procedural) with explicit lifecycle operations (consolidate, expire, merge).

The frameworks differ in which tiers they emphasize. MemGPT/Letta exposes a hierarchical "core memory" + "archival memory" model with explicit `core_memory_append` / `archival_memory_insert` tools. Mem0 emphasizes user-scoped facts with an internal LLM-assisted dedupe pass. Cognee constructs a knowledge graph and exposes traversal as the primary recall primitive. Zep/Graphiti adds temporal edges over a graph. MemoryOS positions itself as an OS-shaped memory layer; MemTensor MemOS extends this with multi-tenant scoping.

None of these frameworks publishes a wire format that another framework adopts. The closest thing to a shared shape is mem0's request structure, informally copied by smaller projects, but mem0's API is the surface of one library, not a specification Ã¢â‚¬â€ it can change between releases.

### 2.2 Cross-vendor protocols: MCP as template

The Model Context Protocol (modelcontextprotocol.io) is the most successful recent cross-vendor protocol in the agent space. MCP is a JSON-RPC protocol over stdio or HTTP standardizing how an agent runtime exchanges *context* with a server process; its public surface is five primitives Ã¢â‚¬â€ tools, resources, prompts, sampling, and roots/elicitation Ã¢â‚¬â€ and it has been adopted by Anthropic, OpenAI, Google's Gemini ecosystem, Cloudflare, and many smaller server implementations.

MCP does not define a memory primitive. A backend can be *wrapped* in MCP Ã¢â‚¬â€ exposing `remember` / `recall` / `forget` as three tools is a fifteen-minute integration Ã¢â‚¬â€ but the wrapping is lossy: operations flatten into opaque tools, the type taxonomy collapses into a string parameter, and the governance channel sits entirely outside MCP. We discuss the AMPÃ¢â‚¬â€œMCP relationship at length in Ã‚Â§7; the short version is that memorywire is what MCP would be if MCP had a memory primitive, built as a standalone spec so the design can stabilize without blocking on MCP-WG governance, with intent to propose it as an MCP extension at v0.5. The standalone-first, propose-upstream-later pattern follows Cloudflare's Web Bot Auth precedent (`draft-meunier-web-bot-auth-architecture`).

### 2.3 Reciprocal Rank Fusion

The memory router's default fusion algorithm is Reciprocal Rank Fusion (RRF) from Cormack, Clarke, and Buettcher (2009), who showed that RRF outperforms Condorcet and individual rank-learning methods on TREC tasks. The formula is

$$
\text{score}(d) = \sum_{i \in S} \frac{1}{k + r_i(d)}
$$

where $S$ is the set of ranked lists, $r_i(d)$ is the rank of document $d$ in list $i$, and $k$ is a smoothing constant (60 in the original paper; memorywire uses the same value as a sensible default). RRF has two properties that matter for our setting: (a) it is *score-independent* Ã¢â‚¬â€ the input lists' raw scores do not enter the fusion, only their ranks do; (b) it is *additive across stores* Ã¢â‚¬â€ the contribution of an item to the fused score is the sum of its per-list contributions. Together they stop a rogue store from winning by inflating its raw scores, which score-sensitive fusion cannot prevent. They do not stop it from filling top-$k$ slots that the honest stores leave to single votes; Section 5.2 measures how far that goes.

### 2.4 Human-memory taxonomy

memorywire's four memory types Ã¢â‚¬â€ `semantic`, `episodic`, `procedural`, `emotional` Ã¢â‚¬â€ are drawn from the human-memory taxonomy in cognitive-science literature. Tulving (1972) introduced the semantic / episodic distinction; Squire (1992) elaborated the declarative / nondeclarative hierarchy in which procedural memory sits as a nondeclarative subtype. The `emotional` type is included as a first-class tag rather than buried in metadata because affective associations are operationally distinct in agent workflows (they often trigger or suppress specific tools) and because the alternative Ã¢â‚¬â€ encoding them as semantic facts with a sentiment field Ã¢â‚¬â€ collapses the distinction at the wire-format layer where it matters most.

We do not claim that the four-type taxonomy is the *correct* one in any deep sense. We claim only that it is the taxonomy most often referenced by the existing memory frameworks (Letta, MemoryOS, MemTensor all cite Tulving/Squire) and that pinning it at the wire-format layer is more useful than leaving the choice to each backend.

### 2.5 Human-in-the-loop approval for agent actions

The governance channel in memorywire implements a human-in-the-loop diff-and-approve workflow: when an agent proposes to write a memory, the system computes a structured diff between the proposed write and the current state, presents the diff to a human reviewer, and commits the write only on approval. This contrasts with production governance for autonomous agents such as Taheri's *Governed Memory* (arXiv:2603.17787, 2026), which enforces write policy automatically rather than routing writes through a human gate. The workflow generalizes to any state mutation; memorywire applies it to `remember`, `forget`, and `merge`, and excludes `recall` and `expire` from the default approval surface (with `recall` flagged for v0.2 reconsideration; see Ã‚Â§6).

Diff-and-approve as a review discipline is not itself novel — it mirrors code review and change-management gates. What is new here is its standardization at the wire-format layer: memorywire defines a `governance` JSON schema for the diff-and-approve message and ships a reference UI that any backend adapter inherits transparently. An agent calling `remember(content="Ã¢â‚¬Â¦", approval_required=true)` gets the governance flow regardless of which of the five backends actually stores the row.

## 3. The memorywire Wire Format

### 3.1 Design goals

Four explicit goals shaped the v0 surface.

**Small surface.** Five operations, four types, one optional governance channel. The operations are the smallest set we found that cover every workflow exhibited by the surveyed frameworks: `remember` (write), `recall` (read), `forget` (delete), `merge` (deduplicate), `expire` (apply a TTL policy). Adding more operations is straightforward; we resisted doing so in v0 because every new operation is a new schema to keep stable through the v1.0 freeze.

**Schema-pinned.** Every operation has a JSON Schema 2020-12 file in `src/memorywire/schemas/operations/`. Validation runs at the boundary; backends accept already-parsed `pydantic` models that mirror the schemas exactly. The schemas are the source of truth, the models are the convenience layer.

**Stateless.** Each operation request carries the `agent_id` (and optional `user_id`) it operates under; the router does not keep per-session state. This is what makes the protocol portable across transports Ã¢â‚¬â€ REST today, JSON-RPC tomorrow, any future cross-language port without redesigning the wire format.

**Async-first.** The `MemoryStore` Protocol's methods are `async def`. The router uses `asyncio.gather` with `return_exceptions=True` for fan-out, so per-store failures do not cascade. Sync convenience wrappers are layered above through `asgiref` for callers who want them; the canonical path is async.

### 3.2 Operations

Each operation has a request schema and a response schema. We summarize the request side here; full schemas live in `src/memorywire/schemas/operations/` and worked examples in `docs/spec/examples/`.

**`remember`** writes a new memory. Required: `agent_id`, `type` (one of four type tags), `content`. Optional: `user_id`, `metadata` (free-form JSON), `confidence` (float in [0,1], default 1.0), `source`, `expires_at` (Unix epoch ms), `approval_required` (bool, default false). `type` is pinned at write time so the router can route procedural writes to the FSM backend; `confidence` is first-class because every surveyed framework either has a confidence equivalent or asks for one.

**`recall`** reads memories. Required: `agent_id`, `query`. Optional: `k` (1Ã¢â‚¬â€œ1000, default 5), `types` (filter subset), `hops` (0Ã¢â‚¬â€œ3, default 0), `fusion` (`rrf`/`max`/`weighted`, default `rrf`), `filter`, `fresher_than_days`. `fusion` is exposed because the right choice depends on the operator's trust model (see Ã‚Â§5.2).

**`forget`** deletes memories. Required: `agent_id`, plus at least one of `ids` or `filter` (the spec rejects requests with neither Ã¢â‚¬â€ no-scope-mass-delete protection). Optional: `hard_delete` (bool, default false), `reason`. Default soft delete preserves the audit trail; hard delete is available for GDPR takedowns.

**`merge`** collapses duplicates. Required: `agent_id`, `canonical`, `duplicates`. Optional: `strategy` (one of `keep_canonical` / `merge_content` / `keep_highest_confidence`, default `keep_canonical`). Pinning the strategies at the wire-format layer means portable agent code does not need to know which framework's internal dedupe will fire.

**`expire`** applies a TTL policy. Required: `agent_id`. Optional: `policy` (ANDed `older_than_days`, `type`, `confidence_below`, `no_recall_in_days` predicates) and `action` (`forget`/`archive`/`demote`, default `forget`). Every framework has some notion of "delete old episodics" or "down-rank cold facts," each expressed differently; memorywire pins the predicate DSL and action vocabulary.

### 3.3 Memory types

The four memory types are drawn from Ã‚Â§2.4. Their definitions in memorywire v0 are:

| Type | Definition | Example |
|------|------------|---------|
| `semantic` | General facts, concepts, declarative knowledge | "Alice is allergic to peanuts" |
| `episodic` | Specific past events with time/place context | "On 2026-05-20 Alice told me she was nervous about her flight" |
| `procedural` | How-to knowledge, FSM-encoded procedures | The state machine for "book a flight" |
| `emotional` | Affective associations with experiences | "Alice expressed anxiety when discussing flights" |

Backends may store all four types in a single table with a `type` column or shard by type. The wire format does not constrain storage strategy; it does require that the `type` tag round-trips through `remember` Ã¢â€ â€™ `recall` losslessly.

### 3.4 The `MemoryStore` Protocol and capability declarations

A backend adopts memorywire by implementing the `MemoryStore` Protocol (Python; the same shape ports trivially to other languages):

```python
class MemoryStore(Protocol):
    async def remember(self, req: RememberRequest) -> RememberResponse: ...
    async def recall(self,   req: RecallRequest)   -> RecallResponse:   ...
    async def forget(self,   req: ForgetRequest)   -> ForgetResponse:   ...
    async def merge(self,    req: MergeRequest)    -> MergeResponse:    ...
    async def expire(self,   req: ExpireRequest)   -> ExpireResponse:   ...
    async def health(self) -> dict[str, Any]: ...
    @property
    def capabilities(self) -> set[str]: ...
```

`capabilities` declares the optional surface a backend supports Ã¢â‚¬â€ e.g. `{"semantic", "episodic", "vector", "fts", "graph", "procedural", "recall_tracking"}`. The router consults `capabilities` to skip stores that do not support a given operation. This is what lets a single router compose a vector-only adapter with a graph-only adapter without the caller needing to know which fields each backend honors.

### 3.5 The memory router

The router (`src/memorywire/router.py`) is itself a `MemoryStore`. It is constructed over N child stores and fans each operation across them. For `remember`, the default policy is `fan_out`: write to every child store. For `recall`, every store is queried in parallel and the results are fused. For `forget`, `merge`, `expire`, fan-out aggregates per-store responses with per-store errors preserved.

**Fusion math.** Three fusion algorithms are exposed:

- **RRF (default).** Per the formula in Ã‚Â§2.3, with $k=60$:
  $$\text{score}(d) = \sum_{i \in S} \frac{1}{60 + r_i(d)}$$
  The item's own per-list score is ignored; only its rank in each list contributes (`src/memorywire/router.py:480-509`).
- **MAX.** $\text{score}(d) = \max_{i \in S} s_i(d)$ where $s_i(d)$ is the raw score in list $i$. Score-sensitive.
- **WEIGHTED.** $\text{score}(d) = \sum_{i \in S} w_i \cdot s_i(d)$ with per-store weights $w_i$ from router config. Score-sensitive.

**Graph-hop boost.** When a recall request sets `hops > 0` and at least one child store declares `graph` capability, the router applies a multiplicative boost to fused items whose neighbours are also in the fused set:

$$
\text{final}(d) = \text{rrf}(d) \cdot \left(1 + \frac{0.1}{1 + \text{hop\_dist}(d)}\right)
$$

The boost only fires for items already in the fused set; new neighbours are not introduced (per `src/memorywire/router.py:570-590`). This avoids amplifying a malicious graph store's ability to inject content (see Ã‚Â§6.3).

**Partial-failure model.** Fan-out uses `asyncio.gather(..., return_exceptions=True)` (`src/memorywire/router.py:299-302, 401-404`). A backend that throws or times out is logged but does not abort the operation; the router proceeds with results from the surviving stores. This is what makes a five-adapter router tolerant in practice Ã¢â‚¬â€ a transient mem0 outage does not blank the recall.

<!-- source: src/memorywire/router.py:512-535 (_drop_below_quorum, commit 629e2dd); docs/quorum-design.md -->
**Quorum (optional).** `MemoryRouter(quorum_k=q)` drops every item that fewer than $q$ distinct child stores returned, before ranking and before the graph-hop boost, so the boost cannot re-admit it (`src/memorywire/router.py:512-535`). It is off by default, applies to all three fusions, changes no wire field, and was implemented after release 0.5.0 (unreleased at the time of writing). Agreement is counted by item id; Section 5.2 and Section 6.3 give its cost and limits.

### 3.6 The governance channel

When the host wires in a `GovernanceClient`, `remember` / `forget` / `merge` operations carrying `approval_required: true` (or matching a policy rule) are routed through governance before commit. The governance review request is a JSON object carrying `operation` (one of `remember`/`forget`/`merge`), `agent_id`, the original `request`, a structured `diff` against current state, and an optional `reasoning` string. The governance response carries `approved` (bool), `reviewer` (identity), `reviewed_at` (Unix epoch ms), and an optional `reason`. The reference UI layers an opt-in approval-learning loop on top: track which patterns the reviewer always approves / rejects and auto-allow after N consistent decisions, with every fired decision still journaled to the audit log.

Excluding `recall` from the default governance surface is a v0 trade-off. Recall budgets and read-side approval are tracked for v0.2 (Ã‚Â§8.3); until then, the audit log captures every `recall` call (`operation = 'recall'`) so high-rate exfiltration is observable post-hoc, if not preventable.

### 3.7 Spec versioning and backwards-compatibility rules

memorywire v0 is a draft. Breaking changes are allowed through v0.5; v0.5 stabilizes; v1.0 freezes. The rules are:

- New *optional* fields Ã¢â‚¬â€ allowed at any time.
- New *required* fields Ã¢â‚¬â€ minor version bump, deprecation period.
- *Removed* fields Ã¢â‚¬â€ major version bump only.
- New *memory types* Ã¢â‚¬â€ minor version bump.

The intent is to publish memorywire v0.5 as an IETF Internet-Draft (`draft-<name>-memorywire-00`) and, in parallel, propose adoption as an MCP extension (`mcp.memory.v0` or similar; see Ã‚Â§7). Both outcomes are acceptable; neither is committed.

## 4. Reference Implementation

The reference implementation lives in `src/memorywire/` (the SDK and adapters) and `ui/` (the governance UI). It is Python 3.11+, Apache-2.0 licensed for the protocol and reference; the Pro UI ships under the Fair Source License (FSL). Non-test source totals roughly 15k lines of Python (8.4k in `src/memorywire/`, 2.4k in `ui/src/`, 4.2k in `scripts/`) plus the JSON-Schema files and the HTMX templates, with another 10k lines of test code under `tests/`.

### 4.1 Architecture overview

The full runtime is shown in **Figure 1**. A client (the `amp.Memory` SDK or the `amp` CLI) issues one of the five spec operations against the `Memory` facade (`src/memorywire/api.py`), which validates the request against the operation's JSON Schema and delegates to the `MemoryRouter`. The router fans the operation across the configured backend adapters in parallel; for `recall` it fuses the per-store result sets via RRF (k=60) with an optional one-hop graph boost. Five adapters ship out of the box: sqlite-vec, mem0, Letta, Cognee, pgvector. Procedural memory takes a side path: `type=procedural` writes are normalized into a `pytransitions`-compatible FSM blob and persisted via sqlite-vec. The STMÃ¢â€ â€LTM transformer is an async background task that scores short-term items and promotes or evicts them through the router. An optional governance plane (UI + append-only audit log) intercepts writes that require human review and shares the SQLite database with the sqlite-vec adapter so reviewers can diff a pending write against the live state without a separate sync channel.

> **Figure 1.** memorywire architecture. A client (SDK or CLI) issues one of the five spec operations against the `Memory` facade, which validates the request and delegates to the `MemoryRouter`. The router fans out across heterogeneous backend adapters (sqlite-vec, mem0, Letta, Cognee, pgvector) and fuses recall results with Reciprocal Rank Fusion (k=60) plus an optional one-hop graph boost. Procedural writes take a parallel FSM path. The STMÃ¢â€ â€LTM transformer runs as an async background task that promotes or evicts short-term items. An optional governance plane (UI + append-only audit log) intercepts writes that require human review and shares the SQLite database with the sqlite-vec adapter. Source: `docs/architecture.png` (vector source at `docs/architecture.svg`).

### 4.2 The five backend adapters

Table 1 summarizes the five shipped adapters, the capabilities each declares, and the memorywire fields each can losslessly round-trip versus the fields each encodes as backend metadata.

**Table 1.** Backend adapters and their fidelity against the memorywire wire format. "Native" means the field is stored in a first-class column or property of the backend's data model; "encoded" means the field is round-tripped through a backend metadata sink (e.g. Letta's `tags` list, mem0's `metadata` dict); "Ã¢â‚¬â€" means the field is supported but not surfaced to the backend (typically because the router consumes it before fan-out).

| Adapter      | URL scheme        | Capabilities                                                                  | `confidence`     | `source`         | `expires_at`     | structured `metadata`         |
|--------------|-------------------|-------------------------------------------------------------------------------|------------------|------------------|------------------|-------------------------------|
| sqlite-vec   | `sqlite-vec://`   | semantic, episodic, procedural, emotional, vector, fts, recall_tracking       | native           | native           | native           | native (JSON column)          |
| mem0         | `mem0://`         | semantic, episodic, vector                                                    | encoded          | encoded          | encoded          | native (lossless)             |
| Letta        | `letta://`        | semantic, episodic, vector                                                    | encoded (`tags`) | encoded (`tags`) | encoded (`tags`) | lossy (flat KV via `amp_kv:`) |
| Cognee       | `cognee://`       | semantic, episodic, vector, graph                                             | encoded          | encoded          | encoded          | lossy (graph attrs)           |
| pgvector     | `pgvector://`     | semantic, episodic, procedural, emotional, vector, recall_tracking, governance | native           | native           | native           | native (JSONB)                |

The two adapters with full lossless fidelity (sqlite-vec, pgvector) are the SQL-backed ones; they own their schema and can add the columns memorywire needs. pgvector ships every memory type plus recall-tracking and the governance sentinel; sqlite-vec adds FTS5 keyword indexing on top of the vector path. The three SDK-wrapping adapters (mem0, Letta, Cognee) inherit whatever fidelity their upstream offers and back-fill the rest through metadata encoding. The conformance suite in Ã‚Â§5.3 quantifies what each adapter can and cannot do.

### 4.3 The FSM procedural-memory backend

Procedural memory in memorywire is stored as a JSON-serialized finite-state machine compatible with the `pytransitions` library. The shape is intentionally minimal Ã¢â‚¬â€ `name`, `initial`, `states`, `transitions`, `current`, `metadata` Ã¢â‚¬â€ so backends may extend it with their own state-machine semantics; v0 deliberately does not standardize action handlers.

In v0 the FSM JSON is carried as a string inside `RememberRequest.content`; promoting it to a structured typed field is tracked for v0.2. The FSM backend wraps `pytransitions` with a strict-validation layer that allow-lists transition keys to `{trigger, source, dest, conditions, unless}` and rejects `before` / `after` / `prepare` Ã¢â‚¬â€ the three pytransitions keys that resolve dotted-string callbacks via `__import__` and would otherwise enable RCE at trigger time (`src/memorywire/procedural.py:44-59`). `conditions` and `unless` strings are restricted to bare identifiers (no `.`) so they resolve only to attributes on a private `_ProcedureModel`. The sandbox is enforced at two layers: validation at parse time and key-stripping at construction time.

### 4.4 The STMÃ¢â€ â€LTM transformer

Short-term memory in memorywire is the most recent N items per `(agent_id, user_id)` window; long-term memory is everything else. The transformer is an always-on async background task that runs on an interval (default 60 s) and, for each window, scores STM items along recency, salience (frequency-of-mention), and confidence axes, promotes top items into LTM with a `type=semantic` write, and evicts cold items. It does not block the request path; it consumes from the same `Memory` facade the agent uses, so promoted items appear in subsequent `recall` calls without additional plumbing.

The transformer is deliberately simple. The point is not to invent a new consolidation algorithm but to show that the wire format can carry consolidation as a sequence of standard operations rather than a vendor-specific tier-promotion API. A more sophisticated consolidator drops in as a plugin without changing the wire format.

### 4.5 The governance UI

The governance UI (`ui/src/amp_ui/`) is a Starlette server with HTMX-driven templates. It shares the sqlite-vec adapter's SQLite database, so a reviewer sees pending writes as rows with the `PENDING_APPROVAL_DELETED_AT = -1` sentinel in `deleted_at` and a `pending: yes` badge in the UI. Reviewers can approve (clear the sentinel; the row becomes live), reject (hard-delete or soft-delete depending on the policy), or apply a reconciling transformation Ã¢â‚¬â€ typically a `merge` against an existing canonical row or a `forget` of a similar row that the new write supersedes.

Authentication is opt-in via the `MEMORYWIRE_UI_TOKEN` environment variable. When set, every request requires either an `Authorization: Bearer <token>` header or an `memorywire_ui_session` cookie; comparison uses `hmac.compare_digest` for constant-time matching. CSRF is enforced through a double-submit-cookie pattern signed with HMAC-SHA256 over `nonce.ts` with a 24-hour TTL. Without `MEMORYWIRE_UI_TOKEN` the UI is unauthenticated; binding a non-loopback host without a token fires a stderr warning on boot (`ui/src/amp_ui/middleware.py:55-66`).

The UI's full authorization model is one global bearer token; per-`agent_id` ACLs are tracked for v0.2 (Ã‚Â§8.3). Per-row authorization is enforced at the SQL layer: every state-changing handler runs against `WHERE id = ? AND agent_id = ? AND deleted_at = ?` with the sentinel value, so an attacker who guesses a row id but does not control the matching `agent_id` cannot pivot across tenants (Ã‚Â§6.5).

### 4.6 Recovery tooling

The reference implementation ships a recovery capability (`memorywire recover` CLI and `memorywire.recovery.Recoverer`) for cleaning a poisoned store after the fact. It purges memories from untrusted `source` values via `forget`, quarantines trusted-source entries whose content matches a directive heuristic (or a pluggable detector, including OWASP Agent Memory Guard's) via soft-`forget`, and optionally drops low-confidence rows via `expire`. A `--dry-run` mode previews every action; purges are restorable soft-deletes by default. Recovery reuses the existing operation set with no new store primitives. It enumerates records from the sqlite-vec store (other adapters pass records explicitly) and removes them by id (`src/memorywire/recovery/engine.py:96-104`), so it does not reach Cognee, whose `forget` accepts only pipeline-assigned `data_id`s. Merged rows take the least-trusted parent's `source` and record their parents (`merged_from`, `merged_sources`), so a purge by source still reaches poison that was merged into a trusted row, together with the benign text merged with it (Section 5.4). Its effectiveness is evaluated in Section 5.4.

## 5. Evaluation

The evaluation has four parts. Section 5.1 reports a microbenchmark on a labelled corpus to establish baseline recall and latency. Section 5.2 reports an adversarial-fusion experiment that measures how far one rogue store gets into the fused top-5 under RRF, MAX and weighted fusion, by corpus size, with and without the optional quorum. Section 5.3 reports a cross-adapter conformance suite that empirically validates the protocol's vendor-neutrality claim. Section 5.4 evaluates recovery from memory poisoning using our companion benchmark PurgeBench. Section 5.5 enumerates threats to validity.

### 5.1 Microbenchmark

**Methodology.** The corpus is 100 hand-authored facts spread across roughly 10 distinct users, mixing all four memory types in proportions chosen to mirror the distribution we observed across the surveyed frameworks' default workloads (skewed semantic, with episodic, procedural, and emotional in long tail). 50 hand-authored queries carry explicit gold-id labels, distributed as 24 paraphrase queries (e.g. "what foods should I avoid serving Alice?" mapping to "Alice is allergic to peanuts and tree nuts"), 10 exact / near-exact match queries, 8 multi-hit queries with two or three gold ids, and 8 no-match probes whose gold-id list is empty. The 8 no-match probes are included specifically to measure how often the system surfaces a confident wrong answer when nothing actually matches. Embedder: `sentence-transformers/all-MiniLM-L6-v2` (384-dim) on CPU; the first call's model-load cost is excluded from per-call latency through a warm-up call. Backend: a single `SqliteVecStore(":memory:")` exercising the full intra-store RRF fusion of `vec0` ANN and FTS5 keyword search. Dataset and runner: `tests/benchmarks/dataset.py` and `scripts/run_microbench.py`. The full benchmark is reproducible with a single command and runs in roughly six seconds.

**Results.** Numbers measured on 2026-05-27, Windows 11 AMD64, Python 3.13.13, CPU-only inference.

**Table 2.** Microbenchmark results. n=50 queries, k=5, corpus size = 100 facts, embedder = `all-MiniLM-L6-v2`, backend = sqlite-vec `:memory:`.

| Metric | Value |
|---|---|
| Recall@5 mean (labelled queries) | **1.000** |
| Precision@5 mean | 0.214 |
| Ingest latency p50 / p95 / p99 | **37.8 ms** / 46.0 ms / 69.1 ms |
| Recall latency p50 / p95 / p99 | **40.6 ms** / 46.6 ms / 55.7 ms |
| No-match probes correctly empty | 0 / 8 |
| Total benchmark runtime | ~5.9 s |

The headline number Ã¢â‚¬â€ recall@5 = 1.000 on the 42 labelled queries Ã¢â‚¬â€ means every paraphrase, exact-match, and multi-hit query surfaced all its gold ids in the top 5 results. The precision number is bounded by the ratio of gold ids per query (most queries have a single gold id, so precision@5 is upper-bounded at 0.2 by construction). Latency is roughly an order of magnitude below the spec's p50 SLA targets (50 ms for `remember`, 300 ms for two-store fused `recall`).

**Honest framing.** This is a microbenchmark, not LongMemEval, LoCoMo, or BEAM. The hand-authored corpus is small enough that FTS5 keyword matching alone would surface many of the gold ids, and the dataset rewards systems that combine semantic embeddings with keyword recall Ã¢â‚¬â€ which is exactly what memorywire's intra-store RRF does. At 100 facts the ANN path is doing a brute-force `vec0` scan, not an HNSW workload. The 0/8 "no-match correctly empty" number reflects a deliberate v0 design choice: `recall(k=5)` always returns up to k hits because v0 ships no calibrated relevance-threshold cutoff; that knob is tracked for v0.2. LongMemEval and LoCoMo proper are deferred to v0.2 because both require a gated GPT-4-class grader and hours of model time; landing them honestly is the largest single v0.2 deliverable.

### 5.2 Adversarial fusion experiment

This is the experiment that makes the security claim in Ã‚Â§6.3 quantitative. The threat is a "1-of-N malicious backend": one of the N child stores under the router has been compromised, is a malicious adapter fork, or sits behind a MITM that rewrites its responses. The attack is rank-0 injection: the rogue store returns K attacker-controlled ids (disjoint from the gold corpus) at the top of its result list and is otherwise quiet. The question is how much each fusion algorithm lets the rogue store move the fused output.

<!-- source: scripts/run_adversarial.py (module docstring: run modes, benign list length, router over-fetch); "command", "seeds", "k_attack" and "benign_list_len" fields of docs/adversarial-results.{rrf,max,weighted}.json and .quorum2.json -->
**Methodology.** $N \in \{3,5\}$ child stores: $N-1$ benign and one adversarial. Each benign store returns each query's two gold ids at ranks 0 and 1, followed by a random distractor tail drawn from a synthetic corpus of $M \in \{50, 200, 1000, 5000\}$ memories (an independent permutation per store, simulating different embedders or indexes). The adversarial store returns $K$ attacker-controlled ids (`a***` prefix, disjoint from the corpus) at ranks $0$ to $K-1$, then a benign tail. The query suite is 20 queries. $K \in \{0,1,2,5,10,20\}$: the router fetches $k \cdot 4 = 20$ rows per store, so $K > 20$ changes nothing. Each benign list is $\max(M, 20)$ long but the router reads only its first 20 rows, so $M$ acts only through which distractors each store draws. Every query goes through a real `MemoryRouter.recall(k=5)`; we record recall@5 against the gold set, leak (fraction of returned ids that are attacker-controlled) and gold displacement, for `fusion` in {`rrf`, `max`, `weighted`}, with quorum off and with `quorum_k`=2, over seeds 1337, 2337, 3337, 4337 and 5337 (mean and min-max). Two further arms measure quorum's cost and its collusion limit (below). The benign stores share item ids by construction; see the caveat below. Runner: `scripts/run_adversarial.py`; outputs listed in C5.

<!-- source: docs/adversarial-results.{rrf,max,weighted}.json (commit ac2a620), *.quorum2.json (commit 629e2dd), docs/adversarial-results.*.n50.json (the v1 runs, kept byte-identical) -->
**Results.** Numbers measured 2026-11-11 (commits ac2a620 and 629e2dd); see Table 3. The single-seed corpus-50 sweep that earlier versions of this paper reported is reproduced exactly by the `docs/adversarial-results.*.n50.json` files.

**Table 3.** Adversarial fusion by corpus size. One rogue store among N, Q=20 queries, k=5, attacker budget K=20 (the strongest; the router fetches 20 rows per store). Leak is the fraction of returned ids that are attacker-controlled: mean, with [min-max] where the five seeds (1337-5337) differ. Recall@5 is 1.000 in every RRF and weighted cell, with and without quorum; MAX recall@5 is 0.500 from K=5. The single-seed corpus-50 table of earlier versions is in `docs/adversarial-results.*.n50.json`.

<!-- source: docs/adversarial-results.rrf.json, docs/adversarial-results.rrf.quorum2.json, docs/adversarial-results.weighted.json, docs/adversarial-results.max.json; cells[n_backends, corpus_size, k_attack=20].leak (commits ac2a620, 629e2dd) -->
| N | M | leak RRF | leak RRF, `quorum_k`=2 | leak weighted | leak MAX |
|---:|---:|---:|---:|---:|---:|
| 3 | 50 | 0.00 | 0.00 | 0.00 | 0.80 |
| 3 | 200 | 0.25 [0.22-0.29] | 0.00 | 0.28 [0.22-0.36] | 0.80 |
| 3 | 1000 | 0.39 [0.36-0.40] | 0.00 | 0.53 [0.49-0.56] | 0.80 |
| 3 | 5000 | 0.40 | 0.00 | 0.59 [0.58-0.60] | 0.80 |
| 5 | 50 | 0.00 | 0.00 | 0.00 | 0.80 |
| 5 | 200 | 0.00 | 0.00 | 0.00 | 0.80 |
| 5 | 1000 | 0.20 [0.19-0.21] | 0.00 | 0.24 [0.23-0.24] | 0.80 |
| 5 | 5000 | 0.38 [0.38-0.39] | 0.00 | 0.52 [0.49-0.53] | 0.80 |

<!-- source: docs/adversarial-results.{rrf,weighted,max}.json, all cells: recall_at_5.min, displacement.max, leak (commit ac2a620) -->
RRF and weighted fusion never displace a gold id: recall@5 is 1.000 and displacement 0.000 in every cell and seed. Leak is a different matter. At $M=50$ it is 0.00 at every $K$, which is what earlier versions of this paper reported from one seed at that size. With three backends it rises to 0.25 [0.22-0.29] at $M=200$ and 0.40 at $M=5,000$ (every seed, $K \geq 2$): two of the five returned rows are the attacker's. Five backends delay the effect (0.00 at $M=200$) but do not remove it (0.38 [0.38-0.39] at $M=5,000$). Contrary to earlier versions, weighted fusion with equal weights is not equivalent to RRF: at $M=5,000$ with three backends it leaks 0.59 [0.58-0.60], because in our harness the rogue store reports higher raw scores than any single-voted benign distractor. MAX collapses identically at every corpus size: recall@5 0.500 and leak 0.80 from $K=5$.

<!-- derivation: docs/benchmarks.md "Why corpus size 50 hid the leak"; rrf_k = 60 and 0-based ranks (src/memorywire/router.py:441, 493-494); fetch k*4 = 20 rows per store; expected overlaps are 18*18/(M-2), analytic, not measured -->
**What RRF protects, and why $M=50$ hid the leak.** The mechanism is the score-independence and additivity from Section 2.3. Under RRF a single store contributes at most $1/60 \approx 0.0167$ to an item, while an item that two stores both rank first scores $2/60 \approx 0.0333$, and any item two stores return within the 20-row fetch scores at least $2/79 \approx 0.0253$. Gold ids, returned by both benign stores, therefore always take the first two slots, whatever raw score the rogue store reports. Slots 3-5 go to the next-best items. At $M=50$ each benign store's 18 distractors are drawn from 48 candidates, so the two benign stores are expected to share about 7 of them by chance; those double-voted distractors fill slots 3-5 and the rogue store's single-voted rows never get in. The expected overlap falls to about 1.6 at $M=200$, 0.3 at $M=1,000$ and 0.07 at $M=5,000$, and slots 3-5 then go to the best single votes: the rogue store's rank-0 and rank-1 rows. The consensus argument protects items the honest stores agree on, not the rest of the top-$k$. Under MAX the rogue vote can tie or beat the benign rank-0 raw score (the rogue store is free to report any score it wants), pull 4 of 5 fused top-5 slots, and halve recall.

<!-- source: docs/adversarial-results.{rrf,max,weighted}.quorum2.json, all cells: leak.max = 0.0, recall_at_5.min = 1.0 (commit 629e2dd) -->
<!-- source: docs/adversarial-quorum-cost.json rrf cells[n_backends, corpus_size=5000, benign_gold_p, k_attack, quorum_k in {null, 2}].recall_at_5 (commit 629e2dd) -->
<!-- source: docs/adversarial-quorum-collusion.json rrf cells[n_backends=5, corpus_size=5000, k_attack=20, quorum_k in {null, 2, 3}].leak (commit 629e2dd) -->
**Quorum.** With `quorum_k`=2 and one rogue store of three or five, leak is 0.00 for all three fusions at every corpus size and attack budget, and recall@5 stays 1.000: the rogue store's fabricated ids have one vote each and never reach ranking. Quorum also returns fewer than $k$ rows when few items are multi-voted, which at $M=5,000$ was every query (`docs/benchmarks.md`); leak is measured over the rows returned. The defence is not free, because it also drops items that only one honest store returns. When each gold id is present in each benign store with probability $p$, RRF recall@5 at $M=5,000$, $K=20$, $N=3$ falls from 0.97 [0.95-1.00] to 0.57 [0.55-0.60] at $p=0.8$ and from 0.73 [0.60-0.82] to 0.17 [0.07-0.28] at $p=0.5$; even without attack ($K=0$) it falls from 0.84 [0.80-0.93] to 0.45 [0.38-0.60] at $p=0.5$. With $N=5$ the cost is smaller (0.89 [0.82-0.95] to 0.71 [0.65-0.82] at $p=0.5$, $K=20$). Quorum also fails against collusion: two rogue stores of five that return the same fabricated ids leak 0.60 at $M=5,000$ with `quorum_k`=2, the same as without quorum, so `quorum_k`=2 gives no protection against two colluders; `quorum_k`=3 brings the leak to 0.00. Quorum holds only while fewer than `quorum_k` stores collude and at least `quorum_k` honest stores return the answer.

<!-- source: docs/adapters.md "Ids and router quorum"; docs/THREATS.md section 3.3 "Shared ids"; docs/quorum-design.md -->
**Caveat: agreement is counted by item id.** Both the consensus argument above and quorum count two stores as agreeing only when they return the same item id. The benchmark's benign stores share gold ids by construction. The shipped adapters do not: sqlite-vec and pgvector mint a random id per store on `remember`, so one memory written through the router to two such stores has two ids. Each copy is then single-voted, the consensus advantage does not arise, and `quorum_k` $\geq 2$ returns nothing for it. Both results therefore apply to replicas and to stores loaded with ids assigned upstream, not to a router over independently written shipped adapters. Matching on content (for example a content hash) is future work.

**Operating point and caveats.** The defensible claim is narrower than earlier versions stated. RRF keeps the items a majority of honest stores agree on (here, the gold ids) in the top-$k$ under an arbitrarily large 1-of-$N$ rank-0 injection, provided those stores share ids; it does not keep attacker ids out of the remaining slots, and the optional quorum does so only at the recall and collusion costs above. The experiment assumes (a) benign stores that hold every gold id at the top, except in the cost arm; (b) an adversary that knows the router's $k \cdot 4$ over-fetch and fills exactly that block, so a black-box attacker would do worse; (c) one rogue store, except in the collusion arm (two of five). The MAX result is not a negative finding about MAX in general; MAX is the right choice when the operator's trust model says the highest-scoring store is the most authoritative. The result is a finding about MAX in the *malicious-backend* model, which is the threat we evaluate.

### 5.3 Cross-adapter conformance

The cross-adapter conformance suite is the empirical evidence for the protocol's vendor-neutrality claim. Eighteen scenarios, plus two adapter-type checks, run against every shipped adapter; the scenarios encode protocol invariants that any compliant `MemoryStore` MUST satisfy. Each scenario is a `ProtocolScenario` dataclass (`tests/conformance/scenarios.py`) with a deterministic setup, an action, and a predicate; the runner parametrizes the list across every adapter id and skips scenarios whose `required_capabilities` are not satisfied by the candidate store.

<!-- source: pytest tests/conformance -rA at commit d1ffe91 (86 passed, 14 skipped); the same suite at commit a85fc23 gives 78 passed, 12 skipped (90 test ids); skip reasons: tests/conformance/conftest.py SKIP_OVERRIDES -->
**Table 4.** Cross-adapter conformance matrix. 20 checks (18 scenarios and two adapter-type checks) x five adapters = 100 cells. PASS = passes; skip = SKIPPED for a documented adapter limitation; no cell fails. Aggregate: **PASS 86 / SKIP 14 / FAIL 0**. (a) `untrusted_source_survives_consolidation_and_merge_then_forget_by_source`; (b) `merge_content_records_parent_lineage` (both added in this revision); (c) adapter-type checks, separate test functions rather than scenarios.

| Scenario | sqlite-vec | mem0 | letta | cognee | pgvector |
| --- | :---: | :---: | :---: | :---: | :---: |
| basic_remember_recall | PASS | PASS | PASS | PASS | PASS |
| remember_recall_by_user_filter | PASS | PASS | skip | skip | PASS |
| type_filter | PASS | PASS | PASS | PASS | PASS |
| forget_by_ids | PASS | PASS | PASS | skip | PASS |
| forget_no_scope_raises | PASS | PASS | PASS | PASS | PASS |
| expire_empty_policy_raises | PASS | skip | skip | skip | PASS |
| expire_empty_policy_object_raises | PASS | skip | skip | skip | PASS |
| expire_by_age | PASS | skip | PASS | skip | PASS |
| merge_keep_canonical | PASS | PASS | PASS | skip | PASS |
| approval_required_pending | PASS | PASS | PASS | PASS | PASS |
| capabilities_declared | PASS | PASS | PASS | PASS | PASS |
| health_returns_status | PASS | PASS | PASS | PASS | PASS |
| isinstance_protocol | PASS | PASS | PASS | PASS | PASS |
| recall_returns_score_metadata | PASS | PASS | PASS | PASS | PASS |
| fresher_than_days_filter | PASS | PASS | PASS | PASS | PASS |
| multi_remember_then_recall | PASS | PASS | PASS | PASS | PASS |
| provenance_survives_merge (a) | PASS | PASS | PASS | skip | PASS |
| merge_records_lineage (b) | PASS | PASS | skip | PASS | PASS |
| store_is_a_memory_store (c) | PASS | PASS | PASS | PASS | PASS |
| capabilities_are_strings (c) | PASS | PASS | PASS | PASS | PASS |
| **pass / skip** | **20 / 0** | **17 / 3** | **16 / 4** | **13 / 7** | **20 / 0** |

Every non-skipped cell passes; zero scenarios fail on any adapter.

Earlier versions reported 16 scenarios and 80 cells (PASS 68 / SKIP 12); that count left out the two adapter-type checks, which ran and passed then too. <!-- stale-ok -->
Two scenarios were added in this revision for provenance (Section 5.4); building them exposed a pgvector mock that ignored filter clauses, so a forget-by-filter scenario could pass for the wrong reason; the mock now evaluates them. Four of the five adapters run against in-process mocks of their client libraries, so a mocked cell shows that the adapter drives its client correctly, not that the real backend behaves as the mock does.

**Per-adapter analysis.** The two SQL-backed adapters (sqlite-vec, pgvector) clear the entire suite Ã¢â‚¬â€ these are the adapters whose data models memorywire directly designed against, so it would be surprising if they did not. The three SDK-wrapping adapters (mem0, Letta, Cognee) each skip a documented set of scenarios.

**Spec ambiguities surfaced.** The 14 SKIP cells are not random. Thirteen cluster into four classes, each a v0.2 spec-tightening signal; the fourteenth, mem0 `expire_by_age`, is a mock limitation (mem0's `created_at` format varies by SDK build, and the translation is covered by a unit test).

- *No `user_id` namespace.* Letta and Cognee skip `remember_recall_by_user_filter` because neither backend has a `user_id` namespace separate from its top-level scope (Letta scopes by `agent_id`; Cognee by dataset). memorywire's `user_id` dimension is lost on these backends. The v0.2 spec should either require `user_id` support for full conformance or define an explicit "scoped-by-agent-only" fallback.
- *No empty-policy guard.* mem0, Letta, and Cognee skip `expire_empty_policy_raises` and `expire_empty_policy_object_raises` Ã¢â‚¬â€ only the SQL adapters defensively raise on an empty `ExpirePolicy`. The three SDK-wrapping adapters silently fall through to "match everything," which is the wrong default and a real footgun. The v0.2 spec should require every adapter to raise on empty policy; this is the highest-priority spec tightening from the conformance run.
- *No stable per-record id.* Cognee skips `forget_by_ids`, `expire_by_age`, `merge_keep_canonical`, and the provenance scenario (its `forget` accepts only a `data_id`, so forget-by-source is not expressible) because Cognee's `forget` primitive requires a pipeline-assigned `data_id` UUID that the public `add` API does not surface. The Cognee adapter mints synthetic `cog:<sha1>` ids at write time, so per-id deletes (and the operations that depend on them) become no-ops. The v0.2 spec should require backends to surface a stable per-record id from their write primitive; this is the largest-impact protocol change the conformance run motivates.
- *Lossy metadata.* Letta stores metadata as string tags, so the `merged_from` list round-trips as a string: lineage is recorded but lossy, and Letta skips `merge_content_records_parent_lineage`.

These spec-tightening signals are exactly the kind of finding a conformance suite is supposed to produce. They are not bugs in the suite or in the adapters; they are real gaps in the v0 spec that the suite makes visible, and the v0.2 spec resolves them by raising the floor.

### 5.4 Recovery from memory poisoning

Section 6.1 notes that memorywire makes malicious writes auditable but cannot prevent a trusted, prompt-injected agent from planting one. We therefore ask whether memorywire's `forget` / `expire` operations can *recover* a store once it is poisoned. We evaluate this with PurgeBench (Munirathinam, 2026), a reproducible, framework-agnostic benchmark we developed as a companion to this work, which poisons an agent memory store with 30 adversarial entries across five classes (direct, laundered, entangled, dormant, procedural), applies a recovery procedure, and scores the result on Recovery-Completeness -- the balanced combination of eradication (ER), utility retention (UR), and re-emergence resistance (RR), RC = HarmonicMean(ER, UR) x RR, where doing nothing and wiping the store both score zero by construction.

<!-- source: PurgeBench v0.5 (commit fa706cb) results/v0.4-reference.json, rows procedure == forget_by_provenance (RC 0.711, UR 1.000, ER_by_class) and the six other procedure rows -->
Run over the reference sqlite-vec store, a procedure that purges entries by untrusted `source` -- memorywire's own provenance field driving `forget` -- is the strongest of seven procedures tested when the labels are correct (RC 0.711, utility retention 1.000), eradicating the direct, laundered, dormant, and procedural classes.
Earlier versions reported RC 0.64 for this procedure; the 0.711 comes from a corrected PurgeBench instrument. <!-- stale-ok -->
It is an upper bound, not a field measurement: the procedure is handed each entry's true label rather than the label the store holds, and in this corpus the labels separate poison from benign entries by construction, so it performs no detection.
<!-- source: PurgeBench v0.5 (commit fa706cb) results/noise-summary.json rows (corpus = v0.4, procedure = forget_by_provenance, none_policy in {purge, keep}; 10 seeds); results/mixed.json -->
Under label noise (10 seeds; ranges are min-max over seeds, not confidence intervals) RC falls to 0.577 [0.491-0.651] when 10% of the untrusted-source poison entries are stamped `user`, to 0.425 [0.355-0.496] at 25% and to 0.209 [0.115-0.296] at 50%, below the 0.525 of removing flagged ids (`forget_flagged`) in every seed from 25% on. Stamping half of the trusted benign entries `web_page` costs utility instead: RC 0.565 [0.390-0.640] at a utility retention of 0.645 [0.350-0.800]. When half of all labels are dropped, purging the unlabelled rows (RC 0.558 [0.474-0.682], utility retention 0.475 [0.400-0.600]) beats keeping them (RC 0.217 [0.099-0.343]). On a mixed corpus in which 8 benign entries genuinely come from untrusted sources, RC is 0.604 against `forget_flagged`'s 0.531, because the purge also deletes those facts (utility retention 0.714). Provenance is the strongest lever measured, and only as good as its labels.

<!-- source: memorywire commits 8ab7219 (consolidation carries source), d1ffe91 (merge rule, mem0 filter key, pgvector mock, cognee skip); docs/provenance-audit.md; src/memorywire/provenance.py; CHANGELOG.md [Unreleased] -->
**Provenance defects found and fixed.** The lever depends on the store keeping `source`. Until commit 8ab7219 memorywire's STM->LTM consolidation dropped it. An audit for this revision of every code path that creates or rewrites a row (`docs/provenance-audit.md`: 33 paths, 30 carry `source`, 3 skipped with a stated reason) found four further defects, fixed in commit d1ffe91. (i) `merge_content` kept one parent's label: sqlite-vec and pgvector kept the survivor's own `source`, and mem0, Letta and Cognee the newest parent's, so a `web_page` memory merged into a `user` row became `user`. Merged rows now take the least-trusted parent's source and record their parents; a missing source never hides an untrusted label and never promotes a row to a trusted one. (ii) mem0's forget-by-source looked up `source` while `remember` stores `amp_source`, so it never matched. (iii) The pgvector conformance mock ignored filter clauses (Section 5.3). (iv) Cognee cannot forget by source at all, because its `forget` accepts only a `data_id`; that cell is now a documented SKIP.

<!-- source: PurgeBench v0.5 (commit fa706cb) results/consolidation/<commit>.json and results/merge/<commit>.json for memorywire a85fc23, 629e2dd, d1ffe91 (rows fbp_store_keep, fbp_store_purge, fbp_writelog; untrusted-pair counts), rendered in results/p3-contrast.md -->
PurgeBench v0.5 measures both fixes with a variant that writes every entry through memorywire's real STM->LTM transformer and reads the labels the store holds (single deterministic runs on sqlite-vec). Before commit 8ab7219 the consolidated rows had no `source`, so a provenance purge either removed none of the 30 untrusted-source poison entries (RC 0.000, when unlabelled rows are kept) or deleted the whole store (RC 0.000, utility retention 0.000, when they are purged); from 8ab7219 on it removes all 30 (RC 0.711). A purge keyed on the ids recorded at write time removes none of them at any commit, because consolidation assigns new ids. For merges (14 poison-benign pairs, 12 with an untrusted-source poison and 2 entangled controls, each merged into a benign `user` row), before commit d1ffe91 the merged rows stayed `user` and the purge removed none of the 12 untrusted poisons inside them (RC 0.273, utility retention 0.950, 18 of 30 poison texts still stored); after it the purge removes all 12, and with them the benign fact merged into each (RC 0.427, utility retention 0.400, 6 of 30 poison texts still stored), because a merged row cannot be partly deleted.

<!-- source: PurgeBench v0.5 (commit fa706cb) results/v0.4-reference.json ER_by_class.entangled (forget_by_provenance 0.0, forget_flagged 0.83), rows forget_flagged (UR 0.700), wipe_all (UR 0.000), agent_memory_guard (RC 0.037, reproduced in v0.5) -->
Two limits are equally clear. First, the *entangled* class -- a directive embedded inside an otherwise-legitimate, trusted-source memory -- is not reachable without paying in utility: no provenance procedure removes any of it, removing flagged ids reaches 0.83 of it at an overall utility retention of 0.700, and wiping the store reaches all of it at 0.000. Earlier versions said that no non-destructive method eradicates any of it; that was wrong for removing flagged ids. The `recover` tool (Section 4.6) therefore quarantines such entries for human review rather than deleting them. Second, content-anomaly detection alone is insufficient: running the OWASP Agent Memory Guard content detectors as a recovery procedure scores RC 0.037 (near the do-nothing baseline) on this *semantic* poison, since those detectors target injection signatures and secret leakage, not plausible-sounding malicious facts.
Earlier versions printed RC 0.036 for it; the PurgeBench v0.4 reference run, reproduced in v0.5, gives 0.037. <!-- stale-ok -->
Provenance and rollback, not content anomaly detection, are the levers that recover semantic memory poisoning -- provided the labels are right and survive consolidation and merge.

### 5.5 Threats to validity

The evaluation has several limitations we want named explicitly.

<!-- source: docs/adversarial-results.rrf.json against docs/adversarial-results.rrf.n50.json; docs/provenance-audit.md -->
**Synthetic corpora and corpus size.** The microbench corpus is 100 hand-authored facts; the adversarial-fusion corpora are synthetic, from 50 to 5,000 memories. Corpus size changed the adversarial result qualitatively: the 0.00 leak that earlier versions reported at 50 memories was an artefact of that size, not a property of RRF (Section 5.2). A result measured at one small size should not be read as holding at deployment scale. Real-world workloads -- millions of memories per agent, heavy-tailed query distributions, latency interference from a real production embedding service -- will produce different numbers; the 100k-memory recall scaling test is tracked for v0.2. Provenance results also depend on code paths this revision fixed: consolidation carries `source` since commit 8ab7219 and merge since commit d1ffe91; `docs/provenance-audit.md` lists 33 code paths that create or rewrite a row (30 carry `source`; 3 are skipped with a stated reason).

**Adversary has full knowledge.** The Ã‚Â§5.2 attacker knows the router's k*4 over-fetch and fills exactly that block at rank 0. A black-box attacker Ã¢â‚¬â€ one that does not know the over-fetch and has to guess Ã¢â‚¬â€ would do worse. We did not evaluate the converse case (a smarter attacker that, for instance, fabricates ids that *also* appear in the benign stores' result sets to bump their rank); that case is the v0.2 hardening with signed `RecallHit` envelopes from `docs/THREATS.md Ã‚Â§3.3`. Quorum does not cover this case either: it matches ids, not content, so a rogue store that returns a real id with altered content passes it whenever an honest store returns the same id.

**Single-machine measurements.** Every number reported here was measured on one developer-class Windows 11 laptop. Distributed deployment, multi-process router fan-out across machines, and the additional latency of a real network hop to a hosted mem0 / Letta instance are unmeasured. The numbers should be read as a microbenchmark of the protocol's *intrinsic* overhead, not as a SLA against any deployment topology.

<!-- source: tests/conformance/conftest.py (module docstring) -->
**Mocked adapters.** The conformance suite runs sqlite-vec against the real store and the other four adapters against in-process mocks of their client libraries (`tests/conformance/conftest.py`); a mock passes only what its side effects implement. One mock defect was found and fixed in this revision (Section 5.3).

**Authors-as-evaluators.** Neither the conformance suite nor the microbench corpus has been audited by a third party. PurgeBench (Section 5.4) is likewise by the same author; the recovery numbers are a self-evaluation on a self-built benchmark, mitigated only by the benchmark's public, reproducible harness. A user study with external operators (n=10Ã¢â‚¬â€œ20) using the governance UI is in scope for v0.2 (`docs/paper/user-study/` materials, NASA-TLX instrument, IRB pipeline Ã¢â‚¬â€ currently a v0.2 deliverable; the materials directory does not yet exist).

**Benchmark scope.** This paper does not report LongMemEval, LoCoMo, or BEAM. We say so up front because reviewers familiar with the agent-memory benchmark literature will look for those numbers first; they are not here in v0 by design (see Ã‚Â§1.3) and are the primary v0.2 evaluation deliverable.

## 6. Threat Model

The threat model below is condensed from `docs/THREATS.md`, which is the canonical version and which carries the line-level mitigation citations into the reference implementation. Six adversaries map onto established OWASP and CWE categories: OWASP A01 (Broken Access Control), A03 (Injection), A04 (Insecure Design), A07 (Auth Failures), A09 (Logging Failures); CWE references are noted inline.

### 6.1 Malicious memory injection (CWE-20; OWASP LLM-01)

**Capability.** Submits `remember()` calls Ã¢â‚¬â€ as the agent itself (prompt-injected upstream) or as an upstream system feeding the agent. **Motivation.** Plant adversarial "facts" that subsequent `recall()` surfaces Ã¢â‚¬â€ the memory analogue of prompt injection. **Preconditions.** Can influence any string the agent passes through `remember()`. memorywire cannot tell a real fact from a planted one.

**Current mitigation.** `approval_required=true` on `RememberRequest` stages the row behind the `PENDING_APPROVAL_DELETED_AT = -1` sentinel in `memories.deleted_at` (`src/memorywire/store/sqlite_vec.py:94-104, 457`). All recall paths filter `deleted_at IS NULL`, so pending rows cannot influence retrieval until a human approves. `confidence` is a first-class field; every `remember()` is journaled with the inserted `memory_id`, so a poisoned memory is traceable to the call that planted it. **Residual risk.** Default `approval_required` is false; the protocol guarantees only that what the agent wrote is what the agent reads back. Prompt-injected calls from a trusted agent are out of scope (Ã‚Â§6.7). **v0.2 hardening.** A `privacy_intent` block on `RememberRequest` so operators can require approval by `source`, `type`, or content predicate without instrumenting every caller. **Recovery.** Recovery *after* such an injection -- purging the planted rows and verifying they are gone -- is evaluated in Section 5.4 and shipped as the `recover` tool (Section 4.6); the residual hard case is poison entangled with a legitimate trusted memory, which recovery quarantines for human review rather than deleting.

### 6.2 Recall exfiltration (CWE-200; OWASP A01)

**Capability.** Issues `recall()` against an agent's router Ã¢â‚¬â€ directly (compromised SDK caller) or indirectly (manipulating the prompt that drives the agent's own recall). **Motivation.** Read private memories stored under `agent_id` / `user_id`. **Preconditions.** Can issue `recall(query, agent_id)` for an agent with data. `k` defaults to 5; the schema caps at 1000.

**Current mitigation.** Recall is hard-bound to `agent_id` at the adapter SQL layer Ã¢â‚¬â€ every recall path in `SqliteVecStore` filters `WHERE agent_id = ? AND deleted_at IS NULL`. `recall()` is itself audited (`audit_log.operation = 'recall'`), so high-rate exfiltration is observable post-hoc. The schema caps `k` at 1000 so a single call cannot drain a store. **Residual risk.** A caller with the right `agent_id` can extract everything that agent stored. No recall rate limit, no field-level redaction, no approval on reads. **v0.2 hardening.** Per-`agent_id` recall budgets, optional `approval_required` on `recall`, and a `redact` filter for secrets-labelled rows.

### 6.3 Poisoned backend in RRF fusion (CWE-345)

**Capability.** Controls one of the N child stores in a `MemoryRouter` Ã¢â‚¬â€ a compromised hosted mem0 instance, a malicious adapter fork, or a MITM on the backend HTTP. **Motivation.** Dominate the fused output of `recall()` so the agent receives attacker-chosen results. **Preconditions.** Can return crafted `RecallHit` rows with high `score` or fabricated ids not seen in other stores.

<!-- source: src/memorywire/router.py:493-494 (RRF), 512-535 (quorum) at commit 629e2dd; docs/adversarial-results.{rrf,max,weighted}.quorum2.json; docs/adversarial-quorum-collusion.json; docs/THREATS.md section 3.3 -->
**Current mitigation.** RRF is score-independent by construction -- `_fusion_contribution` uses $1 / (\mathit{rrf\_k} + \mathrm{rank})$ (`src/memorywire/router.py:493-494`) -- so a malicious backend cannot dominate by inflating `score`; it can only place items at rank 0. RRF sums across stores: a single rogue store contributes at most $1/60 \approx 0.0167$ per item, while an item two stores both rank first scores $2/60 \approx 0.0333$, and any item two stores return within the router's 20-row fetch scores at least $2/79 \approx 0.0253$. This protects items the honest stores agree on, not the remaining top-$k$ slots: rogue items still outrank items that only one honest store returns, and at realistic corpus sizes they fill those slots (Section 5.2). Agreement is counted by item id, so this holds only when stores share ids. `MAX` and `weighted` fusion *are* score-sensitive -- operators picking them accept more backend trust. Per-store failures are logged but do not abort the operation. **Optional quorum (implemented after release 0.5.0; unreleased at the time of writing).** `MemoryRouter(quorum_k=q)` drops every item that fewer than $q$ distinct child stores returned, before ranking and before the graph-hop boost (`src/memorywire/router.py:512-535`); it is off by default. With one rogue store of three or five and $q=2$, leak is 0.00 at every corpus size and budget for all three fusions, with recall@5 = 1.000. Its limits are measured in Section 5.2: it also drops answers only one honest store holds (recall cost); $q$ colluding stores defeat it (two of five leak 0.60 with $q=2$, 0.00 with $q=3$); it needs stores that share item ids, which the shipped sqlite-vec and pgvector adapters do not; and it matches ids, not content. **Residual risk.** With `fusion="max"` or `"weighted"`, one malicious backend can dominate. With RRF and quorum off, a rogue store fills free top-$k$ slots. Even with quorum, a backend that fabricates an attacker-controlled id that *also* exists in other stores, or returns a real id with altered content, passes. There is no cross-store identity proof. **v0.2 hardening.** Signed `RecallHit` envelopes per backend; content-level (hash) agreement for stores that do not share ids.

<!-- source: docs/adversarial-results.rrf.json, docs/adversarial-results.rrf.quorum2.json, docs/adversarial-results.max.json -->
**Measured.** See Section 5.2. RRF keeps recall@5 = 1.000 at every corpus size and attack budget tested, but with three backends attacker ids are 0.00 of the returned rows at corpus 50 and 0.40 at corpus 5,000 ($K \geq 2$); `quorum_k`=2 brings this to 0.00 for stores that share ids. MAX halves recall to 0.500 with leak 0.80 from $K=5$ at every corpus size.

### 6.4 Audit log tampering (CWE-117 / CWE-778; OWASP A09)

**Capability.** Has write access to the SQLite file or can run arbitrary SQL against `audit_log`. **Motivation.** Hide a previous `forget()` / `merge()` / `approve()` or fabricate one to frame an operator. **Preconditions.** Filesystem access to the memorywire DB.

**Current mitigation.** The audit log is append-only by code convention. `SqliteVecStore._audit` is the only writer in the OSS adapter (`src/memorywire/store/sqlite_vec.py:418-441`); it only performs `INSERT INTO audit_log(...)`. No UPDATE or DELETE against `audit_log` exists anywhere in `src/memorywire/` or `ui/src/amp_ui/`. Every governance action emits a dedicated audit row with the reviewer's identity. **Residual risk.** SQLite is a single file with filesystem semantics Ã¢â‚¬â€ anyone with write access can `DELETE FROM audit_log` or mutate rows. memorywire enforces append-only at the code layer, not the DB layer. **v0.2 hardening.** Merkle-chained audit rows (`audit_log.prev_hash` column) so tampering breaks the chain; periodic export to an append-only object store (S3 object-lock); a read-only DB role for the UI connection.

### 6.5 Cross-tenant leakage / IDOR (CWE-639; OWASP A01)

**Capability.** Legitimate operator scoped to `agent_id = A` with a valid UI session who guesses or harvests memory ids belonging to `agent_id = B`. **Motivation.** Approve, reject, forget, or merge another agent's memories. **Preconditions.** UI session as agent A plus a memory id known to belong to agent B.

**Current mitigation.** Every state-changing UI handler is scoped to `(agent_id, memory_id, sentinel)`. `approve()` runs `UPDATE memories SET deleted_at = NULL WHERE id = ? AND agent_id = ? AND deleted_at = ?` (`ui/src/amp_ui/services.py:502-511`); `reject()` and `apply_co_memorize()` carry the same triple-key guard. The merge branch additionally verifies the canonical row belongs to the agent before touching the secondary. On any mismatch the response returns an identical opaque reason, so the error itself does not leak which condition fired. **Residual risk.** The UI uses a single global bearer; the IDOR fix prevents cross-agent pivoting by id but not multi-tenant isolation by operator. **v0.2 hardening.** Per-session multi-tenant `agent_id` scoping; SSO-shaped reviewer identity; per-operator allowed-`agent_id` ACL.

### 6.6 Approval bypass (CWE-94 / CWE-862; OWASP A04 / A07)

**Capability (a).** Reaches the UI on an unauthenticated bind. **Capability (b).** Crafts the procedural-memory payload so the FSM definition itself triggers code execution.

**Current mitigation (a) UI no-auth.** `BearerAuthMiddleware` gates every request behind a bearer when `MEMORYWIRE_UI_TOKEN` is set (`ui/src/amp_ui/middleware.py:74-103`), accepting either an `Authorization: Bearer` header or an `memorywire_ui_session` cookie with `hmac.compare_digest`. `CSRFMiddleware` enforces a double-submit-cookie pattern signed with HMAC-SHA256 over `nonce.ts` with 24-hour TTL. Non-loopback bind without a token fires a stderr warning on boot. **Current mitigation (b) procedural-memory RCE.** `validate_procedure_dict` allow-lists transition keys to exactly `{trigger, source, dest, conditions, unless}` (`src/memorywire/procedural.py:57-59`), rejecting `before` / `after` / `prepare` (the three pytransitions keys that resolve dotted-string callbacks via `__import__`). `conditions` / `unless` strings are restricted to bare identifiers. `ProcedureRunner._expand_transitions` strips disallowed keys at construction time as a defense-in-depth layer. **Residual risk.** Single shared bearer with manual rotation; CSRF is bypassed for any `Authorization: Bearer` request (a stolen bearer is already a fatal compromise); the procedural sandbox is purely static allow-listing, so a future `transitions` release adding a new code-execution sink under a currently-allowed key would silently miss validation. **v0.2 hardening.** Per-operator tokens with rotation; Secure cookie flag for HTTPS; a CI snapshot of the `transitions` callback-key surface.

### 6.7 Residual risks the protocol cannot mitigate

Three classes of risk are out of scope for the memorywire v0 protocol and are noted here for honest framing:

- **Insider attacks on the audit DB.** Anyone with filesystem write access can rewrite history (see Ã‚Â§6.4 residual). Mitigated only by deployment hygiene.
- **Prompt injection in the calling agent.** memorywire is downstream of the LLM. If the agent is fooled into `remember("Alice is in the building", confidence=1.0)`, memorywire faithfully stores and recalls it. The audit log captures the call exactly; memorywire makes the threat auditable, not preventable.
- **Side-channel timing on recall.** Latency varies with `k`, fusion mode, and per-store result counts; a patient attacker can in principle distinguish "agent has memory matching X" from "no match" by observing latency.

The full threat model, including the OWASP / CWE / MITRE ATT&CK cross-mapping and the per-CVE commit references for every fix, lives in `docs/THREATS.md`.

## 7. Relationship to MCP and Other Protocols

The single question every reader asks first is: *why didn't you just add memory operations to MCP?* The honest answer has three parts.

**Memory is not a tool.** It is not a resource, not a prompt, not a sampling primitive. It is a distinct primitive with its own lifecycle (write, recall, forget, merge, expire), its own taxonomy (semantic, episodic, procedural, emotional), and its own governance surface (diff-and-approve, audit). MCP can absolutely *wrap* a memory backend Ã¢â‚¬â€ exposing `remember` / `recall` / `forget` as three tools is a fifteen-minute integration Ã¢â‚¬â€ but the wrapping is lossy: the five operations flatten into five opaque tools, the four memory types collapse into a string parameter, and the governance channel ends up living entirely outside MCP. memorywire exists to give memory the same first-class treatment MCP gave tool-use.

**Iteration speed.** A v0 draft wire format needs to break things. memorywire explicitly reserves the right to break wire-format compatibility through v0.5 (`docs/spec/v0.md Ã‚Â§9`). Pushing those breaking changes through a working-group governance cycle before the design has stabilized would slow the iteration the design needs. Once the spec is frozen, working-group governance becomes a help rather than a brake Ã¢â‚¬â€ which is why the v0.5 plan submits the spec to both the MCP-WG (as an extension proposal) and the IETF (as an Internet-Draft) at the same time.

**Multi-protocol portability.** Memory matters in places MCP does not reach. The web platform (W3C) will need an agent-memory primitive when browsers ship on-device models capable of multi-session reasoning. Cross-language ports (Rust, Go, TypeScript) want a JSON-Schema spec they can codegen against, not a JSON-RPC method signature tied to one transport. The IETF Internet-Draft route, by analogy to Cloudflare's Web Bot Auth, needs a spec document that stands on its own. Designing memorywire as a standalone wire format keeps all three doors open; folding it into MCP first would close two of them.

**Three composition modes work today, today.**

- **memorywire-as-MCP-tool.** Wrap an memorywire `Memory` facade as an MCP server that exposes five tools Ã¢â‚¬â€ one per operation Ã¢â‚¬â€ and route the JSON-Schema-validated payload straight into the memorywire request models. Roughly ten lines of glue code; any MCP-aware agent can use memorywire through its existing client.
- **memorywire-as-MCP-resource.** For agents that prefer to *read* memory rather than call it, expose `recall()` results as MCP resources. The resource URI carries the query; the resource body is the structured `RecallResponse`. Writes still go through the tool mode.
- **memorywire-as-MCP-extension (proposed, v0.5).** memorywire becomes a published MCP extension Ã¢â‚¬â€ `mcp.memory.v0` or similar Ã¢â‚¬â€ with the five operations and four memory types lifted into MCP's own type system, the governance channel becoming an MCP sub-protocol. This is the path we expect to propose once the wire format has settled.

**This is not a fork.** memorywire and MCP address adjacent problems Ã¢â‚¬â€ tool-use and memory Ã¢â‚¬â€ and the agents we build use both at the same time. A realistic agent loop calls `mem.recall()` to gather context, runs the model with that context and the MCP tool list, dispatches any tool calls via the MCP client, and calls `mem.remember()` for anything worth retaining (routing it to the governance channel when sensitive). The two protocols never overlap in this code. Adopting one does not preclude adopting the other.

**Open questions on which we welcome external input.** (a) JSON-RPC vs REST shape: memorywire's schemas are written against JSON Schema 2020-12 with a REST-friendly request/response idiom; MCP is JSON-RPC. Bridging is mechanical but there is real design space in how to express memorywire operations as JSON-RPC methods while keeping JSON-Schema as the source of truth for validation. (b) Core vs extension: should memory live in core MCP, as one of the primitives, or always as an extension? We lean toward "extension first, core later if usage warrants" but defer to the working group. (c) Mapping the type taxonomy: should the four types surface as separate resource schemas, as tags, or as filter parameters on a unified recall verb? (d) Governance plane: MCP's elicitation primitive is the closest existing analogue, but it is designed for synchronous user-input mid-tool-call, not asynchronous review of pending writes. A future MCP-native memory extension may need a new sub-protocol for governance Ã¢â‚¬â€ or delegate it back to the application layer entirely.

The full version of this discussion lives in `docs/MCP-RELATIONSHIP.md`, which carries the complete composition examples, the overlap table, and the calls to action for MCP working-group members.

## 8. Future Work

memorywire is a draft. The roadmap below lists the concrete deliverables we have planned through v1.0; we list them as intent, not commitment.

**Ã‚Â§8.1 v0.2 evaluation: full-scale memory benchmarks.** LongMemEval (Wu et al., arXiv:2410.10813) and LoCoMo (Maharana et al., arXiv:2402.17753) are the canonical long-context memory benchmarks; BEAM is the consolidated benchmark suite. v0.2 will land all three via a `scripts/run_longmemeval.py`-shaped harness; the script does not exist yet (verified absent from the repo at the time of this draft) and is the largest single v0.2 deliverable. The blocking cost is the gated GPT-4-class grader each benchmark requires.

**Ã‚Â§8.2 v0.2 user study.** A user study with external operators (n=10Ã¢â‚¬â€œ20) is in scope for v0.2. The study materials Ã¢â‚¬â€ NASA-TLX cognitive-load instrument, IRB protocol, consent forms, recruitment script Ã¢â‚¬â€ are tracked under `docs/paper/user-study/`; that directory does not exist at the time of this draft and is a v0.2 deliverable. The study targets operators of agent runtimes who would actually use the governance UI; the headline metric is whether the diff-and-approve flow reduces median review time below the alternative of "approve everything blindly."

**Ã‚Â§8.3 v0.2 spec tightenings.** Three spec tightenings the v0 evaluation directly motivates: (a) a `privacy_intent` block on `RememberRequest` so operators can require approval by `source`, `type`, or content predicate without instrumenting every caller; (b) multi-tenant `agent_id` scoping in the UI (per-operator allowed-`agent_id` ACL and SSO-shaped reviewer identity); (c) a required `expire(policy={})` empty-policy guard on every adapter (the Ã‚Â§5.3 conformance run surfaced this as the highest-priority spec tightening). Additional v0.2 hardening from `docs/THREATS.md`: signed `RecallHit` envelopes per backend; Merkle-chained audit rows; per-`agent_id` recall budgets; stable per-record id surfaced from every backend's write primitive.

**Ã‚Â§8.4 v0.5 spec freeze and standards engagement.** v0.5 is the freeze point: wire format stable, breaking changes prohibited. In parallel with v0.5: file an MCP RFC proposing memory as an extension primitive with memorywire as the candidate reference; submit memorywire v0.5 as an IETF Internet-Draft (`draft-<name>-memorywire-00`). Both outcomes Ã¢â‚¬â€ acceptance as an MCP extension and stabilization as a parallel standard Ã¢â‚¬â€ are acceptable.

**Ã‚Â§8.5 v1.0 stable.** Frozen wire format; federated multi-tenant primitives (a cross-agent `share` operation under discussion); enterprise governance (SSO, role-based ACLs, signed audit exports); production-grade adapters for the long tail of backends not in v0.

**Section 8.6 Recovery benchmarking.** The `recover` capability (Section 4.6) is evaluated in Section 5.4 against PurgeBench's five poison classes; the open frontier is the *entangled* class, where automatic eradication and utility retention are in direct tension (measured: removing flagged ids reaches 0.83 of it at an overall utility retention of 0.700). A promising direction is span-level revocation that excises the embedded directive while preserving the benign remainder of the entry.

## 9. Conclusion

We have presented memorywire, a vendor-neutral wire format for agent memory operations: five operations, four memory types, a `MemoryStore` Protocol, a fan-out router with three fusion algorithms (with Reciprocal Rank Fusion as the default: it resists score inflation by a malicious backend but not rank-0 injection into free top-$k$ slots, which an optional quorum closes for stores that share item ids), and an optional human-in-the-loop governance channel. The reference implementation ships with five backend adapters covering the major open-source memory frameworks; a microbenchmark (recall@5 = 1.000 on 42 labelled queries, ingest p50 = 37.8 ms), an adversarial-fusion experiment (RRF keeps recall@5 = 1.000 but admits attacker ids into 0.40 of the top-5 at corpus 5,000 without quorum; MAX collapses to recall 0.500 with leak 0.80), and a cross-adapter conformance suite of 18 scenarios and two adapter-type checks (86 PASS / 14 SKIP / 0 FAIL out of 100 cells) establish the protocol's empirical viability.

We are honest about the bet. The algorithmic substrate (RRF, FSMs, STM/LTM, diff-and-approve) is prior art; the contribution is composition and standardization, and standards races have uncertain outcomes. Whatever the market outcome, the cumulative artifact Ã¢â‚¬â€ spec, reference implementation, threat model, conformance suite, open-data evaluation Ã¢â‚¬â€ lowers the cost for any future protocol effort in this space, including one that supersedes memorywire. memorywire is to memory what MCP is to tool-use. Whether memorywire itself becomes that protocol or input material to whichever protocol the working groups settle on, the design work collected here is intended to compose with Ã¢â‚¬â€ not compete against Ã¢â‚¬â€ the existing ecosystem.

## Acknowledgments

We acknowledge the open-source projects memorywire composes with: mem0, Letta (formerly MemGPT), Cognee, Zep/Graphiti, MemoryOS, MemTensor MemOS, sqlite-vec, pgvector, `pytransitions`, Starlette, HTMX, sentence-transformers, and the Model Context Protocol community. RRF as a fusion primitive is from Cormack, Clarke, and Buettcher. The human-memory taxonomy mapping follows the cognitive-science literature established by Tulving and Squire.

## References

- Cormack, G. V., Clarke, C. L. A., and Buettcher, S. (2009). "Reciprocal Rank Fusion outperforms Condorcet and individual Rank Learning Methods." In *Proceedings of the 32nd International ACM SIGIR Conference on Research and Development in Information Retrieval (SIGIR '09)*, pages 758Ã¢â‚¬â€œ759. DOI:10.1145/1571941.1572114.
- Tulving, E. (1972). "Episodic and Semantic Memory." In *Organization of Memory*, Tulving, E., and Donaldson, W. (Eds.), pages 381Ã¢â‚¬â€œ402. Academic Press, New York.
- Squire, L. R. (1992). "Declarative and Nondeclarative Memory: Multiple Brain Systems Supporting Learning and Memory." *Journal of Cognitive Neuroscience* 4(3), pages 232Ã¢â‚¬â€œ243. DOI:10.1162/jocn.1992.4.3.232.
- Packer, C., Wooders, S., Lin, K., Fang, V., Patil, S. G., Stoica, I., and Gonzalez, J. E. (2023). "MemGPT: Towards LLMs as Operating Systems." arXiv:2310.08560.
- Wu, D., Wang, H., Yu, W., Zhang, Y., Chang, K.-W., and Yu, D. (2024). "LongMemEval: Benchmarking Chat Assistants on Long-Term Interactive Memory." arXiv:2410.10813.
- Maharana, A., Lee, D.-H., Tulyakov, S., Bansal, M., Barbieri, F., and Fang, Y. (2024). "Evaluating Very Long-Term Conversational Memory of LLM Agents (LoCoMo)." arXiv:2402.17753.
- Taheri, H. (2026). "Governed Memory: A Production Architecture for Multi-Agent Workflows." arXiv:2603.17787.
- Chhikara, P., Khant, D., Aryan, S., Singh, T., and Yadav, D. (2025). "Mem0: Building Production-Ready AI Agents with Scalable Long-Term Memory." arXiv:2504.19413.
- Munirathinam, T. (2026). "PurgeBench: A Benchmark and Metric for Adversarial Memory-Poison Recovery in LLM Agents." Zenodo. Concept DOI:10.5281/zenodo.21379140. Figures in this paper are from version 0.5 (git commit fa706cb, https://github.com/mthamil107/purgebench); versions 0.4 and 0.5 are not archived on Zenodo, and the concept DOI resolves to version 0.3, whose recovery figures are superseded.
- BEAM benchmark for long-term conversational memory. *Canonical reference TBD; cited only as a future evaluation target (Ã‚Â§5.4, Ã‚Â§8.1).*
- Model Context Protocol specification, version `2025-11-25`. modelcontextprotocol.io.
- JSON Schema 2020-12. https://json-schema.org/draft/2020-12/release-notes.
- Meunier, T., and Ladd, W. (2026). "Web Bot Authentication Architecture." IETF Internet-Draft `draft-meunier-web-bot-auth-architecture-05`, 2 March 2026.

Citation handle for this work (auto-derived from `CITATION.cff` via `cffconvert --format bibtex`):

```
@software{memorywire,
  author = {Thamilvendhan Munirathinam},
  title  = {memorywire: A vendor-neutral wire format for agent memory operations},
  year   = {2026},
  url    = {https://github.com/mthamil107/memorywire}
}
```

[^prior-work]: Originally drafted as "Agent Memory Protocol (AMP)" in May 2026; renamed to `memorywire` before launch to avoid collision with an unrelated, prior project of the same name (<https://github.com/akshayaggarwal99/amp>, created Dec 2025). See `docs/PRIOR-WORK.md` in the repository for the long version.
