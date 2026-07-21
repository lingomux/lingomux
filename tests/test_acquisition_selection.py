import pytest

from lingomux.acquisition.provider import SubtitleCandidate
from lingomux.acquisition.ranking import (
    CandidateScoreReason,
    RankedSubtitleCandidate,
    SubtitleCandidateRanking,
)
from lingomux.acquisition.selection import select_download_candidate
from lingomux.errors import InvalidInputError


def ranked(candidate_id: str, *, tied: bool) -> RankedSubtitleCandidate:
    return RankedSubtitleCandidate(
        candidate=SubtitleCandidate(
            provider_id="fixture",
            candidate_id=candidate_id,
            language="fa",
        ),
        score=10,
        rank=1,
        tied_for_best=tied,
        reasons=[CandidateScoreReason(code="language", points=10, message="Language match")],
    )


def test_selection_uses_unique_best_candidate() -> None:
    ranking = SubtitleCandidateRanking(ranked=[ranked("first", tied=False)])

    assert select_download_candidate(ranking).candidate_id == "first"


def test_selection_requires_id_for_best_tie() -> None:
    ranking = SubtitleCandidateRanking(
        ranked=[ranked("first", tied=True), ranked("second", tied=True)]
    )

    with pytest.raises(InvalidInputError, match="tied"):
        select_download_candidate(ranking)

    assert select_download_candidate(ranking, candidate_id="second").candidate_id == "second"


def test_selection_can_resolve_a_best_tie_automatically() -> None:
    ranking = SubtitleCandidateRanking(
        ranked=[ranked("first", tied=True), ranked("second", tied=True)]
    )

    assert select_download_candidate(ranking, allow_tied_best=True).candidate_id == "first"


def test_selection_rejects_unknown_candidate_id() -> None:
    ranking = SubtitleCandidateRanking(ranked=[ranked("first", tied=False)])

    with pytest.raises(InvalidInputError, match="was not found"):
        select_download_candidate(ranking, candidate_id="missing")


def test_selection_rejects_empty_search_results() -> None:
    with pytest.raises(InvalidInputError, match="no candidates"):
        select_download_candidate(SubtitleCandidateRanking())
