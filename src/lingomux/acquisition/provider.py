from __future__ import annotations

import math
import re
from collections.abc import Sequence
from typing import Annotated, Literal, Protocol, TypeVar, runtime_checkable
from urllib.parse import urlsplit

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    field_serializer,
    field_validator,
    model_validator,
)

from lingomux.acquisition.models import FrameRate, MediaIdentity
from lingomux.errors import InvalidInputError
from lingomux.languages import normalize_language_tag
from lingomux.subtitles.subtype import SubtitleSubtype

SequenceItem = TypeVar("SequenceItem")
CANDIDATE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,255}$")
MEDIA_TYPE = re.compile(r"^[a-z0-9][a-z0-9!#$&^_.+-]*/[a-z0-9][a-z0-9!#$&^_.+-]*$")
WINDOWS_RESERVED_NAMES = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{number}" for number in range(1, 10)}
    | {f"lpt{number}" for number in range(1, 10)}
)


def _freeze_sequence(value: Sequence[SequenceItem]) -> Sequence[SequenceItem]:
    return tuple(value)


def _normalize_provider_id(value: object) -> object:
    if not isinstance(value, str):
        return value
    return value.strip().casefold().replace("_", "-")


def _normalize_language(value: object) -> object:
    if not isinstance(value, str):
        return value
    try:
        return normalize_language_tag(value)
    except InvalidInputError as error:
        raise ValueError("invalid acquisition language tag") from error


def _normalize_subtype(value: object) -> object:
    if isinstance(value, str):
        return value.strip().casefold()
    return value


def _validate_http_url(value: str) -> str:
    normalized = value.strip()
    try:
        parsed = urlsplit(normalized)
        port = parsed.port
    except ValueError as error:
        raise ValueError("provider URL must be a valid HTTP or HTTPS URL") from error
    if (
        parsed.scheme.casefold() not in {"http", "https"}
        or parsed.hostname is None
        or parsed.username is not None
        or parsed.password is not None
        or (port is not None and not 1 <= port <= 65_535)
        or any(character.isspace() or ord(character) < 0x20 for character in normalized)
    ):
        raise ValueError("provider URL must be a valid HTTP or HTTPS URL")
    return normalized


def _plain_file_name(value: str) -> str:
    normalized = value.strip()
    stem = normalized.partition(".")[0].casefold()
    if (
        not normalized
        or normalized in {".", ".."}
        or "/" in normalized
        or "\\" in normalized
        or ":" in normalized
        or normalized.endswith((" ", "."))
        or stem in WINDOWS_RESERVED_NAMES
        or any(ord(character) < 32 or ord(character) == 127 for character in normalized)
    ):
        raise ValueError("download file name must be a safe plain file name")
    return normalized


