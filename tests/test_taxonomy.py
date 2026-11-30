"""Tests for the arXiv taxonomy (T03). No cluster or data required."""

from scholarsearch.taxonomy import (
    ARCHIVE_TO_GROUP,
    GROUP_NAMES,
    LEGACY_ARCHIVES,
    archives_for_categories,
    group_for_category,
    groups_for_categories,
    primary_archive,
)


def test_primary_archive_splits_on_first_dot_only():
    assert primary_archive("cs.CL") == "cs"
    assert primary_archive("astro-ph.CO") == "astro-ph"
    assert primary_archive("hep-th") == "hep-th"  # no dot
    assert primary_archive("cmp-lg") == "cmp-lg"  # legacy, no dot


def test_modern_category_groups():
    assert group_for_category("cs.LG") == "cs"
    assert group_for_category("math.AG") == "math"
    assert group_for_category("hep-th") == "physics"
    assert group_for_category("q-bio.NC") == "q-bio"
    assert group_for_category("eess.SP") == "eess"


def test_legacy_archives_map_to_modern_groups():
    assert group_for_category("cmp-lg") == "cs"
    assert group_for_category("alg-geom") == "math"
    assert group_for_category("chao-dyn") == "physics"
    assert LEGACY_ARCHIVES <= set(ARCHIVE_TO_GROUP)


def test_unknown_category_is_none():
    assert group_for_category("zz.XX") is None


def test_every_group_target_is_a_known_group():
    assert set(ARCHIVE_TO_GROUP.values()) <= set(GROUP_NAMES)


def test_multi_category_dedup_preserves_order():
    cats = ["cs.CL", "cs.LG", "stat.ML", "math.OC"]
    assert archives_for_categories(cats) == ["cs", "stat", "math"]
    assert groups_for_categories(cats) == ["cs", "stat", "math"]
