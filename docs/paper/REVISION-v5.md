# memorywire paper: revision prepared for arXiv v5

Paper: arXiv:2606.01138. Revision prepared 2026-11-11; NOT submitted.
The arXiv version number is assigned at submission. "v5" assumes v4 is the latest
posted version; confirm at https://arxiv.org/abs/2606.01138 before submitting.

Applies to: `docs/paper/memorywire-paper.tex`, `docs/paper/arxiv-submission/memorywire-paper.tex`,
`docs/paper/memorywire-paper.md`, `docs/paper/memorywire.bib` (both copies), plus the README and
docs listed at the end of the table.

Commit hashes below are on branch `fix/leak-quorum-provenance` (memorywire) and
`feat/label-noise-v0.5` (PurgeBench). Neither branch is pushed yet. The hashes resolve on GitHub
only after both branches are pushed, and the memorywire ones only if the branch is merged without
squashing; a squash merge would orphan every hash the paper cites.

## Summary

Earlier versions reported that Reciprocal Rank Fusion kept a rogue store's ids out of the fused
top-5 entirely (0% leak). That held only at the 50-memory corpus the experiment used: there, the
two benign stores share several distractors by chance, and those double-voted rows fill the slots
the gold ids leave free. Swept over corpus sizes 50 to 5,000 with five seeds, RRF still never
displaces a gold id (recall@5 = 1.000 everywhere) but the rogue store fills 0.40 of the top-5 at
corpus 5,000; weighted fusion, reported as identical to RRF, leaks 0.59. An optional router quorum
(`quorum_k`) removes the leak for stores that share item ids, at a measured recall cost, and fails
against colluding stores; the shipped sqlite-vec and pgvector adapters do not share ids, a caveat
that also applies to the paper's existing two-store consensus argument. The RRF consensus
arithmetic is corrected (2/60, not 1/60 + 1/61). The PurgeBench figures are updated to the v0.5
run (RC 0.711, an upper bound under oracle labels, with the measured label-noise curve), the
entangled-class claim is corrected, and four provenance defects in merge and forget-by-source,
found by an audit for this revision and fixed in d1ffe91, are reported with their measured effect.
The conformance matrix is now 100 cells (86 pass / 14 skip / 0 fail). No PurgeBench placeholder
remains.

## Changed numbers and claims

Line numbers are those of `docs/paper/memorywire-paper.tex` BEFORE this revision (commit d1ffe91).
The arXiv copy is the same text at line + 3 up to line 458 and line + 30 after it; the `.md` copy
carries the same sentences.

