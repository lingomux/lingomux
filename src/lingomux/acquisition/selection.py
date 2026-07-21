from __future__ import annotations

from lingomux.acquisition.provider import SubtitleCandidate
from lingomux.acquisition.ranking import SubtitleCandidateRanking, unique_best_candidate
from lingomux.errors import InvalidInputError


def select_download_candidate(
    ranking: SubtitleCandidateRanking,
    *,
    candidate_id: str | None = None,
    allow_tied_best: bool = False,
) -> SubtitleCandidate:
    if candidate_id is not None:
        matches = [
            item.candidate for item in ranking.ranked if item.candidate.candidate_id == candidate_id
        ]
        if not matches:
            raise InvalidInputError(f"Candidate was not found in search results: {candidate_id}")
        return matches[0]
    selected = unique_best_candidate(ranking)
    if selected is not None:
        return selected
    if not ranking.ranked:
        raise InvalidInputError("Subtitle search returned no candidates")
    if allow_tied_best:
        return ranking.ranked[0].candidate
    raise InvalidInputError("Best subtitle match is tied; pass --candidate-id")
