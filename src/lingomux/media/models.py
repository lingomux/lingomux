from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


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
    disposition: dict[str, int] = Field(default_factory=dict)
    tags: dict[str, str] = Field(default_factory=dict)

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


class MediaReport(FrozenModel):
    path: str
    format_name: str
    format_long_name: str | None = None
    duration_seconds: float | None = None
    size_bytes: int | None = None
    bit_rate: int | None = None
    streams: list[StreamInfo] = []
    chapters: list[ChapterInfo] = []
    tags: dict[str, str] = Field(default_factory=dict)

    def streams_of_type(self, kind: str) -> list[StreamInfo]:
        return [stream for stream in self.streams if stream.kind == kind]
