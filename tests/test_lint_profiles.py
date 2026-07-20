from dataclasses import FrozenInstanceError
from typing import Any, cast

import pytest

import lingomux.subtitles as subtitles
from lingomux.errors import InvalidInputError
from lingomux.subtitles.models import SubtitleCue, TimedDocument
from lingomux.subtitles.profiles import (
    BROADCAST_PROFILE,
    BROADCAST_PROFILE_ID,
    GENERAL_PROFILE,
    GENERAL_PROFILE_ID,
    LINT_PROFILE_REGISTRY,
    STREAMING_PROFILE,
    STREAMING_PROFILE_ID,
    LintProfileRegistry,
    NamedLintProfile,
    get_lint_profile,
)
from lingomux.subtitles.quality import LintProfile, lint_document


def test_builtin_profile_ids_are_explicit_and_stable() -> None:
    assert GENERAL_PROFILE.id == GENERAL_PROFILE_ID == "general"
    assert BROADCAST_PROFILE.id == BROADCAST_PROFILE_ID == "broadcast"
    assert STREAMING_PROFILE.id == STREAMING_PROFILE_ID == "streaming"
    assert LINT_PROFILE_REGISTRY.ids == ("general", "broadcast", "streaming")


def test_subtitle_package_exports_named_profiles() -> None:
    assert subtitles.NamedLintProfile is NamedLintProfile
    assert subtitles.LintProfileRegistry is LintProfileRegistry
    assert subtitles.LINT_PROFILE_REGISTRY is LINT_PROFILE_REGISTRY
    assert subtitles.get_lint_profile is get_lint_profile


def test_builtin_profiles_keep_conservative_threshold_ordering() -> None:
    general = get_lint_profile("general")
    broadcast = get_lint_profile("broadcast")
    streaming = get_lint_profile("streaming")

    assert broadcast.max_characters_per_second < general.max_characters_per_second
    assert broadcast.max_graphemes_per_line < general.max_graphemes_per_line
    assert broadcast.min_duration_us > streaming.min_duration_us > general.min_duration_us
    assert broadcast.max_duration_us == streaming.max_duration_us < general.max_duration_us
    assert broadcast.min_gap_us > streaming.min_gap_us == general.min_gap_us


def test_profile_lookup_normalizes_ids_and_bcp47_aliases() -> None:
    by_alias = get_lint_profile(" GENERAL ", language="fas_AF")
    by_normalized_tag = get_lint_profile("general", language="fa-AF")

    assert by_alias is by_normalized_tag
    assert by_alias is GENERAL_PROFILE.language_overrides["fa"]


def test_language_lookup_prefers_the_longest_normalized_override() -> None:
    base = LintProfile(max_graphemes_per_line=42)
    chinese = LintProfile(max_graphemes_per_line=20)
    traditional = LintProfile(max_graphemes_per_line=18)
    named = NamedLintProfile(
        id="custom",
        default=base,
        language_overrides={"zh": chinese, "zh_hant": traditional},
    )

    assert named.resolve("ZH-hant-tw") is traditional
    assert named.resolve("zh-Hans-CN") is chinese
    assert named.resolve("en") is base


def test_language_override_keys_are_copied_and_normalized() -> None:
    strict = LintProfile(max_graphemes_per_line=30)
    source = {"eng_US": strict}
    named = NamedLintProfile(id="copy-test", default=LintProfile(), language_overrides=source)
    source.clear()

    assert tuple(named.language_overrides) == ("en-US",)
    assert named.resolve("EN-us") is strict
    with pytest.raises(TypeError):
        cast(dict[str, LintProfile], named.language_overrides)["fr"] = LintProfile()


def test_registry_copies_entries_and_cannot_be_reassigned() -> None:
    named = NamedLintProfile(id="custom", default=LintProfile())
    source = [named]
    registry = LintProfileRegistry(source)
    source.clear()

    assert registry.ids == ("custom",)
    assert registry.profiles == (named,)
    with pytest.raises(FrozenInstanceError):
        cast(Any, registry).profiles = ()


