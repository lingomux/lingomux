from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from lingomux.errors import InvalidInputError
from lingomux.languages import normalize_language_tag
from lingomux.subtitles.quality import LintProfile

__all__ = [
    "BROADCAST_PROFILE",
    "BROADCAST_PROFILE_ID",
    "GENERAL_PROFILE",
    "GENERAL_PROFILE_ID",
    "LINT_PROFILE_REGISTRY",
    "STREAMING_PROFILE",
    "STREAMING_PROFILE_ID",
    "LintProfileRegistry",
    "NamedLintProfile",
    "get_lint_profile",
]

PROFILE_ID = re.compile(r"^[a-z][a-z0-9-]{0,63}$")
GENERAL_PROFILE_ID = "general"
BROADCAST_PROFILE_ID = "broadcast"
STREAMING_PROFILE_ID = "streaming"


def _empty_language_overrides() -> Mapping[str, LintProfile]:
    return {}


@dataclass(frozen=True, slots=True)
class NamedLintProfile:
    id: str
    default: LintProfile
    language_overrides: Mapping[str, LintProfile] = field(default_factory=_empty_language_overrides)

    def __post_init__(self) -> None:
        normalized_id = self.id.strip().lower()
        if PROFILE_ID.fullmatch(normalized_id) is None:
            raise InvalidInputError(f"Invalid lint profile ID: {self.id}")
        normalized_overrides: dict[str, LintProfile] = {}
        for language, profile in self.language_overrides.items():
            normalized_language = normalize_language_tag(language)
            if normalized_language in normalized_overrides:
                raise InvalidInputError(
                    f"Duplicate lint profile language override: {normalized_language}"
                )
            normalized_overrides[normalized_language] = profile
        object.__setattr__(self, "id", normalized_id)
        object.__setattr__(
            self,
            "language_overrides",
            MappingProxyType(normalized_overrides),
        )

    def resolve(self, language: str = "und") -> LintProfile:
        normalized_language = normalize_language_tag(language)
        exact = self.language_overrides.get(normalized_language)
        if exact is not None:
            return exact
        matching_overrides = (
            (override_language, profile)
            for override_language, profile in self.language_overrides.items()
            if normalized_language.startswith(f"{override_language}-")
        )
        match = max(
            matching_overrides,
            key=lambda item: len(item[0].split("-")),
            default=None,
        )
        return self.default if match is None else match[1]


@dataclass(frozen=True, slots=True, init=False)
class LintProfileRegistry:
    profiles: tuple[NamedLintProfile, ...]
    _profiles_by_id: Mapping[str, NamedLintProfile] = field(repr=False)

    def __init__(self, profiles: Iterable[NamedLintProfile]) -> None:
        copied_profiles = tuple(profiles)
        by_id: dict[str, NamedLintProfile] = {}
        for profile in copied_profiles:
            if profile.id in by_id:
                raise InvalidInputError(f"Duplicate lint profile ID: {profile.id}")
            by_id[profile.id] = profile
        object.__setattr__(self, "profiles", copied_profiles)
        object.__setattr__(self, "_profiles_by_id", MappingProxyType(by_id))

    @property
    def ids(self) -> tuple[str, ...]:
        return tuple(profile.id for profile in self.profiles)

    def named(self, profile_id: str) -> NamedLintProfile:
        normalized_id = profile_id.strip().lower()
        profile = self._profiles_by_id.get(normalized_id)
        if profile is None:
            raise InvalidInputError(f"Unknown lint profile: {profile_id}")
        return profile

    def resolve(self, profile_id: str, *, language: str = "und") -> LintProfile:
        return self.named(profile_id).resolve(language)


def _with_thresholds(profile: LintProfile, **changes: float | int) -> LintProfile:
    return LintProfile.model_validate(profile.model_dump() | changes)


