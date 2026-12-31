from __future__ import annotations

import os
import re
from collections.abc import Mapping
from fractions import Fraction
from urllib.parse import urlencode

from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from lingomux.acquisition.http import HttpTransport, ProviderHttpClient
from lingomux.acquisition.models import FrameRate
from lingomux.acquisition.network import ProviderNetworkPolicy
from lingomux.acquisition.provider import (
    AcquisitionCachePolicy,
    AcquisitionProviderCapabilities,
    AcquisitionProviderIdentity,
    AcquisitionQuotaPolicy,
    AcquisitionRequestLimits,
    AcquisitionRetryPolicy,
    ProviderAttribution,
    SubtitleCandidate,
    SubtitleDownloadResult,
    SubtitleSearchRequest,
    SubtitleSearchResult,
)
from lingomux.errors import ExternalToolError
from lingomux.subtitles import SubtitleSubtype

OPENSUBTITLES_API_BASE = "https://api.opensubtitles.com/api/v1"
OPENSUBTITLES_HOSTS = frozenset(
    {
        "api.opensubtitles.com",
        "dl.opensubtitles.com",
        "vip-api.opensubtitles.com",
        "www.opensubtitles.com",
    }
)
OPENSUBTITLES_TERMS_URL = "https://opensubtitles.stoplight.io/docs/opensubtitles-api"
OPENSUBTITLES_API_KEY_ENV = "OPENSUBTITLES_API_KEY"
MEDIA_TYPE_PATTERN = re.compile(r"^[a-z0-9][a-z0-9!#$&^_.+-]*/[a-z0-9][a-z0-9!#$&^_.+-]*$")


class OpenSubtitlesProvider:
    def __init__(
        self,
        *,
        api_key: SecretStr,
        policy: ProviderNetworkPolicy,
        transport: HttpTransport | None = None,
        api_base: str = OPENSUBTITLES_API_BASE,
    ) -> None:
        secret = api_key.get_secret_value().strip()
        if not secret:
            raise ExternalToolError("OpenSubtitles API key cannot be empty")
        self._api_key = SecretStr(secret)
        self._policy = policy
        self._api_base = api_base.rstrip("/")
        self._client = ProviderHttpClient(
            provider_name="OpenSubtitles",
            policy=policy,
            allowed_hosts=OPENSUBTITLES_HOSTS,
            secret=secret,
            transport=transport,
        )

    @property
    def identity(self) -> AcquisitionProviderIdentity:
        return opensubtitles_identity()

    def search(self, request: SubtitleSearchRequest) -> SubtitleSearchResult:
        parsed: OpenSubtitlesParseReport | None = None
        for query in _search_queries(request):
            url = f"{self._api_base}/subtitles?{urlencode(sorted(query.items()))}"
            payload = self._client.request_json("GET", url, headers=self._headers())
            parsed = parse_opensubtitles_search(
                payload,
                maximum_candidates=request.limits.max_candidates,
            )
            if parsed.candidates:
                break
        assert parsed is not None
        return SubtitleSearchResult(provider=self.identity, candidates=parsed.candidates)

    def download(
        self,
        candidate: SubtitleCandidate,
        *,
        limits: AcquisitionRequestLimits,
    ) -> SubtitleDownloadResult:
        file_id = _candidate_file_id(candidate)
        payload = self._client.request_json(
            "POST",
            f"{self._api_base}/download",
            headers={**self._headers(), "Content-Type": "application/json"},
            body={"file_id": file_id},
        )
        response = _parse_download_link(payload)
        downloaded = self._client.request_bytes("GET", response.link, headers=self._headers())
        if len(downloaded.content) > limits.max_download_bytes:
            raise ExternalToolError(
                f"OpenSubtitles download exceeds {limits.max_download_bytes} bytes"
            )
        file_name = response.file_name or candidate.file_name or f"subtitle-{file_id}.srt"
        try:
            return SubtitleDownloadResult(
                provider_id=self.identity.provider_id,
                candidate_id=candidate.candidate_id,
                file_name=file_name,
                media_type=_download_media_type(downloaded.headers, file_name),
                content=downloaded.content,
                attribution=self.identity.attribution,
                terms_url=self.identity.terms_url,
            )
        except ValidationError as error:
            raise ExternalToolError("OpenSubtitles returned invalid download data") from error

    def _headers(self) -> dict[str, str]:
        return {
            "Accept": "application/json",
            "Api-Key": self._api_key.get_secret_value(),
            "User-Agent": self._policy.user_agent.replace("/", " v", 1),
        }


