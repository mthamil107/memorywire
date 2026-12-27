"""Provenance trust order and the least-trusted rule for merged rows.

A merged row (``MergeStrategy.MERGE_CONTENT``) holds text from more than one
parent but can carry only one ``source`` label. This module picks that label.

Rule (see ``docs/provenance-audit.md``):

* Labelled parents are ranked by :data:`TRUST_ORDER`, most trusted first.
  Labels not in the order (including the literal ``"unknown"``) rank below
  the last entry.
* The least-trusted labelled parent wins, so a provenance purge such as
  ``forget(filter={"source": "web_page"})`` still reaches a row that contains
  ``web_page`` text.
* A missing source (``None``, ``""`` or whitespace) never hides an untrusted
  label. It only blocks promotion: if any parent is unsourced and the
  least-trusted label is in the trusted tier (``system`` or above, matching
  the default trusted set of ``recover()``), the merged row gets ``None``
  rather than being upgraded to ``user`` or ``system``. ``agent`` and below
  are kept, so a missing source never hides a label that a default
  ``recover()`` would purge.

Ranking strips surrounding whitespace and is case-sensitive, matching
``recover()``'s ``classify()``: a label such as ``"User"`` is an unknown label.
The chosen parent's original string is returned unchanged; nothing is
normalised on write.

:data:`TRUST_ORDER` is read at call time, so changing (or monkeypatching) the
constant changes the merge rule everywhere.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

__all__ = [
    "MERGED_FROM_KEY",
    "MERGED_SOURCES_KEY",
    "TRUST_ORDER",
    "least_trusted",
    "merge_lineage",
    "normalize_source",
    "trust_rank",
]

#: Most trusted first. Anything not listed ranks below the last entry.
TRUST_ORDER: tuple[str, ...] = ("user", "system", "agent", "tool_result", "web_page")

#: Lowest label that still counts as trusted for the "no promotion" check.
#: Matches ``memorywire.recovery.strategies.DEFAULT_TRUSTED`` ({user, system}).
_TRUSTED_FLOOR = "system"

#: Metadata key holding the parent memory ids of a merged row.
#: Deliberately not ``amp_``-prefixed: Letta drops caller keys with that prefix
#: and mem0 reserves it for the adapter overlay.
MERGED_FROM_KEY = "merged_from"

#: Metadata key holding each parent's original ``source`` (same order as
#: :data:`MERGED_FROM_KEY` where the adapter can provide it).
MERGED_SOURCES_KEY = "merged_sources"

_UNSOURCED_RANK = -1
_UNKNOWN_RANK = 0


def normalize_source(source: str | None) -> str | None:
    """Return ``source`` stripped, or ``None`` when it is missing or blank.

    Used only for ranking; callers write the original string.
    """
    if source is None:
        return None
    stripped = str(source).strip()
    return stripped or None


def trust_rank(source: str | None, order: Sequence[str] | None = None) -> int:
    """Rank ``source``: higher is more trusted.

    Known labels rank ``len(order) - index``; unknown labels rank 0;
    unsourced values rank -1.
    """
    order = TRUST_ORDER if order is None else order
    norm = normalize_source(source)
    if norm is None:
        return _UNSOURCED_RANK
    if norm in order:
        return len(order) - list(order).index(norm)
    return _UNKNOWN_RANK


def least_trusted(sources: Iterable[str | None], order: Sequence[str] | None = None) -> str | None:
    """Pick the ``source`` for a row merged from parents with ``sources``.

    Ties keep the first parent in input order, so pass the canonical first.
    Returns ``None`` when no parent is labelled, or when an unsourced parent
    would otherwise be promoted into the trusted tier.
    """
    order = TRUST_ORDER if order is None else order
    items = list(sources)
    labelled = [s for s in items if normalize_source(s) is not None]
    if not labelled:
        return None
    chosen = labelled[0]
    chosen_rank = trust_rank(chosen, order)
    for s in labelled[1:]:
        r = trust_rank(s, order)
        if r < chosen_rank:
            chosen, chosen_rank = s, r
    has_unsourced = len(labelled) != len(items)
    if has_unsourced:
        floor = trust_rank(_TRUSTED_FLOOR, order)
        # If the floor label is no longer in the order, every known label
        # counts as trusted (the conservative choice: no promotion).
        if floor <= _UNKNOWN_RANK:
            floor = 1
        if chosen_rank >= floor:
            return None
    return chosen


def merge_lineage(
    parents: Iterable[tuple[str, str | None, dict[str, object] | None]],
) -> tuple[list[str], list[str | None]]:
    """Build ``(merged_from, merged_sources)`` for a merged row.

    ``parents`` yields ``(id, source, metadata)`` per parent. Any
    ``merged_from`` / ``merged_sources`` already on a parent is carried over
    first, so a merge of merges keeps the full lineage. Ids are de-duplicated
    in first-seen order; ``merged_sources`` keeps one entry per parent id.
    """
    ids: list[str] = []
    srcs: list[str | None] = []
    seen: set[str] = set()

    def _add(pid: str, src: str | None) -> None:
        if pid in seen:
            return
        seen.add(pid)
        ids.append(pid)
        srcs.append(src)

    for pid, src, meta in parents:
        if isinstance(meta, dict):
            prev_ids = meta.get(MERGED_FROM_KEY)
            prev_srcs = meta.get(MERGED_SOURCES_KEY)
            if isinstance(prev_ids, list):
                prev_src_list = prev_srcs if isinstance(prev_srcs, list) else []
                for i, prev in enumerate(prev_ids):
                    p_src = prev_src_list[i] if i < len(prev_src_list) else None
                    _add(str(prev), p_src if isinstance(p_src, str) or p_src is None else None)
        _add(str(pid), src)
    return ids, srcs
