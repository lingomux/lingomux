from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Sequence
from typing import Annotated, TypeVar

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_serializer, model_validator

from lingomux.acquisition.provider import (
    SubtitleCandidate,
    SubtitleSearchRequest,
    SubtitleSearchResult,
)
from lingomux.errors import InvalidInputError
from lingomux.languages import languages_match
from lingomux.subtitles.subtype import SubtitleSubtype

SequenceItem = TypeVar("SequenceItem")
Value = TypeVar("Value")
WORD = re.compile(r"[^\W_]+", flags=re.UNICODE)
YEAR = re.compile(r"\b(?:18|19|20)\d{2}\b")
SEASON_EPISODE = (
    re.compile(r"\bs0*(\d{1,3})e0*(\d{1,4})\b", flags=re.IGNORECASE),
    re.compile(r"\b0*(\d{1,3})x0*(\d{1,4})\b", flags=re.IGNORECASE),
)
EDITION_WORDS = frozenset(
    {"criterion", "cut", "director", "extended", "remastered", "theatrical", "unrated"}
)


def _freeze_sequence(value: Sequence[SequenceItem]) -> Sequence[SequenceItem]:
    return tuple(value)


class CandidateScoreReason(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    code: str = Field(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9-]*$")
    points: int
    message: str = Field(min_length=1, max_length=500)


ImmutableScoreReasons = Annotated[Sequence[CandidateScoreReason], AfterValidator(_freeze_sequence)]


class RankedSubtitleCandidate(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    candidate: SubtitleCandidate
    score: int
    rank: int = Field(gt=0)
    tied_for_best: bool
    reasons: ImmutableScoreReasons = Field(default_factory=tuple, validate_default=True)

    @model_validator(mode="after")
    def validate_score(self) -> RankedSubtitleCandidate:
        if self.score != sum(reason.points for reason in self.reasons):
            raise ValueError("ranked candidate score must equal its reason points")
        if self.tied_for_best and self.rank != 1:
            raise ValueError("only a first-place candidate can be tied for best")
        return self

    @field_serializer("reasons")
    def serialize_reasons(
        self,
        value: Sequence[CandidateScoreReason],
    ) -> list[CandidateScoreReason]:
        return list(value)


ImmutableRankedCandidates = Annotated[
    Sequence[RankedSubtitleCandidate], AfterValidator(_freeze_sequence)
]


class SubtitleCandidateRanking(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    ranked: ImmutableRankedCandidates = Field(default_factory=tuple, validate_default=True)

    @model_validator(mode="after")
    def validate_order(self) -> SubtitleCandidateRanking:
        expected_order = sorted(
            self.ranked,
            key=lambda item: (
                -item.score,
                item.candidate.provider_id,
                item.candidate.candidate_id,
            ),
        )
        if list(self.ranked) != expected_order:
            raise ValueError("ranked candidates must use deterministic score order")
        if not self.ranked:
            return self
        best_score = self.ranked[0].score
        best_count = sum(item.score == best_score for item in self.ranked)
        prior_score: int | None = None
        expected_rank = 0
        for position, item in enumerate(self.ranked, start=1):
            if item.score != prior_score:
                expected_rank = position
                prior_score = item.score
            if item.rank != expected_rank:
                raise ValueError("ranked candidate rank does not match its score position")
            expected_tie = item.rank == 1 and best_count > 1
            if item.tied_for_best != expected_tie:
                raise ValueError("ranked candidate tie marker does not match the best score")
        return self

    @field_serializer("ranked")
    def serialize_ranked(
        self,
        value: Sequence[RankedSubtitleCandidate],
    ) -> list[RankedSubtitleCandidate]:
        return list(value)

    @property
    def best(self) -> tuple[RankedSubtitleCandidate, ...]:
        return tuple(item for item in self.ranked if item.rank == 1)

    @property
    def best_score(self) -> int | None:
        return self.ranked[0].score if self.ranked else None


def rank_subtitle_candidates(
    request: SubtitleSearchRequest,
    results: Sequence[SubtitleSearchResult],
) -> SubtitleCandidateRanking:
    candidates = _validated_candidates(results)
    scored = [(candidate, _candidate_reasons(request, candidate)) for candidate in candidates]
    ordered = sorted(
        scored,
        key=lambda item: (
            -sum(reason.points for reason in item[1]),
            item[0].provider_id,
            item[0].candidate_id,
        ),
    )
    if not ordered:
        return SubtitleCandidateRanking()

    best_score = sum(reason.points for reason in ordered[0][1])
    best_count = sum(
        sum(reason.points for reason in reasons) == best_score for _, reasons in ordered
    )
    ranked: list[RankedSubtitleCandidate] = []
    prior_score: int | None = None
    rank = 0
    for position, (candidate, reasons) in enumerate(ordered, start=1):
        score = sum(reason.points for reason in reasons)
        if score != prior_score:
            rank = position
            prior_score = score
        ranked.append(
            RankedSubtitleCandidate(
                candidate=candidate,
                score=score,
                rank=rank,
                tied_for_best=rank == 1 and best_count > 1,
                reasons=reasons,
            )
        )
    return SubtitleCandidateRanking(ranked=ranked)


def unique_best_candidate(ranking: SubtitleCandidateRanking) -> SubtitleCandidate | None:
    best = ranking.best
    return best[0].candidate if len(best) == 1 else None


def _validated_candidates(
    results: Sequence[SubtitleSearchResult],
) -> tuple[SubtitleCandidate, ...]:
    provider_identities: dict[str, object] = {}
    candidate_keys: set[tuple[str, str]] = set()
    candidates: list[SubtitleCandidate] = []
    for result in results:
        provider_id = result.provider.provider_id
        identity_document = result.provider.model_dump(mode="json")
        existing = provider_identities.get(provider_id)
        if existing is not None and existing != identity_document:
            raise InvalidInputError(f"Provider identity conflicts for {provider_id}")
        provider_identities[provider_id] = identity_document
        for candidate in result.candidates:
            if candidate.provider_id != provider_id:
                raise InvalidInputError(
                    f"Candidate {candidate.candidate_id} conflicts with provider {provider_id}"
                )
            key = (candidate.provider_id, candidate.candidate_id)
            if key in candidate_keys:
                raise InvalidInputError(
                    f"Candidate identity is duplicated: "
                    f"{candidate.provider_id}/{candidate.candidate_id}"
                )
            candidate_keys.add(key)
            candidates.append(candidate)
    return tuple(candidates)


def _candidate_reasons(
    request: SubtitleSearchRequest,
    candidate: SubtitleCandidate,
) -> tuple[CandidateScoreReason, ...]:
    release_text = " ".join(
        value for value in (candidate.release_name, candidate.file_name) if value is not None
    )
    release_tokens = _tokens(release_text)
    reasons = [
        _media_hash_reason(candidate),
        _language_reason(request.language, candidate.language),
        _subtype_reason(request.subtype, candidate.subtype),
        _title_reason(request.media.title, release_tokens),
    ]
    reasons.extend(_year_and_release_reasons(request, release_text, release_tokens))
    reasons.append(_episode_reason(request, release_text))
    reasons.append(_edition_reason(request, release_tokens))
    reasons.append(_duration_reason(request, candidate))
    reasons.append(_frame_rate_reason(request, candidate))
    return tuple(reasons)


def _media_hash_reason(candidate: SubtitleCandidate) -> CandidateScoreReason:
    if candidate.media_hash_match:
        return _reason("media-hash-match", 300, "Provider reports an OpenSubtitles hash match")
    return _reason("media-hash-unavailable", 0, "Provider did not report a media hash match")


def _language_reason(expected: str, actual: str) -> CandidateScoreReason:
    if expected == actual:
        return _reason("language-exact", 100, f"Language matches {expected}")
    if languages_match(expected, actual):
        return _reason(
            "language-base-match",
            60,
            f"Language {actual} matches the requested base language {expected}",
        )
    return _reason(
        "language-mismatch",
        -500,
        f"Language {actual} does not match {expected}",
    )


def _subtype_reason(
    expected: SubtitleSubtype,
    actual: SubtitleSubtype,
) -> CandidateScoreReason:
    if actual is expected:
        return _reason("subtype-exact", 40, f"Subtype matches {expected.value}")
    if actual is SubtitleSubtype.UNKNOWN:
        return _reason("subtype-unknown", 0, "Candidate subtype is unknown")
    return _reason(
        "subtype-mismatch",
        -50,
        f"Subtype {actual.value} does not match {expected.value}",
    )


def _title_reason(title: str, release_tokens: frozenset[str]) -> CandidateScoreReason:
    title_tokens = _tokens(title)
    if not title_tokens:
        return _reason("title-unavailable", 0, "Media title has no comparable words")
    if not release_tokens:
        return _reason("title-unavailable", 0, "Candidate title evidence is unavailable")
    matched = len(title_tokens & release_tokens)
    ratio = matched / len(title_tokens)
    if ratio == 1:
        return _reason("title-exact", 60, "All media title words appear in the release")
    if ratio >= 0.5:
        return _reason("title-partial", 20, "Some media title words appear in the release")
    return _reason("title-mismatch", -60, "Release title evidence does not match the media")


def _year_and_release_reasons(
    request: SubtitleSearchRequest,
    release_text: str,
    release_tokens: frozenset[str],
) -> list[CandidateScoreReason]:
    reasons: list[CandidateScoreReason] = []
    if request.media.year is not None:
        years = {int(value) for value in YEAR.findall(release_text)}
        if request.media.year in years:
            reasons.append(_reason("year-exact", 10, f"Release year matches {request.media.year}"))
        elif years:
            reasons.append(_reason("year-mismatch", -20, "Release year does not match the media"))
        else:
            reasons.append(_reason("year-unavailable", 0, "Release year evidence is unavailable"))
    if request.media.release_group is not None:
        group_tokens = _tokens(request.media.release_group)
        if group_tokens <= release_tokens:
            reasons.append(_reason("release-group-exact", 25, "Release group matches"))
        elif release_tokens:
            reasons.append(_reason("release-group-mismatch", -15, "Release group does not match"))
        else:
            reasons.append(
                _reason("release-group-unavailable", 0, "Release group evidence is unavailable")
            )
    return reasons


def _episode_reason(
    request: SubtitleSearchRequest,
    release_text: str,
) -> CandidateScoreReason:
    expected_season, expected_episode = _expected_episode(request)
    if expected_season is None and expected_episode is None:
        return _reason("episode-not-requested", 0, "Episode matching is not applicable")
    observed = _season_episode_values(release_text)
    if not observed:
        return _reason("episode-unavailable", 0, "Episode evidence is unavailable")
    matches = any(
        (expected_season is None or season == expected_season)
        and (expected_episode is None or episode == expected_episode)
        for season, episode in observed
    )
    if matches:
        return _reason("episode-exact", 50, "Season and episode evidence matches")
    return _reason("episode-mismatch", -100, "Season or episode evidence does not match")


def _edition_reason(
    request: SubtitleSearchRequest,
    release_tokens: frozenset[str],
) -> CandidateScoreReason:
    edition = _expected_edition(request)
    if edition is None:
        return _reason("edition-not-requested", 0, "Edition matching is not applicable")
    edition_tokens = _tokens(edition)
    if edition_tokens <= release_tokens:
        return _reason("edition-exact", 25, "Edition evidence matches")
    if release_tokens & EDITION_WORDS:
        return _reason("edition-mismatch", -30, "Edition evidence does not match")
    return _reason("edition-unavailable", 0, "Edition evidence is unavailable")


def _duration_reason(
    request: SubtitleSearchRequest,
    candidate: SubtitleCandidate,
) -> CandidateScoreReason:
    expected = request.media.duration_us
    actual = candidate.duration_us
    if expected is None or actual is None:
        return _reason("duration-unavailable", 0, "Duration comparison is unavailable")
    difference = abs(expected - actual)
    ratio = difference / expected
    if difference <= 1_000_000 or ratio <= 0.001:
        return _reason(
            "duration-exact",
            35,
            "Duration differs by at most one second or 0.1 percent",
        )
    if difference <= 5_000_000 or ratio <= 0.005:
        return _reason(
            "duration-close",
            20,
            "Duration differs by at most five seconds or 0.5 percent",
        )
    if difference <= 30_000_000 or ratio <= 0.02:
        return _reason("duration-near", 0, "Duration difference is within the neutral range")
    return _reason("duration-mismatch", -60, "Duration differs by more than the allowed range")


def _frame_rate_reason(
    request: SubtitleSearchRequest,
    candidate: SubtitleCandidate,
) -> CandidateScoreReason:
    expected = request.media.frame_rate
    actual = candidate.frame_rate
    if expected is None or actual is None:
        return _reason("frame-rate-unavailable", 0, "Frame-rate comparison is unavailable")
    difference = abs(expected.frames_per_second - actual.frames_per_second)
    if math.isclose(difference, 0.0, abs_tol=0.01):
        return _reason("frame-rate-exact", 25, "Frame rate matches within 0.01 fps")
    if difference <= 0.1:
        return _reason("frame-rate-close", 10, "Frame rate matches within 0.1 fps")
    return _reason("frame-rate-mismatch", -40, "Frame rate differs by more than 0.1 fps")


def _season_episode_values(value: str) -> frozenset[tuple[int, int]]:
    matches: set[tuple[int, int]] = set()
    for pattern in SEASON_EPISODE:
        matches.update((int(season), int(episode)) for season, episode in pattern.findall(value))
    return frozenset(matches)


def _expected_episode(request: SubtitleSearchRequest) -> tuple[int | None, int | None]:
    if request.media.season is not None and request.media.episode is not None:
        return request.media.season, request.media.episode
    seasons: set[int] = set()
    episodes: set[int] = set()
    for evidence in request.media.evidence:
        field = evidence.field.casefold().replace("_", " ")
        pairs = _season_episode_values(evidence.value)
        seasons.update(season for season, _ in pairs)
        episodes.update(episode for _, episode in pairs)
        if evidence.value.isdigit():
            if field == "season":
                seasons.add(int(evidence.value))
            elif field == "episode":
                episodes.add(int(evidence.value))
    season = request.media.season if request.media.season is not None else _single_value(seasons)
    episode = (
        request.media.episode if request.media.episode is not None else _single_value(episodes)
    )
    return season, episode


def _expected_edition(request: SubtitleSearchRequest) -> str | None:
    if request.media.edition is not None:
        return request.media.edition
    editions = {
        " ".join(evidence.value.split())
        for evidence in request.media.evidence
        if evidence.field.casefold().replace("_", " ") == "edition"
    }
    return _single_value(editions)


def _single_value(values: set[Value]) -> Value | None:
    return next(iter(values)) if len(values) == 1 else None


def _tokens(value: str) -> frozenset[str]:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return frozenset(WORD.findall(normalized))


def _reason(code: str, points: int, message: str) -> CandidateScoreReason:
    return CandidateScoreReason(code=code, points=points, message=message)
