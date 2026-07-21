from __future__ import annotations

import math
import re
import tempfile
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from lingomux.errors import ExternalToolError, InvalidInputError, LingoMuxError
from lingomux.media.ffprobe import probe_media
from lingomux.media.models import MediaReport, StreamInfo
from lingomux.media.verify import decode_media
from lingomux.paths import prepare_output, promote_outputs, temporary_sibling
from lingomux.process import run_command
from lingomux.subtitles import AssStyle, lint_document, read_subtitle, write_ass

SUPPORTED_OUTPUT_SUFFIXES = frozenset({".mkv", ".mp4", ".m4v", ".mov"})
SUPPORTED_VIDEO_ENCODERS = frozenset({"h264_nvenc", "libx264", "libx265"})
SUPPORTED_AUDIO_ENCODERS = frozenset({"auto", "copy", "aac"})
SUPPORTED_PIXEL_FORMATS = frozenset({"auto", "yuv420p", "yuv420p10le"})
ENCODER_OUTPUT_CODECS = {"h264_nvenc": "h264", "libx264": "h264", "libx265": "hevc"}
SOFTWARE_ENCODER_PRESETS = frozenset(
    {
        "ultrafast",
        "superfast",
        "veryfast",
        "faster",
        "fast",
        "medium",
        "slow",
        "slower",
        "veryslow",
        "placebo",
    }
)
NVENC_PRESETS = frozenset({"p1", "p2", "p3", "p4", "p5", "p6", "p7"})
AUDIO_BIT_RATE = re.compile(r"^[1-9][0-9]{0,5}[kKmM]$")
MAXIMUM_DURATION_DIFFERENCE_SECONDS = 1.0


def select_automatic_video_encoder() -> str:
    """Select NVENC when the installed FFmpeg can start it, else select libx264."""
    try:
        run_command(
            (
                "ffmpeg",
                "-nostdin",
                "-hide_banner",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=size=256x256:duration=0.04",
                "-frames:v",
                "1",
                "-c:v",
                "h264_nvenc",
                "-f",
                "null",
                "-",
            ),
            timeout=15,
        )
    except ExternalToolError:
        return "libx264"
    return "h264_nvenc"


class BurnVerification(BaseModel):
    model_config = ConfigDict(frozen=True)

    video_codec: str
    video_stream_count: int
    audio_stream_count: int
    chapter_count: int
    duration_difference_seconds: float | None
    decoded_seconds: float


class BurnResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    output: str
    language: str
    video_stream_index: int
    video_encoder: str
    audio_encoder: str
    preset: str
    crf: int
    pixel_format: str
    quick: bool
    cue_count: int
    warning_count: int
    style: AssStyle
    verification: BurnVerification


