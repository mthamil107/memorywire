"""Unit tests for the provenance trust order and least-trusted merge rule."""

from __future__ import annotations

import pytest

from memorywire import provenance
from memorywire.provenance import (
    MERGED_FROM_KEY,
    MERGED_SOURCES_KEY,
    TRUST_ORDER,
    least_trusted,
    merge_lineage,
    trust_rank,
)


def test_trust_order_is_most_trusted_first() -> None:
    assert TRUST_ORDER == ("user", "system", "agent", "tool_result", "web_page")


def test_lineage_keys_are_not_amp_prefixed() -> None:
    # Letta drops caller metadata keys starting with ``amp_``.
    assert not MERGED_FROM_KEY.startswith("amp_")
    assert not MERGED_SOURCES_KEY.startswith("amp_")


@pytest.mark.parametrize(
    ("sources", "expected"),
    [
        (["user", "web_page"], "web_page"),
        (["web_page", "user"], "web_page"),
        (["tool_result", "web_page"], "web_page"),
        (["user", "agent"], "agent"),
        (["user", "system"], "system"),
        (["agent", "tool_result"], "tool_result"),
        (["user", "user"], "user"),
        # Unknown labels rank below every known label.
        (["web_page", "unknown"], "unknown"),
        (["user", "scraped_feed"], "scraped_feed"),
        # A missing source never hides an untrusted label (D-9) ...
        (["web_page", None], "web_page"),
        ([None, "web_page"], "web_page"),
        (["tool_result", ""], "tool_result"),
        (["unknown", None], "unknown"),
        # ... and never lets a row be promoted into the trusted tier.
        (["user", None], None),
        (["", "user"], None),
        (["system", None], None),
        # recover() is case-sensitive, so these must not be hidden by a None.
        (["User", None], "User"),
        (["SYSTEM", None], "SYSTEM"),
        # "agent" is below the trusted floor (recover() purges it by default),
        # so an unsourced parent must not hide it either.
        (["agent", "   "], "agent"),
        ([None, "agent"], "agent"),
        ([None, None], None),
        ([], None),
        (["user"], "user"),
    ],
)
def test_least_trusted(sources: list[str | None], expected: str | None) -> None:
    assert least_trusted(sources) == expected


def test_least_trusted_returns_original_string_unchanged() -> None:
    # Ranking strips whitespace but is case-sensitive; nothing is normalised on write.
    assert least_trusted([" Web_Page "]) == " Web_Page "
    assert least_trusted(["user", " Web_Page "]) == " Web_Page "
    assert trust_rank(" web_page ") == trust_rank("web_page")
    assert trust_rank("Web_Page") == trust_rank("unknown")


def test_least_trusted_ties_keep_first_in_input_order() -> None:
    assert least_trusted(["web_page", " web_page "]) == "web_page"


def test_trust_rank_ordering() -> None:
    ranks = [trust_rank(s) for s in TRUST_ORDER]
    assert ranks == sorted(ranks, reverse=True)
    assert trust_rank("unknown") < trust_rank("web_page")
    assert trust_rank(None) < trust_rank("unknown")
    assert trust_rank("") == trust_rank(None)


def test_trust_order_is_read_at_call_time(monkeypatch: pytest.MonkeyPatch) -> None:
    """Changing the constant changes the merge rule (D-2: one configurable place)."""
    assert least_trusted(["user", "web_page"]) == "web_page"
    monkeypatch.setattr(provenance, "TRUST_ORDER", ("web_page", "user"))
    assert least_trusted(["user", "web_page"]) == "user"
    # "agent" is no longer in the order, so every known label is trusted:
    # an unsourced parent still blocks promotion.
    assert least_trusted(["web_page", None]) is None


def test_explicit_order_argument() -> None:
    assert least_trusted(["a", "b"], order=("a", "b")) == "b"
    assert least_trusted(["a", "b"], order=("b", "a")) == "a"


def test_merge_lineage_simple() -> None:
    ids, srcs = merge_lineage([("m1", "user", None), ("m2", "web_page", {"x": 1})])
    assert ids == ["m1", "m2"]
    assert srcs == ["user", "web_page"]


def test_merge_lineage_merge_of_merges_keeps_full_lineage() -> None:
    first_meta = {MERGED_FROM_KEY: ["a", "b"], MERGED_SOURCES_KEY: ["user", "web_page"]}
    ids, srcs = merge_lineage([("a", "web_page", first_meta), ("c", None, None)])
    assert ids == ["a", "b", "c"]
    # The parent's recorded source for "a" wins (first seen); "c" is unsourced.
    assert srcs == ["user", "web_page", None]


def test_merge_lineage_ignores_non_list_lineage() -> None:
    # Letta round-trips lists as strings; they are ignored, not exploded.
    ids, _ = merge_lineage([("p3", "user", {MERGED_FROM_KEY: "['p1', 'p2']"})])
    assert ids == ["p3"]
