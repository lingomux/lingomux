from __future__ import annotations

from dataclasses import dataclass

from lingomux.errors import InvalidInputError


@dataclass(frozen=True, slots=True)
class ByteRange:
    start: int
    end: int
    total: int

    @property
    def length(self) -> int:
        return self.end - self.start + 1

    @property
    def content_range(self) -> str:
        return f"bytes {self.start}-{self.end}/{self.total}"


def parse_byte_range(value: str | None, *, size: int) -> ByteRange:
    if size <= 0:
        raise InvalidInputError("Media file must not be empty")
    if value is None:
        return ByteRange(start=0, end=size - 1, total=size)
    if not value.startswith("bytes=") or "," in value:
        raise InvalidInputError("Only one HTTP byte range is supported")
    bounds = value.removeprefix("bytes=").strip()
    start_text, separator, end_text = bounds.partition("-")
    if not separator or (not start_text and not end_text):
        raise InvalidInputError("HTTP byte range is invalid")
    try:
        if not start_text:
            length = int(end_text)
            if length <= 0:
                raise ValueError
            start = max(0, size - length)
            end = size - 1
        else:
            start = int(start_text)
            end = int(end_text) if end_text else size - 1
    except ValueError as error:
        raise InvalidInputError("HTTP byte range is invalid") from error
    if start < 0 or start >= size or end < start:
        raise InvalidInputError("HTTP byte range is outside the media file")
    return ByteRange(start=start, end=min(end, size - 1), total=size)