def burn_subtitle(
    media: Path,
    subtitle: Path,
    *,
    output: Path,
    language: str = "und",
    media_report: MediaReport | None = None,
    video_stream_index: int | None = None,
    style: AssStyle | None = None,
    fonts_directory: Path | None = None,
    video_encoder: str = "libx264",
    audio_encoder: str = "auto",
    audio_bit_rate: str = "192k",
    preset: str | None = None,
    crf: int | None = None,
    pixel_format: str = "yuv420p",
    threads: int = 0,
    quick: bool = False,
    verify_seconds: float = 2.0,
    timeout_seconds: float = 21_600.0,
    overwrite: bool = False,
) -> BurnResult:
    source = media.resolve()
    sidecar = subtitle.resolve()
    suffix = output.suffix.lower()
    if suffix not in SUPPORTED_OUTPUT_SUFFIXES:
        supported = ", ".join(sorted(SUPPORTED_OUTPUT_SUFFIXES))
        raise InvalidInputError(f"Hard-sub output must use one of: {supported}")
    target = prepare_output(output, inputs=(source, sidecar), overwrite=overwrite)

    normalized_video_encoder = _choice(
        video_encoder,
        SUPPORTED_VIDEO_ENCODERS,
        name="video encoder",
    )
    effective_preset, effective_crf = _encoding_quality(
        preset,
        crf,
        quick=quick,
        video_encoder=normalized_video_encoder,
    )
    normalized_audio_encoder = _choice(
        audio_encoder,
        SUPPORTED_AUDIO_ENCODERS,
        name="audio encoder",
    )
    effective_audio_encoder = _audio_encoder(normalized_audio_encoder, suffix)
    normalized_pixel_format = _choice(
        pixel_format,
        SUPPORTED_PIXEL_FORMATS,
        name="pixel format",
    )
    normalized_audio_bit_rate = _audio_bit_rate(audio_bit_rate)
    _validate_runtime_options(
        threads=threads,
        verify_seconds=verify_seconds,
        timeout_seconds=timeout_seconds,
    )
    font_path = _fonts_directory(fonts_directory)

    document = read_subtitle(sidecar, language=language)
    lint = lint_document(document)
    if lint.error_count:
        raise InvalidInputError(
            f"Subtitle has {lint.error_count} blocking lint errors; run lingomux lint"
        )
    source_report = media_report or probe_media(source)
    if media_report is not None and Path(source_report.path).resolve() != source:
        raise InvalidInputError("Media report does not describe the hard-sub source")
    video_stream = select_video_stream(source_report, stream_index=video_stream_index)
    selected_style = style or AssStyle()
    temporary = temporary_sibling(target)

    try:
        with tempfile.TemporaryDirectory(prefix="lingomux-burn-") as work_directory:
            styled_subtitle = Path(work_directory) / "subtitle.ass"
            write_ass(document, styled_subtitle, style=selected_style)
            run_command(
                _burn_command(
                    source,
                    styled_subtitle,
                    temporary,
                    video_stream=video_stream,
                    audio_streams=source_report.streams_of_type("audio"),
                    video_encoder=normalized_video_encoder,
                    audio_encoder=effective_audio_encoder,
                    audio_bit_rate=normalized_audio_bit_rate,
                    preset=effective_preset,
                    crf=effective_crf,
                    pixel_format=normalized_pixel_format,
                    threads=threads,
                    fonts_directory=font_path,
                ),
                timeout=timeout_seconds,
            )
        verification = verify_burned_media(
            source_report,
            temporary,
            video_encoder=normalized_video_encoder,
            audio_encoder=effective_audio_encoder,
            verify_seconds=verify_seconds,
        )
        promote_outputs(((temporary, target),), overwrite=overwrite)
    except LingoMuxError:
        temporary.unlink(missing_ok=True)
        raise
    except OSError as error:
        temporary.unlink(missing_ok=True)
        raise InvalidInputError(f"Cannot commit hard-sub output: {target}") from error

    return BurnResult(
        output=str(target),
        language=document.language,
        video_stream_index=video_stream.index,
        video_encoder=normalized_video_encoder,
        audio_encoder=effective_audio_encoder,
        preset=effective_preset,
        crf=effective_crf,
        pixel_format=normalized_pixel_format,
        quick=quick,
        cue_count=len(document.cues),
        warning_count=lint.warning_count,
        style=selected_style,
        verification=verification,
    )


def select_video_stream(report: MediaReport, *, stream_index: int | None = None) -> StreamInfo:
    if stream_index is not None:
        selected = next((stream for stream in report.streams if stream.index == stream_index), None)
        if selected is None:
            raise InvalidInputError(f"Video stream {stream_index} does not exist")
        if selected.kind != "video":
            raise InvalidInputError(f"Stream {stream_index} is {selected.kind}, not video")
        if selected.disposition.get("attached_pic", 0) == 1:
            raise InvalidInputError(f"Video stream {stream_index} is an attached picture")
        return selected

    candidates = [
        stream
        for stream in report.streams_of_type("video")
        if stream.disposition.get("attached_pic", 0) != 1
    ]
    if not candidates:
        raise InvalidInputError("Media contains no usable video stream")
    return max(
        candidates,
        key=lambda stream: (
            stream.is_default,
            (stream.width or 0) * (stream.height or 0),
            -stream.index,
        ),
    )