ProviderId = Annotated[
    str,
    BeforeValidator(_normalize_provider_id),
    StringConstraints(pattern=r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$", max_length=64),
]
NormalizedLanguage = Annotated[str, BeforeValidator(_normalize_language)]
NormalizedSubtype = Annotated[SubtitleSubtype, BeforeValidator(_normalize_subtype)]
HttpUrl = Annotated[str, AfterValidator(_validate_http_url)]
ImmutableLanguages = Annotated[Sequence[NormalizedLanguage], AfterValidator(_freeze_sequence)]
ImmutableSubtypes = Annotated[Sequence[NormalizedSubtype], AfterValidator(_freeze_sequence)]


class ProviderAttribution(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    text: str = Field(min_length=1, max_length=500)
    url: HttpUrl | None = None

    @field_validator("text")
    @classmethod
    def trim_text(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("provider attribution cannot be blank")
        return normalized


class AcquisitionCachePolicy(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    key_version: str = Field(default="v1", pattern=r"^v[1-9][0-9]{0,5}$")
    search_ttl_seconds: int = Field(default=300, ge=0, le=604_800)
    download_ttl_seconds: int = Field(default=0, ge=0, le=604_800)


class AcquisitionRetryPolicy(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    max_attempts: int = Field(default=1, ge=1, le=10)
    initial_delay_seconds: float = Field(default=0, ge=0, allow_inf_nan=False)
    maximum_delay_seconds: float = Field(default=0, ge=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def validate_delay_cap(self) -> AcquisitionRetryPolicy:
        if not math.isfinite(self.initial_delay_seconds) or not math.isfinite(
            self.maximum_delay_seconds
        ):
            raise ValueError("acquisition retry delays must be finite")
        if self.maximum_delay_seconds < self.initial_delay_seconds:
            raise ValueError("acquisition retry delay cap cannot be below the initial delay")
        return self


class AcquisitionQuotaPolicy(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    accounting: Literal["provider-managed", "static", "unknown"] = "unknown"
    search_requests_per_minute: int | None = Field(default=None, gt=0)
    downloads_per_day: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def validate_static_limits(self) -> AcquisitionQuotaPolicy:
        limits = (self.search_requests_per_minute, self.downloads_per_day)
        if self.accounting == "static" and all(value is None for value in limits):
            raise ValueError("static acquisition quota policy must declare a limit")
        if self.accounting != "static" and any(value is not None for value in limits):
            raise ValueError("only static acquisition quota policy can declare fixed limits")
        return self


class AcquisitionProviderCapabilities(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    provider_id: ProviderId
    search: bool = True
    download: bool = True
    supported_languages: ImmutableLanguages = Field(default_factory=tuple, validate_default=True)
    supported_subtypes: ImmutableSubtypes = Field(default_factory=tuple, validate_default=True)
    cache_policy: AcquisitionCachePolicy = Field(default_factory=AcquisitionCachePolicy)
    retry_policy: AcquisitionRetryPolicy = Field(default_factory=AcquisitionRetryPolicy)
    quota_policy: AcquisitionQuotaPolicy = Field(default_factory=AcquisitionQuotaPolicy)

    @model_validator(mode="after")
    def reject_duplicate_capabilities(self) -> AcquisitionProviderCapabilities:
        if not self.search and not self.download:
            raise ValueError("acquisition provider must support search or download")
        if len(self.supported_languages) != len(set(self.supported_languages)):
            raise ValueError("supported provider languages must be unique")
        if len(self.supported_subtypes) != len(set(self.supported_subtypes)):
            raise ValueError("supported provider subtypes must be unique")
        return self

    @field_serializer("supported_languages", "supported_subtypes")
    def serialize_sequences(self, value: Sequence[object]) -> list[object]:
        return list(value)


class AcquisitionProviderIdentity(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    provider_id: ProviderId
    display_name: str = Field(min_length=1, max_length=200)
    terms_url: HttpUrl
    attribution: ProviderAttribution
    capabilities: AcquisitionProviderCapabilities

    @field_validator("display_name")
    @classmethod
    def trim_display_name(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("provider display name cannot be blank")
        return normalized

    @model_validator(mode="after")
    def require_capability_identity(self) -> AcquisitionProviderIdentity:
        if self.capabilities.provider_id != self.provider_id:
            raise ValueError("provider capability identity must match the provider ID")
        return self


class AcquisitionRequestLimits(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    max_candidates: int = Field(default=50, gt=0, le=1_000)
    max_download_bytes: int = Field(default=20_000_000, gt=0)


class SubtitleSearchRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    media: MediaIdentity
    language: NormalizedLanguage
    subtype: NormalizedSubtype = SubtitleSubtype.FULL_DIALOGUE
    limits: AcquisitionRequestLimits = Field(default_factory=AcquisitionRequestLimits)


class SubtitleCandidate(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    provider_id: ProviderId
    candidate_id: str = Field(min_length=1, max_length=256)
    language: NormalizedLanguage
    subtype: NormalizedSubtype = SubtitleSubtype.UNKNOWN
    release_name: str | None = Field(default=None, max_length=500)
    file_name: str | None = Field(default=None, max_length=255)
    format: str | None = Field(default=None, max_length=32)
    duration_us: int | None = Field(default=None, gt=0)
    frame_rate: FrameRate | None = None
    download_size_bytes: int | None = Field(default=None, gt=0)
    media_hash_match: bool = False

    @field_validator("candidate_id")
    @classmethod
    def validate_candidate_id(cls, value: str) -> str:
        if CANDIDATE_ID.fullmatch(value) is None:
            raise ValueError("candidate ID must use the stable identifier format")
        return value

    @field_validator("release_name", "format")
    @classmethod
    def trim_optional_metadata(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError("optional candidate metadata cannot be blank")
        return normalized

    @field_validator("file_name")
    @classmethod
    def validate_optional_file_name(cls, value: str | None) -> str | None:
        return _plain_file_name(value) if value is not None else None


ImmutableCandidates = Annotated[Sequence[SubtitleCandidate], AfterValidator(_freeze_sequence)]


class SubtitleSearchResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    provider: AcquisitionProviderIdentity
    candidates: ImmutableCandidates = Field(default_factory=tuple, validate_default=True)

    @model_validator(mode="after")
    def require_provider_candidate_identity(self) -> SubtitleSearchResult:
        if any(item.provider_id != self.provider.provider_id for item in self.candidates):
            raise ValueError("candidate provider IDs must match the provider identity")
        candidate_ids = [item.candidate_id for item in self.candidates]
        if len(candidate_ids) != len(set(candidate_ids)):
            raise ValueError("candidate IDs must be unique within a search result")
        return self

    @field_serializer("candidates")
    def serialize_candidates(self, value: Sequence[SubtitleCandidate]) -> list[SubtitleCandidate]:
        return list(value)


class SubtitleDownloadResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    provider_id: ProviderId
    candidate_id: str = Field(min_length=1, max_length=256)
    file_name: str = Field(min_length=1, max_length=255)
    media_type: str = Field(min_length=1, max_length=100)
    content: bytes = Field(min_length=1)
    attribution: ProviderAttribution
    terms_url: HttpUrl

    @field_validator("candidate_id")
    @classmethod
    def validate_candidate_id(cls, value: str) -> str:
        if CANDIDATE_ID.fullmatch(value) is None:
            raise ValueError("candidate ID must use the stable identifier format")
        return value

    @field_validator("file_name")
    @classmethod
    def validate_file_name(cls, value: str) -> str:
        return _plain_file_name(value)

    @field_validator("media_type")
    @classmethod
    def trim_media_type(cls, value: str) -> str:
        normalized = value.strip().casefold()
        if MEDIA_TYPE.fullmatch(normalized) is None:
            raise ValueError("download media type must use the type/subtype format")
        return normalized

    @property
    def size_bytes(self) -> int:
        return len(self.content)


@runtime_checkable
class SubtitleAcquisitionProvider(Protocol):
    @property
    def identity(self) -> AcquisitionProviderIdentity: ...

    def search(self, request: SubtitleSearchRequest) -> SubtitleSearchResult: ...

    def download(
        self,
        candidate: SubtitleCandidate,
        *,
        limits: AcquisitionRequestLimits,
    ) -> SubtitleDownloadResult: ...