| # | Location (section, pre-edit line) | Old | New | Reason | Source file (selector) | Evidence commit |
|---|---|---|---|---|---|---|
| 1 | Abstract, l.61 | "RRF holds recall@5 = 1.000 across a 1-of-N rank-0 injection sweep (K in {0,5,...,50})" | "one rogue store of three never displaces a gold id under RRF yet fills 40% of the fused top-5 at corpus size 5,000 (0% only at the 50-memory corpus of earlier versions)" | 0% leak was a corpus-size artefact; at 50 memories the benign stores share distractors by chance | `docs/adversarial-results.rrf.json` cells[n_backends=3, corpus_size=5000, k_attack>=2].leak = 0.40 every seed; cells[corpus_size=50].leak = 0.00 | ac2a620 |
| 2 | Abstract, l.61 | (none) | "an opt-in quorum_k that removes this leak for stores sharing item ids, at a recall cost when honest stores disagree" | New defence, reported with its two main limits | `docs/adversarial-results.{rrf,max,weighted}.quorum2.json` leak.max = 0.0; `docs/adversarial-quorum-cost.json` | 629e2dd |
| 3 | Abstract, l.61 | "max fusion collapses to 0.500 with 80% leak at K >= 5" | removed from the abstract; unchanged in the body | Moved, not corrected: needed the space for the correction (DECISIONS D-33) | `docs/adversarial-results.max.json` | ac2a620 |
| 4 | Abstract, l.61 | "a 16-scenario cross-adapter conformance suite passing 68 of 80 cells" | "a cross-adapter conformance suite passing 86 of 100 cells" | Two provenance scenarios added; two adapter-type checks now counted (see row 26) | `pytest tests/conformance -rA`: 86 passed, 14 skipped | d1ffe91 |
| 5 | Abstract, l.61 | "established components (RRF, FSMs, STM/LTM consolidation, diff-and-approve workflows)" | "established components" | Length only (arXiv limit 1,920); the list is repeated in Section 1.3 | - | - |
| 6 | Abstract, l.61 | "the strongest lever for recovering a poisoned store" | "... when its source labels are accurate" | Under label noise provenance purge falls below `forget_flagged` from 25% mislabelled poison on | purgebench:`results/noise-summary.json` (corpus v0.4, p = 0.25, 0.5) | purgebench fa706cb |
| 7 | C4, l.85 | "sweeps a 1-of-N rank-0 injection attack across three fusion algorithms"; "16 protocol-invariant scenarios ... (68 PASS / 12 SKIP / 0 FAIL out of 80 cells)" | adds "four corpus sizes and five seeds, with and without an optional router quorum"; "18 protocol-invariant scenarios and two adapter-type checks ... (86 PASS / 14 SKIP / 0 FAIL out of 100 cells; sqlite-vec against the real store, the other four against in-process mocks)" | Sweep and conformance changes; the mocks were not disclosed | `scripts/run_adversarial.py`; `tests/conformance/conftest.py` | ac2a620, 629e2dd, d1ffe91 |
| 8 | C5, l.86 | artifact list: `adversarial-results.{rrf,max,weighted}.json`, microbench corpus, scenario list | adds `.quorum2.json`, `adversarial-quorum-cost.json`, `adversarial-quorum-collusion.json`, `*.n50.json`, `docs/provenance-audit.md` | New evidence files | `docs/` | ac2a620, 629e2dd, d1ffe91 |
| 9 | Section 1.4, after l.97 | (none) | "Changes in this revision" paragraph | Readers of earlier versions need to see what changed | this file | - |
| 10 | Section 2.3, l.123 | "These two properties together give RRF a robustness against rogue stores that score-sensitive fusion methods do not have." | They stop score inflation; "They do not stop it from filling top-k slots that the honest stores leave to single votes" | Over-claim ("Byzantine-robust" framing) | `docs/adversarial-results.rrf.json` | ac2a620 |
| 11 | Section 3.5, l.223 | `router.py:415--444` | `router.py:480--509` | Lines moved when quorum landed | `src/memorywire/router.py` | 629e2dd |
| 12 | Section 3.5, l.232 | `router.py:482--501` | `router.py:570--590` | Lines moved | `src/memorywire/router.py` | 629e2dd |
| 13 | Section 3.5, l.234 | `router.py:261--264, 353--356` | `router.py:299--302, 401--404` | Lines moved | `src/memorywire/router.py` | 629e2dd |
| 14 | Section 3.5, after l.234 | (none) | "Quorum (optional)" paragraph: drops items fewer than q stores returned, before ranking and the graph-hop boost; off by default; unreleased | New feature | `src/memorywire/router.py:512-535`; `docs/quorum-design.md` | 629e2dd |
| 15 | Section 4.6, l.316 | "Recovery reuses the existing operation set ..., which is what lets it work across every adapter." | Enumerates records from sqlite-vec only, removes by id, does not reach Cognee; merged rows take the least-trusted parent's source, and a purge removes the merged benign text too | False for Cognee (forget accepts only `data_id`); enumeration is sqlite-vec only | `src/memorywire/recovery/engine.py:96-104`; `docs/recovery.md` "Honest limits"; Cognee SKIP reason in `tests/conformance/conftest.py` | d1ffe91 |
| 16 | Section 5 intro, l.321 | "quantifies the robustness premium RRF provides over MAX and weighted fusion" | "measures how far one rogue store gets into the fused top-5 ... by corpus size, with and without the optional quorum" | Over-claim | - | - |
| 17 | Section 5.2 Methodology, l.358 | N = 3, corpus M = 50, K in {0,5,...,50}, seed 1337 | N in {3,5}, M in {50,200,1000,5000}, K in {0,1,2,5,10,20}, seeds 1337-5337, quorum off and quorum_k = 2; K > 20 changes nothing (20-row fetch) | Sweep across corpus size and seeds | `scripts/run_adversarial.py` docstring; JSON `command` fields | ac2a620, 629e2dd |
| 18 | Section 5.2 Results, l.360 | "Numbers measured 2026-05-27" | "Numbers measured 2026-11-11"; corpus-50 runs kept as `*.n50.json` | New runs | `docs/adversarial-results.*.n50.json` (byte-identical to the v1 files) | ac2a620 |
| 19 | Table 3, l.362-378 | RRF leak 0.000 at every K (M = 50 only) | RRF leak at K = 20, N = 3: 0.00 / 0.25 [0.22-0.29] / 0.39 [0.36-0.40] / 0.40 at M = 50 / 200 / 1000 / 5000 | Corpus-size artefact | `docs/adversarial-results.rrf.json` cells[n_backends=3, k_attack=20].leak | ac2a620 |
| 20 | Table 3 | (N = 5 not reported) | RRF leak, N = 5: 0.00 / 0.00 / 0.20 [0.19-0.21] / 0.38 [0.38-0.39] | More backends delay the leak but do not remove it | `docs/adversarial-results.rrf.json` cells[n_backends=5, k_attack=20].leak | ac2a620 |
| 21 | Table 3 | weighted leak 0.000 at every K (M = 50) | weighted leak, N = 3: 0.00 / 0.28 [0.22-0.36] / 0.53 [0.49-0.56] / 0.59 [0.58-0.60]; N = 5: 0.00 / 0.00 / 0.24 [0.23-0.24] / 0.52 [0.49-0.53] | Same artefact, larger for weighted | `docs/adversarial-results.weighted.json` cells[k_attack=20].leak | ac2a620 |
| 22 | Table 3 | (none) | quorum_k = 2 column: 0.00 in every cell | New arm | `docs/adversarial-results.rrf.quorum2.json` | 629e2dd |
| 23 | Table 3 | MAX recall@5 0.500, leak 0.800 from K = 5 (M = 50) | leak 0.80 in every K = 20 cell; recall stated in the caption | Unchanged values, now at every corpus size | `docs/adversarial-results.max.json` | ac2a620 |
| 24 | Section 5.2, l.380 | "The RRF curve stays flat at the no-attack baseline across the entire sweep." | recall@5 1.000 and displacement 0.000 everywhere, but leak 0.25 [0.22-0.29] at M = 200 and 0.40 at M = 5,000 (N = 3) | Corpus-size artefact | `docs/adversarial-results.rrf.json` | ac2a620 |
| 25 | Section 5.2, l.380 | "The weighted result with equal per-store weights is identical to RRF." | "not equivalent to RRF: at M = 5,000 with three backends it leaks 0.59 [0.58-0.60]" | Equivalence held only at M = 50 | `docs/adversarial-results.weighted.json` cells[n_backends=3, corpus_size=5000, k_attack=20] | ac2a620 |
| 26 | Section 5.2, l.382 | "two benign rank-0 votes ... contributes 1/60 + 1/61 ~ 0.0330"; "The benign consensus provably outpoints the rogue vote" | two rank-0 votes score 2/60 ~ 0.0333; any item two stores return within the 20-row fetch scores at least 2/79 ~ 0.0253; this protects agreed items only, not the free top-k slots; expected chance overlap 7 / 1.6 / 0.3 / 0.07 at M = 50 / 200 / 1000 / 5000 (analytic) | Ranks are 0-based (CLAIM-AUDIT #11); the argument was stated beyond its scope | `src/memorywire/router.py:441, 493-494`; `docs/benchmarks.md` "Why corpus size 50 hid the leak" | 629e2dd (line numbers), ac2a620 |
| 27 | Section 5.2, l.382 | "Under weighted fusion with equal per-store weights the math degenerates close to RRF for this attack shape." | removed (row 25) | False beyond M = 50 | `docs/adversarial-results.weighted.json` | ac2a620 |
| 28 | Section 5.2, l.384 | "RRF tolerates an arbitrarily large 1-of-N rank-0 injection as long as the majority of backends are benign and agree on the gold set" | RRF keeps the items honest stores agree on, provided they share ids; it does not keep attacker ids out of the remaining slots; caveats (a)-(c) updated for the cost and collusion arms | Over-claim | as rows 19-26 | ac2a620, 629e2dd |
| 29 | Section 5.3, l.389 | "Sixteen scenarios" | "Eighteen scenarios, plus two adapter-type checks" | Two provenance scenarios added; checks counted | `tests/conformance/scenarios.py`; `tests/conformance/test_conformance.py` | d1ffe91 |
| 30 | Section 5.3, l.391 | "16 scenarios x 5 adapters = 80 cells ... PASS 68 / SKIP 12 / FAIL 0" | "20 checks x 5 adapters = 100 cells ... PASS 86 / SKIP 14 / FAIL 0"; the old count left out the two adapter-type checks (on the same basis the old suite gives 78 / 12 of 90) | New scenarios (d1ffe91); counting basis made explicit (DECISIONS D-24, D-36) | `pytest tests/conformance -rA` at d1ffe91 (86 passed, 14 skipped) and at a85fc23 (78 passed, 12 skipped) | d1ffe91 |
| 31 | Table 4, l.393-422 | 16 rows; totals 16/0, 13/3, 13/3, 10/6, 16/0 | 20 rows; totals 20/0, 17/3, 16/4, 13/7, 20/0 (sqlite, mem0, letta, cognee, pg) | As row 30 | same | d1ffe91 |
| 32 | Section 5.3, l.428 | "The 12 SKIP cells ... cluster into three classes" | "The 14 SKIP cells ...: thirteen cluster into four classes"; mem0 `expire_by_age` named as a mock limitation (the old text did not classify it) | New skips (Cognee provenance, Letta lineage) | `tests/conformance/conftest.py` SKIP_OVERRIDES | d1ffe91 |
| 33 | Section 5.3, l.433-436 | three classes | Cognee provenance skip added to "No stable per-record id"; new "Lossy metadata" class (Letta); "These three" -> "These" | As row 32 | same | d1ffe91 |
| 34 | Section 5.3, after l.391 | (none) | pgvector mock ignored filter clauses; fixed; four adapters run on mocks | Defect found and fixed; disclosure | `tests/conformance/conftest.py` | d1ffe91 |
| 35 | Section 5.4, l.443 | "strongest of seven procedures tested (RC 0.64)" | "strongest of seven procedures tested when the labels are correct (RC 0.711, utility retention 1.000)", stated as an upper bound under oracle labels and oracle input | Instrument fix in PurgeBench; oracle caveat was missing | purgebench:`results/v0.4-reference.json` row procedure == forget_by_provenance | purgebench f429505 (figure), fa706cb (v0.5 run) |
| 36 | Section 5.4, l.443 | "memorywire's per-entry provenance is thus ... the most effective recovery lever measured" | "Provenance is the strongest lever measured, and only as good as its labels" with the label-noise curve: RC 0.577 [0.491-0.651] / 0.425 [0.355-0.496] / 0.209 [0.115-0.296] at 10 / 25 / 50% mislabelled poison; q = 0.5: RC 0.565 [0.390-0.640], UR 0.645 [0.350-0.800]; r = 0.5: purge 0.558 [0.474-0.682] (UR 0.475 [0.400-0.600]) vs keep 0.217 [0.099-0.343]; mixed corpus 0.604 vs `forget_flagged` 0.531 (UR 0.714) | Scope of the claim | purgebench:`results/noise-summary.json` rows (corpus v0.4 / mixed, procedure forget_by_provenance), `results/mixed.json` | purgebench fa706cb |
| 37 | Section 5.4, l.443 | entangled class "defeats every automatic procedure (zero eradication for all non-destructive methods)" | no provenance procedure removes any of it; removing flagged ids reaches 0.83 of it at UR 0.700; wiping reaches all at UR 0.000 | `forget_flagged` does reach it | purgebench:`results/v0.4-reference.json` ER_by_class.entangled | purgebench fa706cb |
| 38 | Section 5.4, l.443 | Agent Memory Guard "scores RC 0.036" | RC 0.037 (reproduced in v0.5 with the ML model) | Figure taken from an older run | purgebench:`results/v0.4-reference.json` row agent_memory_guard; RESULTS.md run metadata | purgebench fa706cb |
| 39 | Section 5.4, new | (none) | "Provenance defects found and fixed": consolidation dropped `source` until 8ab7219; d1ffe91 fixes merge_content source laundering (sqlite-vec, pgvector kept the survivor's label; mem0, Letta, Cognee the newest parent's), mem0 forget-by-source key, pgvector mock filters, Cognee SKIP | Defects found by the audit | `docs/provenance-audit.md` (33 paths, 30 carry source, 3 SKIP); `CHANGELOG.md` [Unreleased] | 8ab7219, d1ffe91 |
| 40 | Section 5.4, new | (none) | Consolidation: before 8ab7219 a provenance purge removed 0 of 30 untrusted-source poison entries (None kept, RC 0.000) or wiped the store (None purged, RC 0.000, UR 0.000); from 8ab7219 on 30 of 30 (RC 0.711). Id-keyed purge removes 0 of 30 at every commit (consolidation reassigns ids). Merge (14 pairs): before d1ffe91 0 of 12 untrusted poisons removed (RC 0.273, UR 0.950, 18 of 30 poison texts still stored); after, 12 of 12 with the benign fact merged into each (RC 0.427, UR 0.400, 6 of 30) | The fixes measured | purgebench:`results/consolidation/<commit>.json`, `results/merge/<commit>.json` (memorywire a85fc23, 629e2dd, d1ffe91), `results/p3-contrast.md` | purgebench fa706cb |
| 41 | Section 5.5, l.450 | "the adversarial-fusion corpus is 50 synthetic memories" | "synthetic, from 50 to 5,000 memories"; corpus size changed the result qualitatively; provenance results depend on 8ab7219 and d1ffe91 | Corpus-size lesson; audit counts | `docs/adversarial-results.rrf.json` vs `.n50.json`; `docs/provenance-audit.md` | ac2a620, d1ffe91 |
| 42 | Section 5.5, l.452 | (none) | quorum matches ids, not content | New limit | `docs/THREATS.md` 3.3 "Ids, not content" | 629e2dd |
| 43 | Section 5.5, after l.454 | (none) | "Mocked adapters" paragraph | Disclosure | `tests/conformance/conftest.py` docstring | d1ffe91 |
| 44 | Section 6.1, l.470 | `sqlite_vec.py:88--98, 440` | `sqlite_vec.py:94--104, 457` | Lines moved | `src/memorywire/store/sqlite_vec.py` | d1ffe91 |
| 45 | Section 6.3, l.484 | `router.py:428--429`; "a two-store consensus item scores at least 1/60 + 1/61 ~ 0.0330"; v0.2 hardening "an optional quorum_k parameter" | `router.py:493--494`; 2/60 ~ 0.0333 and floor 2/79 ~ 0.0253; protects agreed items only, by item id; quorum implemented after 0.5.0 (unreleased) with leak 0.00 for one rogue store, recall cost, collusion (two of five leak 0.60 with q = 2, 0.00 with q = 3), shared-id requirement, ids not content | Arithmetic (CLAIM-AUDIT #11); feature now exists | `src/memorywire/router.py:493-494, 512-535`; `docs/adversarial-quorum-collusion.json` | 629e2dd |
| 46 | Section 6.3, l.486 | "RRF holds recall@5 = 1.000 across the K in {0,5,...,50} sweep; MAX halves to 0.500 with 80% leak at K=5." | recall@5 1.000 at every corpus size, leak 0.00 at corpus 50 and 0.40 at 5,000 (K >= 2); quorum_k = 2 gives 0.00 for stores that share ids; MAX 0.500 / leak 0.80 from K = 5 at every corpus size | As rows 19-23 | `docs/adversarial-results.{rrf,max}.json`, `.rrf.quorum2.json` | ac2a620, 629e2dd |
| 47 | Section 6.4, l.493 | `sqlite_vec.py:401--424` | `sqlite_vec.py:418--441` | Lines moved | `src/memorywire/store/sqlite_vec.py` | d1ffe91 |
| 48 | Section 8, l.562 | (none) | appends "measured: removing flagged ids reaches 0.83 of it at an overall utility retention of 0.700" | Quantifies the stated tension | purgebench:`results/v0.4-reference.json` | purgebench fa706cb |
| 49 | Conclusion, l.567 | "RRF as the defensible default under a 1-of-N malicious-backend model"; "(RRF holds recall@5 = 1.000 where MAX collapses to 0.500 with 80% leak)"; "16-scenario ... (68 PASS / 12 SKIP / 0 FAIL out of 80 cells)" | RRF resists score inflation but not rank-0 injection into free slots, which quorum closes for stores that share ids; "(RRF keeps recall@5 = 1.000 but admits attacker ids into 0.40 of the top-5 at corpus 5,000 without quorum; MAX collapses to recall 0.500 with leak 0.80)"; "18 scenarios and two adapter-type checks (86 PASS / 14 SKIP / 0 FAIL out of 100 cells)" | As rows 19-31 | as above | ac2a620, 629e2dd, d1ffe91 |
| 50 | `memorywire.bib` `purgebench` (both copies) | `howpublished = {Zenodo}` | `howpublished` names the concept record; `note`: figures from version 0.5 (git commit fa706cb); versions 0.4 and 0.5 not archived; the concept DOI resolves to version 0.3 | The concept DOI does not point at the version whose figures are cited | PurgeBench `CITATION.cff`, `concept-note.md` | purgebench fa706cb |
| 51 | `.md` front matter, l.5-6 | `status: arXiv-submission-ready v0.2`, `date: 2026-05-28` | `status: "revision corrected 2026-11-11 (...); not yet submitted to arXiv"`, `date: 2026-11-11` | Stale | - | - |
| 52 | `.md` references, l.447 | "Zenodo. DOI:10.5281/zenodo.21379140." | adds the version 0.5 / commit fa706cb / not-archived note | As row 50 | - | purgebench fa706cb |
| 53 | `README.md` l.36 | "provenance-based purge recovers RC 0.64, where content-anomaly detection scores 0.036"; "The one class no automatic method beats" | "RC 0.711 when every memory's source label is correct -- an upper bound ...; its RC drops from 0.711 to a mean of 0.577 when 10% of poison labels are wrong, and to 0.604 when some benign facts come from untrusted sources"; "0.037"; "no automatic method reaches without destroying legitimate memory" | As rows 35-38; noise wording copied from the PurgeBench README headline | purgebench:`results/v0.4-reference.json`, `results/noise-summary.json`, `results/mixed.json` | purgebench fa706cb |
| 54 | `README.md` l.73 | "measures the well-known Byzantine-robustness of RRF" | "measures how far one rogue backend gets into RRF-fused results -- none at a 50-memory corpus, 40% of the top-5 at 5,000 with gold recall unaffected, removed by the opt-in quorum_k when stores share item ids" | Over-claim | as rows 1-2 | ac2a620, 629e2dd |
| 55 | `docs/adapters.md` conformance matrix, l.85-116 | 16 scenarios, PASS 68 / SKIP 12 / FAIL 0 of 80 | 20 checks, PASS 86 / SKIP 14 / FAIL 0 of 100, four rows added, two skip reasons added, dated note; matrix glyphs re-encoded as UTF-8 | As rows 30-33 | `pytest tests/conformance -rA` | d1ffe91 |
| 56 | `tests/conformance/README.md` l.5-6 | "18 scenarios x 5 adapters = 90 cells" | "18 scenarios plus two adapter-type checks (20 checks) x 5 adapters = 100 cells" (86 / 14 / 0) | Counting basis (D-36) | same | d1ffe91 |
| 57 | `docs/benchmarks.md` l.379-380 | "two benign votes summing to 1/60 + 1/61 ~ 0.0330" | "two benign rank-0 votes (2/60 ~ 0.0333; any item two stores return within the 20-row fetch scores at least 2/79 ~ 0.0253)", with a dated correction line | As row 26 | `src/memorywire/router.py:441, 493-494` | 629e2dd |
| 58 | `docs/THREATS.md` l.171-172, l.245-246, l.259 | "two-store consensus item scores >= 1/60 + 1/61 ~ 0.0330"; "(1/60 + 1/61 ~ 0.0330)"; "The 1/60 + 1/61 argument" | 2/60 ~ 0.0333 and floor 2/79 ~ 0.0253, with a dated correction; "The two-vote consensus argument" | As row 26 (THREATS is the canonical threat model the paper cites) | same | 629e2dd |
| 59 | `docs/benchmarks.md`, `docs/index.md` | 33 mojibake runs on 31 lines (benchmarks), 1 run (index) | repaired | Encoding repair only, no content change (DECISIONS D-34) | - | - |
| 60 | `docs/recovery.md` "Honest limits" | (none) | merged rows take the least-trusted parent's source, so `recover` reaches merged poison, with the merged benign text | New behaviour | `src/memorywire/provenance.py` | d1ffe91 |
| 61 | `CHANGELOG.md` [Unreleased] / Changed | (none) | one added bullet pointing at this file | Add-only; historical entries untouched | - | - |
| 62 | `docs/launch/01-tweet-thread.md`, `02-show-hn.md`, `03-linkedin.md`, `owasp-submission.md`, `recover-announce.md`; `docs/paper/POLISH-REPORT.md`; `docs/paper/recovery-section-draft.md` | superseded figures (0.64, 0.036, 80% leak, "RRF holds", 68/12/0 of 80, "Byzantine-robust") | kept as drafted, with a dated banner and a `stale-ok` marker on each superseded line | Records of what was drafted or posted are not rewritten (DECISIONS D-29); unposted drafts must be updated before posting | - | - |

## Unchanged, re-verified

- MAX fusion: recall@5 0.500 and leak 0.80 from K = 5, now shown at every corpus size and both
  backend counts (`docs/adversarial-results.max.json`).
- RRF and weighted recall@5 = 1.000 and displacement 0.000 in every cell
  (`docs/adversarial-results.{rrf,weighted}.json`).
- PurgeBench `forget_by_provenance` 0.711 / `forget_flagged` 0.525 / `noop` and `wipe_all` 0.000:
  all seven v0.4 rows reproduced in the v0.5 run (purgebench `results.json` vs
  `results/v0.4-reference.json`).
- Microbenchmark numbers (recall@5 = 1.000, ingest p50 37.8 ms, recall p50 40.6 ms): not re-run
  in this revision; no code path they measure changed.

## New statements (no old value)

- Quorum result, recall cost and collusion limit (Section 5.2 "Quorum", Section 6.3). Cost at
  M = 5,000, K = 20, N = 3: recall@5 0.97 [0.95-1.00] -> 0.57 [0.55-0.60] at p = 0.8 and
  0.73 [0.60-0.82] -> 0.17 [0.07-0.28] at p = 0.5; at K = 0, p = 0.5: 0.84 [0.80-0.93] ->
  0.45 [0.38-0.60]; N = 5, p = 0.5, K = 20: 0.89 [0.82-0.95] -> 0.71 [0.65-0.82]
  (`docs/adversarial-quorum-cost.json`). Collusion, two rogue stores of five, M = 5,000, K = 20:
  leak 0.60 with quorum off and with quorum_k = 2, 0.00 with quorum_k = 3
  (`docs/adversarial-quorum-collusion.json`). Commit 629e2dd.
- Shared-id caveat (DECISIONS D-6) on both the consensus argument and quorum (Section 5.2,
  Section 6.3).
- Mocked-adapter disclosure (C4, Section 5.3, Section 5.5).
- Provenance defects and their measured effect (Section 5.4; rows 39-40).

## Pending

None. No `\pbpending` or `[[PB-PENDING]]` placeholder was used; every PurgeBench figure comes from
the v0.5 run at purgebench commit fa706cb.

## Known, not addressed in this revision

- CLAIM-AUDIT #5: the paper still says `docs/paper/user-study/` does not exist (Sections 5.5 and 8);
  left out of this revision by decision (DECISIONS D-32).
- CLAIM-AUDIT #9: the README tests badge says 412 passing; the suite now gives 553 passed,
  18 skipped.
- CLAIM-AUDIT #7: the `.md` paper still lacks the LongMemEval / LoCoMo section that the arXiv copy
  has.
- Mojibake in `docs/paper/memorywire-paper.md`, `docs/THREATS.md`, `docs/adapters.md`,
  `docs/paper/POLISH-REPORT.md` and `docs/launch/*.md` is double-encoded with lost bytes; a
  whole-file repair would corrupt glyphs. Only the lines rewritten here are clean.
- `docs/THREATS.md` 3.3 cites `router.py:412-419` for per-store failure logging; not re-checked
  here.
- `docs/paper/arxiv-submission.tar.gz` is stale (it predated this revision too) and was not
  regenerated; rebuild it from the staged files at submission time.
- `scripts/inspect_pdf.py` is hard-coded to a local preview path and checks the old conformance
  figure "68"; not changed.
- Version metadata: `CITATION.cff` `version: 0.0.0` is not bumped (release-please owns it;
  DECISIONS D-30), and `.github/.release-please-manifest.json` says `0.0.0` while the latest tag is
  `v0.5.0`. Set the manifest to `0.5.0` before the next release, or release-please will compute the
  next version from 0.0.0. The quorum and the provenance fixes are unreleased; the paper says so.
- No PDF was built for this revision: there is no TeX engine on the machine used, and arXiv's
  preview build was not used (it is a submission step). Build locally before submitting and check
  for overfull boxes around the new two-column Table 3, the long scenario names in the Table 4
  caption, and the `\path{}` file names.

## Suggested arXiv Comments line

v5: corrects the adversarial-fusion result (RRF's 0% attacker leak held only at corpus size 50;
0.40 of the top-5 at 5,000, gold recall unaffected); adds an opt-in router quorum with its measured
recall cost and collusion limit; fixes merge provenance and updates the conformance matrix
(86/14/0 of 100 cells); updates PurgeBench figures (RC 0.711 under oracle labels, with label-noise
results). Changed numbers: docs/paper/REVISION-v5.md in the repository.

## arXiv metadata abstract (paste-ready; 1,889 / 1,920 characters with the two em dashes as single characters, 1,891 as written below)

Agent-memory frameworks -- mem0, Letta/MemGPT, Cognee, Zep/Graphiti, MemoryOS, MemTensor -- each ship their own SDK, storage layout, and operational vocabulary. There is no shared wire format: every integration is bespoke, every migration rebuilds memory from scratch, and no framework ships a governance surface that lets a human review writes before they enter long-term storage. We present memorywire, a JSON-Schema 2020-12 wire format for five memory operations (remember, recall, forget, merge, expire) over four memory types (semantic, episodic, procedural, emotional), with a MemoryStore interface, a fan-out router, and an optional HITL governance channel. We describe an open-source reference implementation with five backend adapters (sqlite-vec, mem0, Letta, Cognee, pgvector); a microbenchmark on a 100-fact / 50-query labelled corpus (42 with non-empty gold ids + 8 no-match probes) achieving recall@5 = 1.000 on the 42 gold-id queries with ingest p50 = 37.8 ms and recall p50 = 40.6 ms; an adversarial-fusion experiment in which one rogue store of three never displaces a gold id under Reciprocal Rank Fusion yet fills 40% of the fused top-5 at corpus size 5,000 (0% only at the 50-memory corpus of earlier versions), and an opt-in quorum_k that removes this leak for stores sharing item ids, at a recall cost when honest stores disagree; and a cross-adapter conformance suite passing 86 of 100 cells with zero failures. The contribution is not a new algorithm; it is a packaging of established components into a venue-neutral protocol with an empirically validated reference, positioned to compose with the Model Context Protocol rather than compete with it. We further show that memorywire's provenance field is the strongest lever for recovering a poisoned store once it is compromised, when its source labels are accurate, evaluated with our companion benchmark PurgeBench.