GENERAL_PROFILE = NamedLintProfile(
    id=GENERAL_PROFILE_ID,
    default=LintProfile(),
    language_overrides={
        "ar": LintProfile(max_characters_per_second=17.0, max_graphemes_per_line=36),
        "fa": LintProfile(max_characters_per_second=17.0, max_graphemes_per_line=36),
        "ja": LintProfile(max_characters_per_second=10.0, max_graphemes_per_line=20),
        "ko": LintProfile(max_characters_per_second=12.0, max_graphemes_per_line=24),
        "zh": LintProfile(max_characters_per_second=10.0, max_graphemes_per_line=20),
    },
)

BROADCAST_PROFILE = NamedLintProfile(
    id=BROADCAST_PROFILE_ID,
    default=LintProfile(
        max_characters_per_second=17.0,
        max_graphemes_per_line=37,
        max_lines=2,
        min_duration_us=1_000_000,
        max_duration_us=7_000_000,
        min_gap_us=120_000,
    ),
    language_overrides={
        "ar": LintProfile(
            max_characters_per_second=15.0,
            max_graphemes_per_line=34,
            min_duration_us=1_000_000,
            max_duration_us=7_000_000,
            min_gap_us=120_000,
        ),
        "fa": LintProfile(
            max_characters_per_second=15.0,
            max_graphemes_per_line=34,
            min_duration_us=1_000_000,
            max_duration_us=7_000_000,
            min_gap_us=120_000,
        ),
        "ja": LintProfile(
            max_characters_per_second=9.0,
            max_graphemes_per_line=18,
            min_duration_us=1_000_000,
            max_duration_us=7_000_000,
            min_gap_us=120_000,
        ),
        "ko": LintProfile(
            max_characters_per_second=10.0,
            max_graphemes_per_line=22,
            min_duration_us=1_000_000,
            max_duration_us=7_000_000,
            min_gap_us=120_000,
        ),
        "zh": LintProfile(
            max_characters_per_second=9.0,
            max_graphemes_per_line=18,
            min_duration_us=1_000_000,
            max_duration_us=7_000_000,
            min_gap_us=120_000,
        ),
    },
)

STREAMING_PROFILE = NamedLintProfile(
    id=STREAMING_PROFILE_ID,
    default=LintProfile(
        max_characters_per_second=20.0,
        max_graphemes_per_line=42,
        max_lines=2,
        min_duration_us=750_000,
        max_duration_us=7_000_000,
        min_gap_us=80_000,
    ),
    language_overrides={
        "ar": _with_thresholds(
            LintProfile(),
            max_characters_per_second=17.0,
            max_graphemes_per_line=38,
            min_duration_us=750_000,
            max_duration_us=7_000_000,
        ),
        "fa": _with_thresholds(
            LintProfile(),
            max_characters_per_second=17.0,
            max_graphemes_per_line=38,
            min_duration_us=750_000,
            max_duration_us=7_000_000,
        ),
        "ja": _with_thresholds(
            LintProfile(),
            max_characters_per_second=10.0,
            max_graphemes_per_line=22,
            min_duration_us=750_000,
            max_duration_us=7_000_000,
        ),
        "ko": _with_thresholds(
            LintProfile(),
            max_characters_per_second=12.0,
            max_graphemes_per_line=24,
            min_duration_us=750_000,
            max_duration_us=7_000_000,
        ),
        "zh": _with_thresholds(
            LintProfile(),
            max_characters_per_second=10.0,
            max_graphemes_per_line=22,
            min_duration_us=750_000,
            max_duration_us=7_000_000,
        ),
    },
)

LINT_PROFILE_REGISTRY = LintProfileRegistry((GENERAL_PROFILE, BROADCAST_PROFILE, STREAMING_PROFILE))


def get_lint_profile(
    profile_id: str,
    *,
    language: str = "und",
    registry: LintProfileRegistry = LINT_PROFILE_REGISTRY,
) -> LintProfile:
    return registry.resolve(profile_id, language=language)