def test_registry_rejects_duplicate_normalized_ids() -> None:
    with pytest.raises(InvalidInputError, match="Duplicate lint profile ID: same"):
        LintProfileRegistry(
            (
                NamedLintProfile(id="same", default=LintProfile()),
                NamedLintProfile(id="SAME", default=LintProfile()),
            )
        )


def test_profile_rejects_duplicate_normalized_language_overrides() -> None:
    with pytest.raises(InvalidInputError, match="Duplicate lint profile language override: fa"):
        NamedLintProfile(
            id="duplicate-language",
            default=LintProfile(),
            language_overrides={"fa": LintProfile(), "fas": LintProfile()},
        )


@pytest.mark.parametrize("profile_id", ["", "has spaces", "_private", "a" * 65])
def test_profile_rejects_invalid_ids(profile_id: str) -> None:
    with pytest.raises(InvalidInputError, match="Invalid lint profile ID"):
        NamedLintProfile(id=profile_id, default=LintProfile())


def test_profile_lookup_rejects_an_unknown_id() -> None:
    with pytest.raises(InvalidInputError) as error:
        get_lint_profile("cinema")

    assert str(error.value) == "Unknown lint profile: cinema"


def test_profile_lookup_rejects_an_invalid_language_tag() -> None:
    with pytest.raises(InvalidInputError, match="Invalid BCP 47 language tag"):
        get_lint_profile("general", language="not a tag")


def test_profile_rejects_duplicate_language_aliases_at_construction() -> None:
    with pytest.raises(InvalidInputError, match="Duplicate lint profile language override"):
        NamedLintProfile(
            id="alias-test",
            default=LintProfile(),
            language_overrides={"eng": LintProfile(), "en": LintProfile()},
        )


def test_broadcast_line_threshold_adds_an_issue() -> None:
    document = TimedDocument(
        language="en",
        cues=[SubtitleCue(id="1", start_us=0, end_us=3_000_000, text="x" * 40)],
    )

    general_codes = {
        issue.code for issue in lint_document(document, profile=get_lint_profile("general")).issues
    }
    broadcast_codes = {
        issue.code
        for issue in lint_document(document, profile=get_lint_profile("broadcast")).issues
    }

    assert "line-length" not in general_codes
    assert "line-length" in broadcast_codes


def test_duration_thresholds_change_profile_results() -> None:
    document = TimedDocument(
        language="en",
        cues=[SubtitleCue(id="1", start_us=0, end_us=800_000, text="Short")],
    )

    general_codes = {
        issue.code for issue in lint_document(document, profile=get_lint_profile("general")).issues
    }
    broadcast_codes = {
        issue.code
        for issue in lint_document(document, profile=get_lint_profile("broadcast")).issues
    }
    streaming_codes = {
        issue.code
        for issue in lint_document(document, profile=get_lint_profile("streaming")).issues
    }

    assert "short-duration" not in general_codes
    assert "short-duration" in broadcast_codes
    assert "short-duration" not in streaming_codes


def test_gap_thresholds_change_profile_results() -> None:
    document = TimedDocument(
        language="en",
        cues=[
            SubtitleCue(id="1", start_us=0, end_us=1_000_000, text="First"),
            SubtitleCue(id="2", start_us=1_100_000, end_us=2_100_000, text="Second"),
        ],
    )

    general_codes = {
        issue.code for issue in lint_document(document, profile=get_lint_profile("general")).issues
    }
    broadcast_codes = {
        issue.code
        for issue in lint_document(document, profile=get_lint_profile("broadcast")).issues
    }

    assert "short-gap" not in general_codes
    assert "short-gap" in broadcast_codes


def test_language_override_changes_lint_results() -> None:
    document = TimedDocument(
        language="en",
        cues=[SubtitleCue(id="1", start_us=0, end_us=3_000_000, text="x" * 38)],
    )

    english_codes = {
        issue.code
        for issue in lint_document(
            document,
            profile=get_lint_profile("general", language="eng"),
        ).issues
    }
    persian_codes = {
        issue.code
        for issue in lint_document(
            document,
            profile=get_lint_profile("general", language="fas"),
        ).issues
    }

    assert "line-length" not in english_codes
    assert "line-length" in persian_codes
