from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from typing import Annotated, Generic, TypeVar

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_serializer

MappingValue = TypeVar("MappingValue")
SequenceItem = TypeVar("SequenceItem")


class _FrozenMapping(Mapping[str, MappingValue], Generic[MappingValue]):
    __slots__ = ("_values",)

    def __init__(self, values: Mapping[str, MappingValue]) -> None:
        self._values = dict(values)

    def __getitem__(self, key: str) -> MappingValue:
        return self._values[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)


def _freeze_mapping(value: Mapping[str, MappingValue]) -> Mapping[str, MappingValue]:
    return _FrozenMapping(value)


def _freeze_sequence(value: Sequence[SequenceItem]) -> Sequence[SequenceItem]:
    return tuple(value)


ImmutableIntMapping = Annotated[Mapping[str, int], AfterValidator(_freeze_mapping)]
ImmutableStringMapping = Annotated[Mapping[str, str], AfterValidator(_freeze_mapping)]


class FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True)


class StreamInfo(FrozenModel):
    index: int
    kind: str
    codec: str
    codec_long_name: str | None = None
    profile: str | None = None
    language: str = "und"
    title: str | None = None
    start_seconds: float | None = None
    duration_seconds: float | None = None
    bit_rate: int | None = None
    width: int | None = None
    height: int | None = None
    pixel_format: str | None = None
    sample_rate: int | None = None
    channels: int | None = None
    channel_layout: str | None = None
    frame_rate: str | None = None
    extradata_hash: str | None = None
    disposition: ImmutableIntMapping = Field(default_factory=dict, validate_default=True)
    tags: ImmutableStringMapping = Field(default_factory=dict, validate_default=True)

    @field_serializer("disposition")
    def serialize_disposition(self, value: Mapping[str, int]) -> dict[str, int]:
        return dict(value)

    @field_serializer("tags")
    def serialize_tags(self, value: Mapping[str, str]) -> dict[str, str]:
        return dict(value)

    @property
    def is_default(self) -> bool:
        return self.disposition.get("default", 0) == 1

    @property
    def is_forced(self) -> bool:
        return self.disposition.get("forced", 0) == 1


class ChapterInfo(FrozenModel):
    id: int
    start_seconds: float
    end_seconds: float
    title: str | None = None


ImmutableStreams = Annotated[Sequence[StreamInfo], AfterValidator(_freeze_sequence)]
ImmutableChapters = Annotated[Sequence[ChapterInfo], AfterValidator(_freeze_sequence)]


class MediaReport(FrozenModel):
    path: str
    format_name: str
    format_long_name: str | None = None
    duration_seconds: float | None = None
    size_bytes: int | None = None
    bit_rate: int | None = None
    streams: ImmutableStreams = Field(default_factory=tuple, validate_default=True)
    chapters: ImmutableChapters = Field(default_factory=tuple, validate_default=True)
    tags: ImmutableStringMapping = Field(default_factory=dict, validate_default=True)

    @field_serializer("streams")
    def serialize_streams(self, value: Sequence[StreamInfo]) -> list[StreamInfo]:
        return list(value)

    @field_serializer("chapters")
    def serialize_chapters(self, value: Sequence[ChapterInfo]) -> list[ChapterInfo]:
        return list(value)

    @field_serializer("tags")
    def serialize_tags(self, value: Mapping[str, str]) -> dict[str, str]:
        return dict(value)

    def streams_of_type(self, kind: str) -> list[StreamInfo]:
        return [stream for stream in self.streams if stream.kind == kind]
