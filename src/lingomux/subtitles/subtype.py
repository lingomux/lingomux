from __future__ import annotations

import re
from collections.abc import Mapping
from enum import StrEnum
from typing import Protocol

TITLE_WORDS = re.compile(r"[^\w]+", flags=re.UNICODE)


class SubtitleStream(Protocol):
    title: str | None
    disposition: Mapping[str, int]


class SubtitleSubtype(StrEnum):
    FULL_DIALOGUE = "full"
    FORCED = "forced"
    SDH = "sdh"
    COMMENTARY = "commentary"
    LYRICS = "lyrics"
    SIGNS = "signs"
    UNKNOWN = "unknown"


def infer_subtitle_subtype(stream: SubtitleStream) -> SubtitleSubtype:
    disposition = stream.disposition
    if disposition.get("forced", 0) == 1:
        return SubtitleSubtype.FORCED
    if disposition.get("hearing_impaired", 0) == 1 or disposition.get("captions", 0) == 1:
        return SubtitleSubtype.SDH
    if disposition.get("comment", 0) == 1:
        return SubtitleSubtype.COMMENTARY
    if disposition.get("lyrics", 0) == 1 or disposition.get("karaoke", 0) == 1:
        return SubtitleSubtype.LYRICS

    title = " ".join(TITLE_WORDS.sub(" ", stream.title or "").casefold().split())
    words = set(title.split())
    if any(phrase in title for phrase in ("audio commentary", "director commentary")):
        return SubtitleSubtype.COMMENTARY
    if "commentary" in words:
        return SubtitleSubtype.COMMENTARY
    if any(phrase in title for phrase in ("hearing impaired", "closed captions")):
        return SubtitleSubtype.SDH
    if words.intersection({"sdh", "hoh"}) or "cc" in words:
        return SubtitleSubtype.SDH
    if words.intersection({"lyrics", "karaoke"}):
        return SubtitleSubtype.LYRICS
    if any(phrase in title for phrase in ("foreign parts", "songs and signs")):
        return SubtitleSubtype.SIGNS
    if "forced" in words:
        return SubtitleSubtype.FORCED
    if "signs" in words:
        return SubtitleSubtype.SIGNS
    return SubtitleSubtype.FULL_DIALOGUE
