from __future__ import annotations

from pathlib import Path

from lingomux.errors import InvalidInputError, LingoMuxError
from lingomux.media.ffprobe import probe_media
from lingomux.paths import prepare_output, promote_outputs, temporary_sibling
from lingomux.process import run_command
from lingomux.subtitles import read_srt

TEXT_SUBTITLE_CODECS = frozenset(
    {
        "ass",
        "eia_608",
        "mov_text",
        "ssa",
        "subrip",
        "text",
        "webvtt",
    }
)


def extract_subtitle(
    media: Path,
    *,
    stream_index: int,
    output: Path,
    overwrite: bool = False,
) -> Path:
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

    target = prepare_output(output, inputs=(source,), overwrite=overwrite, suffix=".srt")
    temporary = temporary_sibling(target)
    try:
        run_command(
            (
                "ffmpeg",
                "-nostdin",
                "-hide_banner",
                "-v",
                "error",
                "-i",
                source,
                "-map",
                f"0:{stream_index}",
                "-c:s",
                "srt",
                temporary,
            )
        )
        document = read_srt(temporary, language=stream.language)
        if not document.cues:
            raise InvalidInputError(f"Stream {stream_index} produced no subtitle cues")
        promote_outputs(((temporary, target),), overwrite=overwrite)
    except (LingoMuxError, OSError):
        if temporary.exists():
            temporary.unlink()
        raise
    return target