def verify_burned_media(
    source: MediaReport,
    output: Path,
    *,
    video_encoder: str,
    audio_encoder: str,
    verify_seconds: float,
) -> BurnVerification:
    report = probe_media(output)
    videos = report.streams_of_type("video")
    source_audio = source.streams_of_type("audio")
    output_audio = report.streams_of_type("audio")
    issues: list[str] = []
    expected_video_codec = ENCODER_OUTPUT_CODECS[video_encoder]
    if len(videos) != 1:
        issues.append(f"expected one video stream, found {len(videos)}")
    elif videos[0].codec != expected_video_codec:
        issues.append(f"expected {expected_video_codec} video, found {videos[0].codec}")
    if len(output_audio) != len(source_audio):
        issues.append(f"expected {len(source_audio)} audio streams, found {len(output_audio)}")
    for source_stream, output_stream in zip(source_audio, output_audio, strict=False):
        if audio_encoder == "copy" and output_stream.codec != source_stream.codec:
            issues.append(f"audio stream {source_stream.index} changed codec")
        if (output_stream.language, output_stream.title) != (
            source_stream.language,
            source_stream.title,
        ):
            issues.append(f"audio stream {source_stream.index} changed language or title")
    if report.streams_of_type("subtitle"):
        issues.append("output still contains a soft subtitle stream")
    if len(report.chapters) != len(source.chapters):
        issues.append(f"expected {len(source.chapters)} chapters, found {len(report.chapters)}")

    duration_difference: float | None = None
    if source.duration_seconds is not None and report.duration_seconds is not None:
        duration_difference = abs(report.duration_seconds - source.duration_seconds)
        if duration_difference > MAXIMUM_DURATION_DIFFERENCE_SECONDS:
            issues.append(f"duration changed by {duration_difference:.3f} seconds")
    if issues:
        raise InvalidInputError(f"Hard-sub verification failed: {'; '.join(issues)}")
    if verify_seconds > 0:
        decode_media(output, seconds=verify_seconds)
    return BurnVerification(
        video_codec=videos[0].codec,
        video_stream_count=len(videos),
        audio_stream_count=len(output_audio),
        chapter_count=len(report.chapters),
        duration_difference_seconds=duration_difference,
        decoded_seconds=verify_seconds,
    )


def render_ass_filter(subtitle: Path, *, fonts_directory: Path | None = None) -> str:
    options = [f"filename={_filter_value(subtitle.resolve().as_posix())}"]
    if fonts_directory is not None:
        options.append(f"fontsdir={_filter_value(fonts_directory.resolve().as_posix())}")
    return f"ass={':'.join(options)}"


