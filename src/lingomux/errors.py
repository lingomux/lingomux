from __future__ import annotations

import re

ANSI_ESCAPE = re.compile(
    r"\x1b(?:"
    r"\[[0-?]*[ -/]*[@-~]"
    r"|\](?:[^\x07\x1b]|\x1b(?!\\))*(?:\x07|\x1b\\|$)"
    r"|[@-_]"
    r")"
)
BIDI_CONTROLS = frozenset("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")
DEFAULT_EXTERNAL_TEXT_LIMIT = 2_000


def sanitize_external_text(
    value: str | bytes,
    *,
    limit: int = DEFAULT_EXTERNAL_TEXT_LIMIT,
) -> str:
    if limit < 1:
        raise ValueError("External text limit must be greater than zero")
    decoded = value.decode("utf-8", errors="replace") if isinstance(value, bytes) else value
    without_escapes = ANSI_ESCAPE.sub("", decoded)
    safe_characters: list[str] = []
    for character in without_escapes:
        codepoint = ord(character)
        if 0xD800 <= codepoint <= 0xDFFF:
            safe_characters.append("\ufffd")
        elif character.isspace():
            safe_characters.append(" ")
        elif codepoint < 0x20 or 0x7F <= codepoint <= 0x9F or character in BIDI_CONTROLS:
            continue
        else:
            safe_characters.append(character)
    cleaned = " ".join("".join(safe_characters).split())
    if len(cleaned) <= limit:
        return cleaned
    suffix = "... [truncated]"
    return cleaned[: max(0, limit - len(suffix))] + suffix[:limit]


class LingoMuxError(Exception):
    """Base class for errors that can be shown without a traceback."""


class ExternalToolError(LingoMuxError):
    """An external media tool was missing or returned an error."""


class RetryableProviderError(ExternalToolError):
    """A provider transport failed in a way that may succeed on retry."""


class TranslationPairUnavailableError(ExternalToolError):
    """No installed model supports the requested translation pair."""


class InvalidInputError(LingoMuxError):
    """A supplied file or option cannot be used for the requested operation."""


class SubtitleParseError(InvalidInputError):
    """A subtitle document cannot be parsed without guessing."""


class ProviderResponseError(LingoMuxError):
    """A provider response failed structural validation."""


class TranscriptionError(LingoMuxError):
    """A speech transcription tool returned unusable output."""
