import pytest
from pydantic import ValidationError

from lingomux.acquisition.models import FrameRate, MediaIdentity, MediaIdentityEvidence
from lingomux.acquisition.provider import (
    AcquisitionProviderCapabilities,
    AcquisitionProviderIdentity,
    ProviderAttribution,
    SubtitleCandidate,
    SubtitleSearchRequest,
    SubtitleSearchResult,
)
from lingomux.acquisition.ranking import (
    rank_subtitle_candidates,
    unique_best_candidate,
)
from lingomux.errors import InvalidInputError
from lingomux.subtitles.subtype import SubtitleSubtype


def provider_identity(
    provider_id: str = "fixture-api",
    *,
    display_name: str = "Fixture Provider",
    terms_url: str = "https://example.com/terms",
) -> AcquisitionProviderIdentity:
    return AcquisitionProviderIdentity(
        provider_id=provider_id,
        display_name=display_name,
        terms_url=terms_url,
        attribution=ProviderAttribution(text=f"Attribution for {display_name}"),
        capabilities=AcquisitionProviderCapabilities(provider_id=provider_id),
    )


def candidate(
    candidate_id: str,
    *,
    provider_id: str = "fixture-api",
    language: str = "en",
    subtype: SubtitleSubtype = SubtitleSubtype.FULL_DIALOGUE,
    release_name: str = "Example.Show.S02E04.2024.Director.Cut.ExampleGroup",
    duration_us: int = 2_700_000_000,
    frame_rate: FrameRate | None = None,
) -> SubtitleCandidate:
    return SubtitleCandidate(
        provider_id=provider_id,
        candidate_id=candidate_id,
        language=language,
        subtype=subtype,
        release_name=release_name,
        duration_us=duration_us,
        frame_rate=frame_rate or FrameRate(numerator=24_000, denominator=1_001),
    )


def request() -> SubtitleSearchRequest:
    return SubtitleSearchRequest(
        media=MediaIdentity(
            title="Example Show",
            year=2024,
            season=2,
            episode=4,
            duration_us=2_700_000_000,
            release_group="ExampleGroup",
            frame_rate=FrameRate(numerator=24_000, denominator=1_001),
            edition="Director Cut",
        ),
        language="en",
        subtype=SubtitleSubtype.FULL_DIALOGUE,
    )


def search_result(
    candidates: list[SubtitleCandidate],
    *,
    identity: AcquisitionProviderIdentity | None = None,
) -> SubtitleSearchResult:
    return SubtitleSearchResult(
        provider=identity or provider_identity(),
        candidates=candidates,
    )


def test_ranking_scores_and_explains_matching_evidence() -> None:
    exact = candidate("exact")
    mismatch = candidate(
        "mismatch",
        language="fr",
        subtype=SubtitleSubtype.SDH,
        release_name="Different.Show.S02E40.2023.Theatrical.OtherGroup",
        duration_us=3_300_000_000,
        frame_rate=FrameRate(numerator=25, denominator=1),
    )

    ranking = rank_subtitle_candidates(request(), [search_result([mismatch, exact])])

    assert [item.candidate.candidate_id for item in ranking.ranked] == ["exact", "mismatch"]
    exact_reasons = {reason.code: reason.points for reason in ranking.ranked[0].reasons}
    mismatch_reasons = {reason.code: reason.points for reason in ranking.ranked[1].reasons}
    assert exact_reasons["title-exact"] == 60
    assert exact_reasons["episode-exact"] == 50
    assert exact_reasons["edition-exact"] == 25
    assert exact_reasons["release-group-exact"] == 25
    assert exact_reasons["duration-exact"] == 35
    assert exact_reasons["frame-rate-exact"] == 25
    assert mismatch_reasons["language-mismatch"] == -500
    assert mismatch_reasons["episode-mismatch"] == -100
    assert mismatch_reasons["edition-mismatch"] == -30
    assert mismatch_reasons["release-group-mismatch"] == -15
    assert mismatch_reasons["duration-mismatch"] == -60
    assert mismatch_reasons["frame-rate-mismatch"] == -40
    assert all(
        item.score == sum(reason.points for reason in item.reasons) for item in ranking.ranked
    )


def test_ranking_prioritizes_provider_hash_match() -> None:
    hash_match = candidate("hash", release_name="Different.Release")
    hash_match = hash_match.model_copy(update={"media_hash_match": True})
    name_match = candidate("name")

    ranking = rank_subtitle_candidates(request(), [search_result([name_match, hash_match])])

    assert ranking.ranked[0].candidate.candidate_id == "hash"
    reason = next(item for item in ranking.ranked[0].reasons if item.code == "media-hash-match")
    assert reason.points == 300


