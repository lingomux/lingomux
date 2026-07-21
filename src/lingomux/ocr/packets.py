from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from typing import cast

from pydantic import BaseModel, ConfigDict, Field

from lingomux.errors import ExternalToolError, InvalidInputError


class BitmapPacketTiming(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    packet_index: int = Field(ge=0)
    start_us: int = Field(ge=0)
    end_us: int = Field(gt=0)


def parse_bitmap_packet_timing(
    payload: object,
    *,
    fallback_duration_us: int = 2_000_000,
) -> tuple[BitmapPacketTiming, ...]:
    if fallback_duration_us <= 0:
        raise InvalidInputError("Bitmap packet fallback duration must be positive")
    if not isinstance(payload, dict):
        raise ExternalToolError("FFprobe returned invalid bitmap packet data")
    document = cast(Mapping[str, object], payload)
    raw_value = document.get("packets")
    if not isinstance(raw_value, list):
        raise ExternalToolError("FFprobe returned invalid bitmap packet data")
    raw_packets = cast(list[object], raw_value)
    starts: list[int] = []
    durations: list[int | None] = []
    for packet in raw_packets:
        if not isinstance(packet, dict):
            raise ExternalToolError("FFprobe returned invalid bitmap packet data")
        values = cast(Mapping[str, object], packet)
        starts.append(_seconds_to_us(values.get("pts_time"), field="pts_time"))
        duration = values.get("duration_time")
        durations.append(
            _seconds_to_us(duration, field="duration_time") if duration is not None else None
        )
    if starts != sorted(starts):
        raise ExternalToolError("Bitmap subtitle packet times are not ordered")
    timings: list[BitmapPacketTiming] = []
    for index, start_us in enumerate(starts):
        duration_us = durations[index]
        next_start = starts[index + 1] if index + 1 < len(starts) else None
        if duration_us is not None and duration_us > 0:
            end_us = start_us + duration_us
        elif next_start is not None and next_start > start_us:
            end_us = next_start
        else:
            end_us = start_us + fallback_duration_us
        timings.append(BitmapPacketTiming(packet_index=index, start_us=start_us, end_us=end_us))
    return tuple(timings)


def _seconds_to_us(value: object, *, field: str) -> int:
    if not isinstance(value, str):
        raise ExternalToolError(f"FFprobe bitmap packet {field} is missing")
    try:
        result = int(Decimal(value) * 1_000_000)
    except (InvalidOperation, ValueError) as error:
        raise ExternalToolError(f"FFprobe bitmap packet {field} is invalid") from error
    if result < 0:
        raise ExternalToolError(f"FFprobe bitmap packet {field} cannot be negative")
    return result