def opensubtitles_from_environment(
    *,
    policy: ProviderNetworkPolicy,
    environment: Mapping[str, str] | None = None,
    transport: HttpTransport | None = None,
) -> OpenSubtitlesProvider:
    values = os.environ if environment is None else environment
    api_key = values.get(OPENSUBTITLES_API_KEY_ENV, "").strip()
    if not api_key:
        raise ExternalToolError(f"Set {OPENSUBTITLES_API_KEY_ENV} before using OpenSubtitles")
    return OpenSubtitlesProvider(
        api_key=SecretStr(api_key),
        policy=policy,
        transport=transport,
    )


def opensubtitles_identity() -> AcquisitionProviderIdentity:
    return AcquisitionProviderIdentity(
        provider_id="opensubtitles",
        display_name="OpenSubtitles.com",
        terms_url=OPENSUBTITLES_TERMS_URL,
        attribution=ProviderAttribution(
            text="Subtitle metadata and files from OpenSubtitles.com",
            url="https://www.opensubtitles.com/",
        ),
        capabilities=AcquisitionProviderCapabilities(
            provider_id="opensubtitles",
            cache_policy=AcquisitionCachePolicy(
                search_ttl_seconds=300,
                download_ttl_seconds=0,
            ),
            quota_policy=AcquisitionQuotaPolicy(accounting="provider-managed"),
            retry_policy=AcquisitionRetryPolicy(
                max_attempts=3,
                initial_delay_seconds=1,
                maximum_delay_seconds=8,
            ),
        ),
    )


def _search_queries(request: SubtitleSearchRequest) -> tuple[dict[str, str], ...]:
    media = request.media
    name_query = {
        "languages": request.language.split("-", maxsplit=1)[0],
        "query": media.title,
    }
    if media.year is not None:
        name_query["year"] = str(media.year)
    if media.season is not None:
        name_query["season_number"] = str(media.season)
    if media.episode is not None:
        name_query["episode_number"] = str(media.episode)
    imdb_id = next(
        (item.value for item in media.evidence if item.field.casefold() in {"imdb", "imdb-id"}),
        None,
    )
    if imdb_id is not None:
        name_query["imdb_id"] = imdb_id.removeprefix("tt")
    movie_hash = next(
        (item.digest for item in media.hashes if item.algorithm == "opensubtitles"),
        None,
    )
    if movie_hash is None or media.file_size_bytes is None:
        return (name_query,)
    hash_query = {
        "languages": request.language.split("-", maxsplit=1)[0],
        "moviebytesize": str(media.file_size_bytes),
        "moviehash": movie_hash,
    }
    return hash_query, name_query


class OpenSubtitlesFile(BaseModel):
    model_config = ConfigDict(extra="ignore")

    file_id: int = Field(gt=0)
    file_name: str = Field(min_length=1, max_length=255)


class OpenSubtitlesDownloadLink(BaseModel):
    model_config = ConfigDict(extra="ignore")

    link: str = Field(min_length=1, max_length=2_048)
    file_name: str | None = Field(default=None, min_length=1, max_length=255)


class OpenSubtitlesAttributes(BaseModel):
    model_config = ConfigDict(extra="ignore")

    language: str = Field(min_length=2, max_length=100)
    release: str | None = Field(default=None, max_length=500)
    format: str | None = Field(default=None, max_length=32)
    fps: float | None = Field(default=None, gt=0, le=1_000, allow_inf_nan=False)
    hearing_impaired: bool = False
    foreign_parts_only: bool = False
    moviehash_match: bool = False
    files: tuple[OpenSubtitlesFile, ...]


class OpenSubtitlesItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str | int
    attributes: OpenSubtitlesAttributes


class OpenSubtitlesSearchPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    data: tuple[OpenSubtitlesItem, ...]
    total_count: int | None = Field(default=None, ge=0)
    total_pages: int | None = Field(default=None, ge=0)


class OpenSubtitlesParseReport(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    candidates: tuple[SubtitleCandidate, ...]
    rejected_file_count: int = Field(ge=0)
    total_count: int | None
    total_pages: int | None


def parse_opensubtitles_search(
    payload: object,
    *,
    maximum_candidates: int,
) -> OpenSubtitlesParseReport:
    try:
        parsed = OpenSubtitlesSearchPayload.model_validate(payload)
    except ValidationError as error:
        raise ExternalToolError("OpenSubtitles returned invalid search data") from error
    candidates: list[SubtitleCandidate] = []
    rejected = 0
    for item in parsed.data:
        for file in item.attributes.files:
            if len(candidates) >= maximum_candidates:
                break
            try:
                candidates.append(
                    SubtitleCandidate(
                        provider_id="opensubtitles",
                        candidate_id=f"file:{file.file_id}",
                        language=item.attributes.language,
                        subtype=_subtype(item.attributes),
                        release_name=item.attributes.release,
                        file_name=file.file_name,
                        format=item.attributes.format,
                        frame_rate=_frame_rate(item.attributes.fps),
                        media_hash_match=item.attributes.moviehash_match,
                    )
                )
            except ValidationError:
                rejected += 1
        if len(candidates) >= maximum_candidates:
            break
    return OpenSubtitlesParseReport(
        candidates=tuple(candidates),
        rejected_file_count=rejected,
        total_count=parsed.total_count,
        total_pages=parsed.total_pages,
    )


def _subtype(attributes: OpenSubtitlesAttributes) -> SubtitleSubtype:
    if attributes.foreign_parts_only:
        return SubtitleSubtype.FORCED
    if attributes.hearing_impaired:
        return SubtitleSubtype.SDH
    return SubtitleSubtype.FULL_DIALOGUE


def _frame_rate(value: float | None) -> FrameRate | None:
    if value is None:
        return None
    fraction = Fraction(str(value)).limit_denominator(100_000)
    return FrameRate(numerator=fraction.numerator, denominator=fraction.denominator)


def _candidate_file_id(candidate: SubtitleCandidate) -> int:
    if candidate.provider_id != "opensubtitles" or not candidate.candidate_id.startswith("file:"):
        raise ExternalToolError("OpenSubtitles candidate identity is invalid")
    try:
        file_id = int(candidate.candidate_id.removeprefix("file:"))
    except ValueError as error:
        raise ExternalToolError("OpenSubtitles file ID is invalid") from error
    if file_id <= 0:
        raise ExternalToolError("OpenSubtitles file ID is invalid")
    return file_id


def _parse_download_link(payload: object) -> OpenSubtitlesDownloadLink:
    try:
        return OpenSubtitlesDownloadLink.model_validate(payload)
    except ValidationError as error:
        raise ExternalToolError("OpenSubtitles returned invalid download data") from error


def _download_media_type(headers: Mapping[str, str], file_name: str) -> str:
    content_type = next(
        (value for key, value in headers.items() if key.casefold() == "content-type"),
        None,
    )
    if content_type is not None:
        normalized_type = content_type.partition(";")[0].strip().casefold()
        if MEDIA_TYPE_PATTERN.fullmatch(normalized_type) is not None:
            return normalized_type
    extension = file_name.rpartition(".")[2].casefold()
    return {
        "ass": "text/x-ssa",
        "srt": "application/x-subrip",
        "ssa": "text/x-ssa",
        "vtt": "text/vtt",
        "zip": "application/zip",
    }.get(extension, "application/octet-stream")
