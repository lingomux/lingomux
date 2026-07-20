from __future__ import annotations


class LingoMuxError(Exception):
    """Base class for errors that can be shown without a traceback."""


class ExternalToolError(LingoMuxError):
    """An external media tool was missing or returned an error."""


class InvalidInputError(LingoMuxError):
    """A supplied file or option cannot be used for the requested operation."""


class SubtitleParseError(InvalidInputError):
    """A subtitle document cannot be parsed without guessing."""


class ProviderResponseError(LingoMuxError):
    """A provider response failed structural validation."""


class TranscriptionError(LingoMuxError):
    """A speech transcription tool returned unusable output."""
