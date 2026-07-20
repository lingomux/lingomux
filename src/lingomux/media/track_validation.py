from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import BaseModel, ConfigDict, computed_field

from lingomux.errors import InvalidInputError
from lingomux.languages import normalize_language_tag
from lingomux.media.extract import TEXT_SUBTITLE_CODECS, extract_subtitle
from lingomux.media.ffprobe import probe_media
from lingomux.subtitles import LintReport, SubtitleSubtype, infer_subtitle_subtype, lint_document
from lingomux.subtitles.srt import read_srt


class TrackValidationReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    media: str
    stream_index: int
    codec: str
    language: str
    title: str | None
    subtype: SubtitleSubtype
    strict: bool
    lint: LintReport

    @computed_field
    @property
    def passed(self) -> bool:
        return self.lint.error_count == 0 and (not self.strict or self.lint.warning_count == 0)


def validate_subtitle_track(
    media: Path,
    *,
    stream_index: int,
    language: str | None = None,
    strict: bool = False,
) -> TrackValidationReport:
    source = media.resolve()
    report = probe_media(source)
    stream = next((item for item in report.streams if item.index == stream_index), None)
    if stream is None:
        raise InvalidInputError(f"Stream {stream_index} does not exist")
    if stream.kind != "subtitle":
        raise InvalidInputError(f"Stream {stream_index} is {stream.kind}, not a subtitle")
    if stream.codec not in TEXT_SUBTITLE_CODECS:
        raise InvalidInputError(
            f"Stream {stream_index} uses {stream.codec}, which requires an OCR workflow"
        )
    selected_language = normalize_language_tag(language or stream.language)

    with TemporaryDirectory(prefix="lingomux-validate-") as temporary_directory:
        extracted = extract_subtitle(
            source,
            stream_index=stream_index,
            output=Path(temporary_directory) / "track.srt",
        )
        document = read_srt(extracted, language=selected_language)
        lint = lint_document(document)

    return TrackValidationReport(
        media=report.path,
        stream_index=stream.index,
        codec=stream.codec,
        language=selected_language,
        title=stream.title,
        subtype=infer_subtitle_subtype(stream),
        strict=strict,
        lint=lint,
    )
