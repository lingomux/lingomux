from __future__ import annotations

import re
from pathlib import Path

from lingomux.acquisition.fingerprint import (
    OPENSUBTITLES_MINIMUM_BYTES,
    opensubtitles_movie_hash,
)
from lingomux.acquisition.models import MediaIdentity, MediaIdentityEvidence
from lingomux.errors import InvalidInputError

EPISODE_TOKENS = (
    re.compile(r"(?i)(?:^|[ ._-])S(?P<season>\d{1,2})E(?P<episode>\d{1,3})(?:$|[ ._-])"),
    re.compile(r"(?i)(?:^|[ ._-])(?P<season>\d{1,2})x(?P<episode>\d{1,3})(?:$|[ ._-])"),
    re.compile(
        r"(?i)(?:^|[ ._-])Season[ ._-]*(?P<season>\d{1,2})"
        r"[ ._-]*(?:Episode|Ep|E)[ ._-]*(?P<episode>\d{1,3})(?:$|[ ._-])"
    ),
)
YEAR_TOKEN = re.compile(r"(?:^|[ ._(\[])(?P<year>18[789]\d|19\d{2}|20\d{2}|21\d{2})(?:$|[ ._)\]])")
TITLE_SEPARATOR = re.compile(r"[._]+")
SPACE_RUN = re.compile(r"\s+")


def media_identity_from_path(
    path: Path,
    *,
    title: str | None = None,
    year: int | None = None,
    season: int | None = None,
    episode: int | None = None,
    include_fingerprint: bool = False,
) -> MediaIdentity:
    stem = path.stem.strip()
    episode_match = _find_episode_token(stem)
    year_match = YEAR_TOKEN.search(stem)
    inferred_year = int(year_match.group("year")) if year_match is not None else None
    inferred_season = int(episode_match.group("season")) if episode_match is not None else None
    inferred_episode = int(episode_match.group("episode")) if episode_match is not None else None
    inferred_title = _title_prefix(stem, episode_match, year_match)
    selected_title = title.strip() if title is not None else inferred_title
    evidence = [
        MediaIdentityEvidence(
            field="title",
            value=selected_title,
            source="command option" if title is not None else "filename",
            confidence=1.0 if title is not None else 0.7,
        )
    ]
    selected_values = {
        "year": year if year is not None else inferred_year,
        "season": season if season is not None else inferred_season,
        "episode": episode if episode is not None else inferred_episode,
    }
    explicit_values = {"year": year, "season": season, "episode": episode}
    for field, value in selected_values.items():
        if value is not None:
            evidence.append(
                MediaIdentityEvidence(
                    field=field,
                    value=str(value),
                    source="command option" if explicit_values[field] is not None else "filename",
                    confidence=1.0 if explicit_values[field] is not None else 0.9,
                )
            )
    file_size_bytes: int | None = None
    hashes = ()
    if include_fingerprint and path.is_file():
        try:
            file_size_bytes = path.stat().st_size
        except OSError as error:
            raise InvalidInputError(f"Cannot read media file metadata: {path}") from error
        if file_size_bytes >= OPENSUBTITLES_MINIMUM_BYTES:
            hashes = (opensubtitles_movie_hash(path),)
    return MediaIdentity(
        title=selected_title,
        year=selected_values["year"],
        season=selected_values["season"],
        episode=selected_values["episode"],
        file_size_bytes=file_size_bytes or None,
        hashes=hashes,
        evidence=evidence,
    )


def _find_episode_token(stem: str) -> re.Match[str] | None:
    matches = (pattern.search(stem) for pattern in EPISODE_TOKENS)
    return min(
        (match for match in matches if match is not None),
        key=lambda item: item.start(),
        default=None,
    )


def media_identity_from_name(
    title: str,
    *,
    year: int | None = None,
    season: int | None = None,
    episode: int | None = None,
) -> MediaIdentity:
    selected_title = title.strip()
    evidence = [
        MediaIdentityEvidence(
            field="title",
            value=selected_title,
            source="command option",
            confidence=1.0,
        )
    ]
    values = {"year": year, "season": season, "episode": episode}
    for field, value in values.items():
        if value is not None:
            evidence.append(
                MediaIdentityEvidence(
                    field=field,
                    value=str(value),
                    source="command option",
                    confidence=1.0,
                )
            )
    return MediaIdentity(
        title=selected_title,
        year=year,
        season=season,
        episode=episode,
        evidence=evidence,
    )


def _title_prefix(
    stem: str,
    episode_match: re.Match[str] | None,
    year_match: re.Match[str] | None,
) -> str:
    positions = [match.start() for match in (episode_match, year_match) if match is not None]
    prefix = stem[: min(positions)] if positions else stem
    normalized = TITLE_SEPARATOR.sub(" ", prefix).replace("-", " ")
    normalized = SPACE_RUN.sub(" ", normalized).strip(" ()[]")
    return normalized or stem
