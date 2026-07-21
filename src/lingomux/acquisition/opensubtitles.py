from __future__ import annotations

from fractions import Fraction
from urllib.parse import urlencode

from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from lingomux.acquisition.http import HttpTransport, ProviderHttpClient
from lingomux.acquisition.models import FrameRate
from lingomux.acquisition.network import ProviderNetworkPolicy
from lingomux.acquisition.provider import (
    AcquisitionProviderCapabilities,
    AcquisitionProviderIdentity,
    ProviderAttribution,
    SubtitleCandidate,
    SubtitleSearchRequest,
    SubtitleSearchResult,
)
from lingomux.errors import ExternalToolError
from lingomux.subtitles import SubtitleSubtype

OPENSUBTITLES_API_BASE = "https://api.opensubtitles.com/api/v1"
OPENSUBTITLES_HOSTS = frozenset({"api.opensubtitles.com", "vip-api.opensubtitles.com"})
OPENSUBTITLES_TERMS_URL = "https://opensubtitles.stoplight.io/docs/opensubtitles-api"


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
        return AcquisitionProviderIdentity(
            provider_id="opensubtitles",
            display_name="OpenSubtitles.com",
            terms_url=OPENSUBTITLES_TERMS_URL,
            attribution=ProviderAttribution(
                text="Subtitle metadata and files from OpenSubtitles.com",
                url="https://www.opensubtitles.com/",
            ),
            capabilities=AcquisitionProviderCapabilities(provider_id="opensubtitles"),
        )

    def search(self, request: SubtitleSearchRequest) -> SubtitleSearchResult:
        query = _search_query(request)
        url = f"{self._api_base}/subtitles?{urlencode(sorted(query.items()))}"
        payload = self._client.request_json("GET", url, headers=self._headers())
        parsed = parse_opensubtitles_search(
            payload,
            maximum_candidates=request.limits.max_candidates,
        )
        return SubtitleSearchResult(provider=self.identity, candidates=parsed.candidates)

    def _headers(self) -> dict[str, str]:
        return {
            "Accept": "application/json",
            "Api-Key": self._api_key.get_secret_value(),
            "User-Agent": self._policy.user_agent.replace("/", " v", 1),
        }


def _search_query(request: SubtitleSearchRequest) -> dict[str, str]:
    media = request.media
    query = {
        "languages": request.language.split("-", maxsplit=1)[0],
        "query": media.title,
    }
    if media.year is not None:
        query["year"] = str(media.year)
    if media.season is not None:
        query["season_number"] = str(media.season)
    if media.episode is not None:
        query["episode_number"] = str(media.episode)
    imdb_id = next(
        (item.value for item in media.evidence if item.field.casefold() in {"imdb", "imdb-id"}),
        None,
    )
    if imdb_id is not None:
        query["imdb_id"] = imdb_id.removeprefix("tt")
    return query


class OpenSubtitlesFile(BaseModel):
    model_config = ConfigDict(extra="ignore")

    file_id: int = Field(gt=0)
    file_name: str = Field(min_length=1, max_length=255)


class OpenSubtitlesAttributes(BaseModel):
    model_config = ConfigDict(extra="ignore")

    language: str = Field(min_length=2, max_length=100)
    release: str | None = Field(default=None, max_length=500)
    format: str | None = Field(default=None, max_length=32)
    fps: float | None = Field(default=None, gt=0, le=1_000, allow_inf_nan=False)
    hearing_impaired: bool = False
    foreign_parts_only: bool = False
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