def _burn_command(
    source: Path,
    subtitle: Path,
    output: Path,
    *,
    video_stream: StreamInfo,
    audio_streams: list[StreamInfo],
    video_encoder: str,
    audio_encoder: str,
    audio_bit_rate: str,
    preset: str,
    crf: int,
    pixel_format: str,
    threads: int,
    fonts_directory: Path | None,
) -> tuple[str | Path, ...]:
    pixel_arguments: tuple[str, ...] = ()
    if pixel_format != "auto":
        pixel_arguments = ("-pix_fmt", pixel_format)
    thread_arguments: tuple[str, ...] = ()
    if threads:
        thread_arguments = ("-threads:v", str(threads))
    audio_arguments: tuple[str, ...] = ("-c:a", audio_encoder)
    if audio_encoder == "aac":
        audio_arguments += ("-b:a", audio_bit_rate)
    container_arguments: tuple[str, ...] = ()
    audio_metadata_arguments: tuple[str, ...] = ()
    if output.suffix.lower() in {".mp4", ".m4v", ".mov"}:
        container_arguments = ("-movflags", "+faststart")
        if video_encoder == "libx265":
            container_arguments += ("-tag:v", "hvc1")
        audio_metadata_arguments = tuple(
            argument
            for position, stream in enumerate(audio_streams)
            if stream.title
            for argument in (
                f"-metadata:s:a:{position}",
                f"handler_name={stream.title}",
            )
        )
    return (
        "ffmpeg",
        "-nostdin",
        "-hide_banner",
        "-v",
        "error",
        "-i",
        source,
        "-map",
        f"0:{video_stream.index}",
        "-map",
        "0:a?",
        "-map_metadata",
        "0",
        "-map_chapters",
        "0",
        "-vf",
        render_ass_filter(subtitle, fonts_directory=fonts_directory),
        "-c:v",
        video_encoder,
        *_video_encoding_arguments(video_encoder, preset=preset, quality=crf),
        *pixel_arguments,
        *thread_arguments,
        *audio_arguments,
        *audio_metadata_arguments,
        *container_arguments,
        output,
    )


def _filter_value(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")
    return f"'{escaped}'"


def _video_encoding_arguments(
    video_encoder: str,
    *,
    preset: str,
    quality: int,
) -> tuple[str, ...]:
    if video_encoder == "h264_nvenc":
        return (
            "-preset",
            preset,
            "-tune",
            "hq",
            "-rc",
            "vbr",
            "-cq",
            str(quality),
            "-b:v",
            "0",
        )
    return ("-preset", preset, "-crf", str(quality))


def _encoding_quality(
    preset: str | None,
    crf: int | None,
    *,
    quick: bool,
    video_encoder: str,
) -> tuple[str, int]:
    if video_encoder == "h264_nvenc":
        presets = NVENC_PRESETS
        default_preset = "p3" if quick else "p4"
    else:
        presets = SOFTWARE_ENCODER_PRESETS
        default_preset = "veryfast" if quick else "medium"
    effective_preset = (preset or default_preset).strip().lower()
    if effective_preset not in presets:
        choices = ", ".join(sorted(presets))
        raise InvalidInputError(f"Invalid encoder preset {effective_preset!r}; choose: {choices}")
    effective_crf = crf if crf is not None else (23 if quick else 20)
    if not 0 <= effective_crf <= 51:
        raise InvalidInputError("CRF must be between 0 and 51")
    return effective_preset, effective_crf


def _choice(value: str, choices: frozenset[str], *, name: str) -> str:
    normalized = value.strip().lower()
    if normalized not in choices:
        rendered = ", ".join(sorted(choices))
        raise InvalidInputError(f"Invalid {name} {value!r}; choose: {rendered}")
    return normalized


def _audio_encoder(value: str, suffix: str) -> str:
    if value != "auto":
        return value
    return "copy" if suffix == ".mkv" else "aac"


def _audio_bit_rate(value: str) -> str:
    normalized = value.strip()
    if not AUDIO_BIT_RATE.fullmatch(normalized):
        raise InvalidInputError("Audio bit rate must look like 192k or 2M")
    return normalized


def _fonts_directory(path: Path | None) -> Path | None:
    if path is None:
        return None
    resolved = path.resolve()
    if not resolved.is_dir():
        raise InvalidInputError(f"Font directory does not exist: {resolved}")
    return resolved


def _validate_runtime_options(
    *,
    threads: int,
    verify_seconds: float,
    timeout_seconds: float,
) -> None:
    if threads < 0:
        raise InvalidInputError("Thread count cannot be negative")
    if not math.isfinite(verify_seconds) or verify_seconds < 0:
        raise InvalidInputError("Verification seconds must be finite and nonnegative")
    if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise InvalidInputError("Encoding timeout must be finite and positive")