def test_hash_match_does_not_override_requested_language() -> None:
    wrong_language = candidate("hash", language="fr")
    wrong_language = wrong_language.model_copy(update={"media_hash_match": True})
    requested_language = candidate("requested", release_name="Different.Release")

    ranking = rank_subtitle_candidates(
        request(),
        [search_result([wrong_language, requested_language])],
    )

    assert ranking.ranked[0].candidate.candidate_id == "requested"


def test_ranking_preserves_best_ties_and_is_input_order_independent() -> None:
    first = candidate("a")
    second = candidate("b")

    forward = rank_subtitle_candidates(request(), [search_result([second, first])])
    reverse = rank_subtitle_candidates(request(), [search_result([first, second])])

    assert [item.candidate.candidate_id for item in forward.ranked] == ["a", "b"]
    assert [item.candidate.candidate_id for item in reverse.ranked] == ["a", "b"]
    assert [item.rank for item in forward.ranked] == [1, 1]
    assert all(item.tied_for_best for item in forward.best)
    assert unique_best_candidate(forward) is None


def test_unique_best_candidate_returns_only_an_untied_winner() -> None:
    exact = candidate("exact")
    wrong_episode = candidate(
        "wrong",
        release_name="Example.Show.S02E20.2024.Director.Cut.ExampleGroup",
    )

    ranking = rank_subtitle_candidates(request(), [search_result([wrong_episode, exact])])

    selected = unique_best_candidate(ranking)
    assert selected is not None
    assert selected.candidate_id == "exact"
    assert ranking.ranked[1].rank == 2


def test_title_tokens_do_not_match_substrings() -> None:
    title_request = SubtitleSearchRequest(
        media=MediaIdentity(title="It"),
        language="en",
    )
    item = candidate("substring", release_name="Subtitle.2024")

    ranking = rank_subtitle_candidates(title_request, [search_result([item])])

    reason_codes = {reason.code for reason in ranking.ranked[0].reasons}
    assert "title-mismatch" in reason_codes
    assert "title-exact" not in reason_codes


def test_episode_comparison_does_not_confuse_prefixes() -> None:
    close = candidate("close", release_name="Example.Show.S02E40.2024")

    ranking = rank_subtitle_candidates(request(), [search_result([close])])

    episode_reason = next(
        reason for reason in ranking.ranked[0].reasons if reason.code.startswith("episode-")
    )
    assert episode_reason.code == "episode-mismatch"


def test_episode_and_edition_can_come_from_identity_evidence() -> None:
    evidence_request = SubtitleSearchRequest(
        media=MediaIdentity(
            title="Example Show",
            evidence=[
                MediaIdentityEvidence(
                    field="episode",
                    value="S03E07",
                    source="file name",
                ),
                MediaIdentityEvidence(
                    field="edition",
                    value="Extended Cut",
                    source="folder name",
                ),
            ],
        ),
        language="en",
    )
    item = candidate(
        "evidence",
        release_name="Example.Show.S03E07.Extended.Cut",
    )

    ranking = rank_subtitle_candidates(evidence_request, [search_result([item])])

    reasons = {reason.code for reason in ranking.ranked[0].reasons}
    assert "episode-exact" in reasons
    assert "edition-exact" in reasons


def test_ranking_rejects_candidate_provider_identity_conflicts() -> None:
    conflicting = candidate("conflict", provider_id="other-api")
    forged = SubtitleSearchResult.model_construct(
        provider=provider_identity("fixture-api"),
        candidates=(conflicting,),
    )

    with pytest.raises(InvalidInputError, match="conflicts with provider"):
        rank_subtitle_candidates(request(), [forged])


def test_ranking_rejects_conflicting_provider_records() -> None:
    first = search_result(
        [candidate("first")],
        identity=provider_identity(display_name="First Name"),
    )
    second = search_result(
        [],
        identity=provider_identity(
            display_name="Second Name",
            terms_url="https://example.com/changed-terms",
        ),
    )

    with pytest.raises(InvalidInputError, match="Provider identity conflicts"):
        rank_subtitle_candidates(request(), [first, second])


def test_ranking_rejects_duplicate_candidate_identity_across_results() -> None:
    first = search_result([candidate("duplicate")])
    second = search_result([candidate("duplicate")])

    with pytest.raises(InvalidInputError, match="duplicated"):
        rank_subtitle_candidates(request(), [first, second])


def test_empty_and_ranked_results_are_immutable() -> None:
    empty = rank_subtitle_candidates(request(), [])
    ranked = rank_subtitle_candidates(request(), [search_result([candidate("one")])])

    assert isinstance(empty.ranked, tuple)
    assert empty.best == ()
    assert empty.best_score is None
    assert unique_best_candidate(empty) is None
    assert isinstance(ranked.ranked, tuple)
    assert isinstance(ranked.ranked[0].reasons, tuple)
    with pytest.raises(ValidationError):
        ranked.__setattr__("ranked", ())
    with pytest.raises(ValidationError):
        ranked.ranked[0].__setattr__("score", 0)
