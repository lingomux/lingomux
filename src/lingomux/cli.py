from __future__ import annotations

import json
import sys
import webbrowser
from pathlib import Path
from typing import Annotated, Literal, cast

import typer
from typer.core import TyperGroup
from typer.main import get_command

from lingomux import __version__
from lingomux.acquisition import (
    AcquisitionRequestLimits,
    ProviderNetworkPolicy,
    SubtitleAcquisitionProvider,
    SubtitleDownloadEncoding,
    acquire_directory_subtitles,
    acquire_media_subtitle,
)
from lingomux.acquisition.download import SubtitleDownloadPolicy, write_subtitle_download
from lingomux.acquisition.opensubtitles import (
    opensubtitles_from_environment,
    opensubtitles_identity,
)
from lingomux.acquisition.search import search_media_subtitles, search_named_subtitles
from lingomux.acquisition.selection import select_download_candidate
from lingomux.alignment import align_to_reference, synchronize_subtitle_to_audio
from lingomux.automatic import burn_automatically
from lingomux.doctor import collect_tool_status
from lingomux.errors import InvalidInputError, LingoMuxError
from lingomux.languages import normalize_language_tag
from lingomux.manifest import ManifestPathMode
from lingomux.manifest_migration import migrate_manifest_file
from lingomux.manifest_validation import verify_manifest
from lingomux.media import (
    MediaReport,
    burn_subtitle,
    extract_subtitle,
    mux_subtitle,
    probe_media,
    validate_subtitle_track,
    verify_muxed_media,
)
from lingomux.model_records import (
    ModelInventory,
    build_model_record,
    read_model_inventory,
    require_selected_model,
    write_model_inventory,
)
from lingomux.ocr import OcrPreprocessSettings, transcribe_bitmap_subtitles
from lingomux.paths import prepare_output
from lingomux.pipeline import run_embedded_subtitle_pipeline
from lingomux.planning import plan_pipeline
from lingomux.review import create_review_server, review_server_url
from lingomux.speech_pipeline import run_speech_subtitle_pipeline
from lingomux.studio import (
    build_command_catalog,
    build_mobile_studio_plan,
    create_studio_server,
    studio_server_url,
)
from lingomux.subtitles import (
    AssStyle,
    Severity,
    SubtitleSubtype,
    get_lint_profile,
    lint_document,
    read_srt,
    read_subtitle,
    write_ass,
    write_srt,
)
from lingomux.transcription import (
    AsrConfidencePolicy,
    SpeechLanguagePolicy,
    transcribe_media_with_faster_whisper,
    transcribe_media_with_whisper,
    transcribe_media_with_whisperx,
)
from lingomux.translation import (
    ArgosProvider,
    OllamaProvider,
    TranslationSettings,
    check_translation_integrity,
    read_glossary,
    translate_document,
)

app = typer.Typer(
    add_completion=False,
    help="Build and verify selectable tracks and hard subtitles.",
    no_args_is_help=True,
    pretty_exceptions_enable=False,
)

InputFile = Annotated[
    Path,
    typer.Argument(exists=True, file_okay=True, dir_okay=False, readable=True, resolve_path=True),
]
OutputFile = Annotated[
    Path,
    typer.Option("--output", "-o", file_okay=True, dir_okay=False, resolve_path=True),
]
DownloadEncodingOption = Annotated[
    SubtitleDownloadEncoding,
    typer.Option(help="Encoding of downloaded subtitle text. Output is UTF-8."),
]


def configure_console_encoding() -> None:
    if sys.platform != "win32":
        return
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="strict")


def run() -> None:
    configure_console_encoding()
    app()


def version_callback(value: bool) -> None:
    if value:
        typer.echo(f"lingomux {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            callback=version_callback,
            is_eager=True,
            help="Show the version.",
        ),
    ] = False,
) -> None:
    """Inspect media and add checked subtitle tracks."""


@app.command()
def doctor(
    as_json: Annotated[bool, typer.Option("--json", help="Write machine-readable output.")] = False,
) -> None:
    """Check the external tools used by LingoMux."""
    try:
        statuses = collect_tool_status()
    except LingoMuxError as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(code=1) from error

    if as_json:
        typer.echo(json.dumps([item.model_dump(mode="json") for item in statuses], indent=2))
    else:
        for item in statuses:
            requirement = "required" if item.required else "optional"
            state = item.version if item.available else "not found"
            typer.echo(f"{item.name:<10} {requirement:<8} {state}")

    if any(item.required and not item.available for item in statuses):
        raise typer.Exit(code=1)


@app.command("record-model")
def record_model(
    artifact: Annotated[
        Path,
        typer.Argument(exists=True, readable=True, resolve_path=True),
    ],
    output: OutputFile,
    role: Annotated[str, typer.Option(help="Stable model role used by an automated job.")],
    name: Annotated[str, typer.Option(help="Model name passed to the selected adapter.")],
    revision: Annotated[str, typer.Option(help="Immutable model revision or package version.")],
    license_name: Annotated[
        str,
        typer.Option("--license", help="Model license identifier or LicenseRef value."),
    ],
    append: Annotated[
        bool,
        typer.Option(help="Append a new role to an existing model inventory."),
    ] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Write machine-readable output.")] = False,
) -> None:
    """Hash a local model artifact and record its identity."""
    try:
        source = artifact.resolve()
        target = output.resolve()
        if source == target or (source.is_dir() and target.is_relative_to(source)):
            raise InvalidInputError("Model inventory cannot be written inside its artifact")
        record = build_model_record(
            source,
            role=role,
            name=name,
            revision=revision,
            license=license_name,
        )
        if append:
            if not target.is_file():
                raise InvalidInputError("Append requires an existing model inventory")
            existing = read_model_inventory(target)
            inventory = ModelInventory(models=(*existing.models, record))
            write_model_inventory(inventory, target, overwrite=True)
        else:
            inventory = ModelInventory(models=(record,))
            write_model_inventory(inventory, target)
    except (LingoMuxError, ValueError) as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(code=1) from error

    if as_json:
        typer.echo(inventory.model_dump_json(indent=2))
        return
    typer.echo(f"inventory {target}")
    typer.echo(f"role      {record.role}")
    typer.echo(f"model     {record.name}")
    typer.echo(f"revision  {record.revision}")
    typer.echo(f"sha256    {record.sha256}")
    typer.echo(f"license   {record.license}")


@app.command("subtitle-providers")
def subtitle_providers(
    as_json: Annotated[bool, typer.Option("--json", help="Write machine-readable output.")] = False,
) -> None:
    """Show subtitle provider terms and job policies."""
    identity = opensubtitles_identity()
    if as_json:
        typer.echo(json.dumps([identity.model_dump(mode="json")], indent=2))
        return

    capabilities = identity.capabilities
    cache = capabilities.cache_policy
    retry = capabilities.retry_policy
    quota = capabilities.quota_policy
    search_cache = f"{cache.search_ttl_seconds} seconds" if cache.search_ttl_seconds else "disabled"
    download_cache = (
        f"{cache.download_ttl_seconds} seconds" if cache.download_ttl_seconds else "disabled"
    )
    typer.echo(f"provider        {identity.provider_id} ({identity.display_name})")
    typer.echo(f"operations      search={capabilities.search} download={capabilities.download}")
    typer.echo(f"search cache    {search_cache} ({cache.key_version})")
    typer.echo(f"download cache  {download_cache} ({cache.key_version})")
    typer.echo(f"retry attempts  {retry.max_attempts}")
    typer.echo(
        f"retry delays    {retry.initial_delay_seconds:g} to {retry.maximum_delay_seconds:g} s"
    )
    typer.echo(f"quota           {quota.accounting}")
    typer.echo(f"terms           {identity.terms_url}")
    typer.echo(f"attribution     {identity.attribution.text}")
    if identity.attribution.url is not None:
        typer.echo(f"attribution URL {identity.attribution.url}")


@app.command("search-subtitles")
def search_subtitles(
    media: InputFile,
    language: Annotated[str, typer.Option("--language", "-l", help="Wanted BCP 47 language.")],
    title: Annotated[str | None, typer.Option(help="Film or series title.")] = None,
    year: Annotated[int | None, typer.Option(min=1878, max=9999)] = None,
    season: Annotated[int | None, typer.Option(min=0)] = None,
    episode: Annotated[int | None, typer.Option(min=0)] = None,
    subtype: Annotated[SubtitleSubtype, typer.Option(help="Wanted subtitle type.")] = (
        SubtitleSubtype.FULL_DIALOGUE
    ),
    max_candidates: Annotated[int, typer.Option(min=1, max=1_000)] = 50,
    timeout: Annotated[float, typer.Option(min=1, max=300)] = 30.0,
    allow_network: Annotated[
        bool,
        typer.Option(help="Permit OpenSubtitles network requests."),
    ] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Write machine-readable output.")] = False,
) -> None:
    """Search OpenSubtitles and rank release matches."""
    try:
        provider = opensubtitles_from_environment(
            policy=ProviderNetworkPolicy(
                allow_network=allow_network,
                timeout_seconds=timeout,
            )
        )
        report = search_media_subtitles(
            provider,
            media,
            language=language,
            title=title,
            year=year,
            season=season,
            episode=episode,
            subtype=subtype,
            limits=AcquisitionRequestLimits(max_candidates=max_candidates),
        )
    except LingoMuxError as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(code=1) from error

    if as_json:
        typer.echo(report.model_dump_json(indent=2))
        return
    typer.echo(f"provider    {report.result.provider.display_name}")
    typer.echo(f"media       {report.request.media.title}")
    typer.echo(f"language    {report.request.language}")
    typer.echo(f"candidates  {len(report.ranking.ranked)}")
    for item in report.ranking.ranked:
        candidate = item.candidate
        typer.echo(
            f"{item.rank:>3}  {item.score:>4}  {candidate.candidate_id:<14} "
            f"{candidate.file_name or candidate.release_name or 'unnamed'}"
        )


@app.command("fetch-subtitle")
def fetch_subtitle(
    media: InputFile,
    output: OutputFile,
    language: Annotated[str, typer.Option("--language", "-l", help="Wanted BCP 47 language.")],
    title: Annotated[str | None, typer.Option(help="Film or series title.")] = None,
    year: Annotated[int | None, typer.Option(min=1878, max=9999)] = None,
    season: Annotated[int | None, typer.Option(min=0)] = None,
    episode: Annotated[int | None, typer.Option(min=0)] = None,
    candidate_id: Annotated[
        str | None,
        typer.Option(help="Provider candidate ID. Required when the best score is tied."),
    ] = None,
    max_candidates: Annotated[int, typer.Option(min=1, max=1_000)] = 50,
    max_bytes: Annotated[int, typer.Option(min=1, max=100_000_000)] = 20_000_000,
    timeout: Annotated[float, typer.Option(min=1, max=300)] = 30.0,
    source_encoding: DownloadEncodingOption = SubtitleDownloadEncoding.UTF8,
    allow_network: Annotated[
        bool,
        typer.Option(help="Permit OpenSubtitles network requests."),
    ] = False,
    overwrite: Annotated[bool, typer.Option(help="Replace an existing output file.")] = False,
) -> None:
    """Find, download, and save the best subtitle match."""
    try:
        policy = ProviderNetworkPolicy(
            allow_network=allow_network,
            timeout_seconds=timeout,
            maximum_response_bytes=max_bytes,
        )
        limits = AcquisitionRequestLimits(
            max_candidates=max_candidates,
            max_download_bytes=max_bytes,
        )
        provider = opensubtitles_from_environment(policy=policy)
        report = search_media_subtitles(
            provider,
            media,
            language=language,
            title=title,
            year=year,
            season=season,
            episode=episode,
            limits=limits,
        )
        candidate = select_download_candidate(report.ranking, candidate_id=candidate_id)
        downloaded = provider.download(candidate, limits=limits)
        written = write_subtitle_download(
            downloaded,
            output,
            overwrite=overwrite,
            policy=SubtitleDownloadPolicy(
                maximum_download_bytes=max_bytes, source_encoding=source_encoding
            ),
        )
    except LingoMuxError as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(code=1) from error

    typer.echo(f"wrote       {written}")
    typer.echo(f"provider    {report.result.provider.display_name}")
    typer.echo(f"candidate   {candidate.candidate_id}")
    typer.echo(f"bytes       {downloaded.size_bytes}")


@app.command("search-title")
def search_title(
    title: Annotated[str, typer.Argument(help="Film or series title.")],
    language: Annotated[str, typer.Option("--language", "-l", help="Wanted BCP 47 language.")],
    year: Annotated[int | None, typer.Option(min=1878, max=9999)] = None,
    season: Annotated[int | None, typer.Option(min=0)] = None,
    episode: Annotated[int | None, typer.Option(min=0)] = None,
    subtype: Annotated[SubtitleSubtype, typer.Option(help="Wanted subtitle type.")] = (
        SubtitleSubtype.FULL_DIALOGUE
    ),
    max_candidates: Annotated[int, typer.Option(min=1, max=1_000)] = 50,
    timeout: Annotated[float, typer.Option(min=1, max=300)] = 30.0,
    allow_network: Annotated[
        bool,
        typer.Option(help="Permit OpenSubtitles network requests."),
    ] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Write machine-readable output.")] = False,
) -> None:
    """Search OpenSubtitles by a film or episode name."""
    try:
        provider = opensubtitles_from_environment(
            policy=ProviderNetworkPolicy(
                allow_network=allow_network,
                timeout_seconds=timeout,
            )
        )
        report = search_named_subtitles(
            provider,
            title,
            language=language,
            year=year,
            season=season,
            episode=episode,
            subtype=subtype,
            limits=AcquisitionRequestLimits(max_candidates=max_candidates),
        )
    except (LingoMuxError, ValueError) as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(code=1) from error

    if as_json:
        typer.echo(report.model_dump_json(indent=2))
        return
    typer.echo(f"provider    {report.result.provider.display_name}")
    typer.echo(f"title       {report.request.media.title}")
    typer.echo(f"language    {report.request.language}")
    typer.echo(f"candidates  {len(report.ranking.ranked)}")
    for item in report.ranking.ranked:
        candidate = item.candidate
        typer.echo(
            f"{item.rank:>3}  {item.score:>4}  {candidate.candidate_id:<14} "
            f"{candidate.file_name or candidate.release_name or 'unnamed'}"
        )


@app.command("fetch-title")
def fetch_title(
    title: Annotated[str, typer.Argument(help="Film or series title.")],
    output: OutputFile,
    language: Annotated[str, typer.Option("--language", "-l", help="Wanted BCP 47 language.")],
    year: Annotated[int | None, typer.Option(min=1878, max=9999)] = None,
    season: Annotated[int | None, typer.Option(min=0)] = None,
    episode: Annotated[int | None, typer.Option(min=0)] = None,
    candidate_id: Annotated[
        str | None,
        typer.Option(help="Provider candidate ID. Required when the best score is tied."),
    ] = None,
    max_candidates: Annotated[int, typer.Option(min=1, max=1_000)] = 50,
    max_bytes: Annotated[int, typer.Option(min=1, max=100_000_000)] = 20_000_000,
    timeout: Annotated[float, typer.Option(min=1, max=300)] = 30.0,
    source_encoding: DownloadEncodingOption = SubtitleDownloadEncoding.UTF8,
    allow_network: Annotated[
        bool,
        typer.Option(help="Permit OpenSubtitles network requests."),
    ] = False,
    overwrite: Annotated[bool, typer.Option(help="Replace an existing output file.")] = False,
) -> None:
    """Find and download a subtitle by a film or episode name."""
    try:
        policy = ProviderNetworkPolicy(
            allow_network=allow_network,
            timeout_seconds=timeout,
            maximum_response_bytes=max_bytes,
        )
        limits = AcquisitionRequestLimits(
            max_candidates=max_candidates,
            max_download_bytes=max_bytes,
        )
        provider = opensubtitles_from_environment(policy=policy)
        report = search_named_subtitles(
            provider,
            title,
            language=language,
            year=year,
            season=season,
            episode=episode,
            limits=limits,
        )
        candidate = select_download_candidate(report.ranking, candidate_id=candidate_id)
        downloaded = provider.download(candidate, limits=limits)
        written = write_subtitle_download(
            downloaded,
            output,
            overwrite=overwrite,
            policy=SubtitleDownloadPolicy(
                maximum_download_bytes=max_bytes, source_encoding=source_encoding
            ),
        )
    except (LingoMuxError, ValueError) as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(code=1) from error

    typer.echo(f"wrote       {written}")
    typer.echo(f"provider    {report.result.provider.display_name}")
    typer.echo(f"candidate   {candidate.candidate_id}")
    typer.echo(f"bytes       {downloaded.size_bytes}")


@app.command("acquire")
def acquire_subtitle(
    media: InputFile,
    language: Annotated[str, typer.Option("--language", "-l", help="Wanted BCP 47 language.")],
    output: Annotated[
        Path | None,
        typer.Option(
            "--output",
            "-o",
            file_okay=True,
            dir_okay=False,
            resolve_path=True,
            help="Subtitle output. Defaults beside the media file.",
        ),
    ] = None,
    title: Annotated[str | None, typer.Option(help="Film or series title override.")] = None,
    year: Annotated[int | None, typer.Option(min=1878, max=9999)] = None,
    season: Annotated[int | None, typer.Option(min=0)] = None,
    episode: Annotated[int | None, typer.Option(min=0)] = None,
    subtype: Annotated[SubtitleSubtype, typer.Option(help="Wanted subtitle type.")] = (
        SubtitleSubtype.FULL_DIALOGUE
    ),
    candidate_id: Annotated[
        str | None,
        typer.Option(help="Provider candidate ID. Required when the best score is tied."),
    ] = None,
    archive_member: Annotated[
        str | None,
        typer.Option(help="Subtitle path to publish when a download ZIP has multiple files."),
    ] = None,
    max_candidates: Annotated[int, typer.Option(min=1, max=1_000)] = 50,
    max_bytes: Annotated[int, typer.Option(min=1, max=100_000_000)] = 20_000_000,
    timeout: Annotated[float, typer.Option(min=1, max=300)] = 30.0,
    source_encoding: DownloadEncodingOption = SubtitleDownloadEncoding.UTF8,
    allow_network: Annotated[
        bool,
        typer.Option(help="Permit OpenSubtitles network requests."),
    ] = False,
    sync_audio: Annotated[
        bool,
        typer.Option(help="Align the downloaded SRT to media speech activity."),
    ] = False,
    audio_track: Annotated[
        int | None,
        typer.Option("--audio-track", min=0, help="Absolute audio stream index."),
    ] = None,
    sync_search_seconds: Annotated[
        float,
        typer.Option(min=0, help="Maximum absolute audio-sync offset to search."),
    ] = 30.0,
    minimum_sync_score: Annotated[
        float,
        typer.Option(min=0, max=1, help="Minimum speech activity match score."),
    ] = 0.45,
    minimum_sync_margin: Annotated[
        float,
        typer.Option(min=0, max=1, help="Minimum margin over another sync offset."),
    ] = 0.05,
    overwrite: Annotated[bool, typer.Option(help="Replace an existing output file.")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Write machine-readable output.")] = False,
) -> None:
    """Find, download, validate, and optionally sync a subtitle."""
    try:
        policy = ProviderNetworkPolicy(
            allow_network=allow_network,
            timeout_seconds=timeout,
            maximum_response_bytes=max_bytes,
        )
        limits = AcquisitionRequestLimits(
            max_candidates=max_candidates,
            max_download_bytes=max_bytes,
        )
        provider = opensubtitles_from_environment(policy=policy)
        report = acquire_media_subtitle(
            provider,
            media,
            language=language,
            output=output,
            title=title,
            year=year,
            season=season,
            episode=episode,
            subtype=subtype,
            candidate_id=candidate_id,
            archive_member=archive_member,
            limits=limits,
            source_encoding=source_encoding,
            sync_audio=sync_audio,
            audio_stream_index=audio_track,
            audio_search_us=round(sync_search_seconds * 1_000_000),
            minimum_sync_score=minimum_sync_score,
            minimum_sync_margin=minimum_sync_margin,
            overwrite=overwrite,
        )
    except LingoMuxError as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(code=1) from error

    if as_json:
        typer.echo(report.model_dump_json(indent=2))
        return
    typer.echo(f"wrote       {report.output}")
    typer.echo(f"provider    {report.provider_name}")
    typer.echo(f"candidate   {report.candidate_id}")
    typer.echo(f"bytes       {report.downloaded_bytes}")
    typer.echo(f"hash match  {'yes' if report.media_hash_match else 'no'}")
    if report.archive_member is not None:
        typer.echo(f"archive     {report.archive_member}")
    if report.sync_report is not None:
        typer.echo(f"sync offset {report.sync_report.alignment.offset_us / 1_000:.0f} ms")
        typer.echo(f"sync score  {report.sync_report.alignment.score:.3f}")


@app.command("acquire-batch")
def acquire_subtitle_batch(
    directory: Annotated[
        Path,
        typer.Argument(
            exists=True,
            file_okay=False,
            dir_okay=True,
            readable=True,
            resolve_path=True,
            help="Directory containing films or series episodes.",
        ),
    ],
    language: Annotated[str, typer.Option("--language", "-l", help="Wanted BCP 47 language.")],
    output_directory: Annotated[
        Path | None,
        typer.Option(
            "--output-dir",
            "-o",
            file_okay=False,
            dir_okay=True,
            resolve_path=True,
            help="Output root. Nested source folders are preserved.",
        ),
    ] = None,
    state: Annotated[
        Path | None,
        typer.Option(
            file_okay=True,
            dir_okay=False,
            resolve_path=True,
            help="Resume state JSON. Defaults under the output or source root.",
        ),
    ] = None,
    recursive: Annotated[
        bool,
        typer.Option("--recursive/--no-recursive", help="Scan nested directories."),
    ] = True,
    max_files: Annotated[int, typer.Option(min=1, max=10_000)] = 10_000,
    subtype: Annotated[SubtitleSubtype, typer.Option(help="Wanted subtitle type.")] = (
        SubtitleSubtype.FULL_DIALOGUE
    ),
    max_candidates: Annotated[int, typer.Option(min=1, max=1_000)] = 50,
    max_bytes: Annotated[int, typer.Option(min=1, max=100_000_000)] = 20_000_000,
    timeout: Annotated[float, typer.Option(min=1, max=300)] = 30.0,
    source_encoding: DownloadEncodingOption = SubtitleDownloadEncoding.UTF8,
    allow_network: Annotated[
        bool,
        typer.Option(help="Permit OpenSubtitles network requests."),
    ] = False,
    sync_audio: Annotated[
        bool,
        typer.Option(help="Align each downloaded SRT to its media speech activity."),
    ] = False,
    audio_track: Annotated[
        int | None,
        typer.Option("--audio-track", min=0, help="Absolute audio stream index."),
    ] = None,
    sync_search_seconds: Annotated[
        float,
        typer.Option(min=0, help="Maximum absolute audio-sync offset to search."),
    ] = 30.0,
    minimum_sync_score: Annotated[
        float,
        typer.Option(min=0, max=1, help="Minimum speech activity match score."),
    ] = 0.45,
    minimum_sync_margin: Annotated[
        float,
        typer.Option(min=0, max=1, help="Minimum margin over another sync offset."),
    ] = 0.05,
    as_json: Annotated[bool, typer.Option("--json", help="Write machine-readable output.")] = False,
) -> None:
    """Acquire checked subtitles for a film or series directory."""
    try:
        policy = ProviderNetworkPolicy(
            allow_network=allow_network,
            timeout_seconds=timeout,
            maximum_response_bytes=max_bytes,
        )
        limits = AcquisitionRequestLimits(
            max_candidates=max_candidates,
            max_download_bytes=max_bytes,
        )
        provider = opensubtitles_from_environment(policy=policy)
        report = acquire_directory_subtitles(
            provider,
            directory,
            language=language,
            output_directory=output_directory,
            state_path=state,
            recursive=recursive,
            maximum_media_files=max_files,
            subtype=subtype,
            limits=limits,
            source_encoding=source_encoding,
            sync_audio=sync_audio,
            audio_stream_index=audio_track,
            audio_search_us=round(sync_search_seconds * 1_000_000),
            minimum_sync_score=minimum_sync_score,
            minimum_sync_margin=minimum_sync_margin,
        )
    except (LingoMuxError, ValueError) as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(code=1) from error

    incomplete = report.failed_count > 0 or report.ambiguous_count > 0
    if as_json:
        typer.echo(report.model_dump_json(indent=2))
    else:
        accepted = sum(item.status in {"accepted", "resumed"} for item in report.items)
        typer.echo(f"state       {report.state_path}")
        typer.echo(f"downloaded  {report.downloaded_count}")
        typer.echo(f"kept        {accepted}")
        typer.echo(f"ambiguous   {report.ambiguous_count}")
        typer.echo(f"failed      {report.failed_count}")
        for item in report.items:
            if item.reason is not None:
                typer.echo(f"{item.status:11} {Path(item.media_path).name}: {item.reason}")
    if incomplete:
        raise typer.Exit(code=1)


@app.command("review")
def review_subtitle(
    media: InputFile,
    subtitle: InputFile,
    language: Annotated[
        str,
        typer.Option("--language", "-l", help="BCP 47 subtitle language."),
    ] = "und",
    port: Annotated[
        int,
        typer.Option(min=0, max=65_535, help="Loopback port. Zero selects a free port."),
    ] = 0,
    open_browser: Annotated[
        bool,
        typer.Option("--open/--no-open", help="Open the review page in the default browser."),
    ] = True,
) -> None:
    """Edit an SRT beside local video in a loopback browser UI."""
    try:
        server = create_review_server(
            media,
            subtitle,
            language=language,
            port=port,
        )
    except (LingoMuxError, OSError, ValueError) as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(code=1) from error
    url = review_server_url(server)
    typer.echo(f"review      {url}")
    typer.echo("stop        press Ctrl+C")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        typer.echo("stopped")
    finally:
        server.server_close()


@app.command("ui")
def open_studio(
    workspace: Annotated[
        Path | None,
        typer.Option(
            "--workspace",
            "-w",
            exists=True,
            file_okay=False,
            dir_okay=True,
            readable=True,
            resolve_path=True,
            help="Directory containing media and subtitle files.",
        ),
    ] = None,
    port: Annotated[
        int,
        typer.Option(min=0, max=65_535, help="Loopback port. Zero selects a free port."),
    ] = 0,
    open_browser: Annotated[
        bool,
        typer.Option("--open/--no-open", help="Open the local app in the default browser."),
    ] = True,
) -> None:
    """Open the local app for guided subtitle workflows and all CLI tools."""
    selected_workspace = workspace or Path.cwd()
    try:
        group = cast(TyperGroup, get_command(app))
        catalog = build_command_catalog(group, excluded=frozenset({"mobile", "ui"}))
        server = create_studio_server(selected_workspace, catalog, port=port)
    except (LingoMuxError, OSError, ValueError) as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(code=1) from error
    url = studio_server_url(server)
    typer.echo(f"studio      {url}")
    typer.echo(f"workspace   {selected_workspace.resolve()}")
    typer.echo("stop        press Ctrl+C")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        typer.echo("stopped")
    finally:
        server.server_close()


@app.command("mobile")
def open_mobile_studio(
    ssh_destination: Annotated[
        str,
        typer.Option("--ssh", help="SSH destination for the computer, such as user@computer."),
    ],
    workspace: Annotated[
        Path | None,
        typer.Option(
            "--workspace",
            "-w",
            exists=True,
            file_okay=False,
            dir_okay=True,
            readable=True,
            resolve_path=True,
            help="Directory containing media and subtitle files.",
        ),
    ] = None,
    port: Annotated[
        int,
        typer.Option(min=0, max=65_535, help="Computer loopback port. Zero selects a free port."),
    ] = 0,
    phone_port: Annotated[
        int | None,
        typer.Option(min=1, max=65_535, help="Phone loopback port. Defaults to the computer port."),
    ] = None,
) -> None:
    """Control the local Studio from a phone through an SSH tunnel."""
    selected_workspace = workspace or Path.cwd()
    try:
        group = cast(TyperGroup, get_command(app))
        catalog = build_command_catalog(group, excluded=frozenset({"mobile", "ui"}))
        server = create_studio_server(
            selected_workspace,
            catalog,
            port=port,
            allowed_loopback_ports=(
                frozenset({phone_port}) if phone_port is not None else frozenset()
            ),
        )
        _host, desktop_port = cast(tuple[str, int], server.server_address)
        plan = build_mobile_studio_plan(
            desktop_port=desktop_port,
            launch_token=server.studio_state.sessions.launch_token,
            ssh_destination=ssh_destination,
            phone_port=phone_port,
        )
    except (LingoMuxError, OSError, ValueError) as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(code=1) from error
    typer.echo(f"phone       {plan.phone_url}")
    typer.echo(f"tunnel      {plan.tunnel_command}")
    typer.echo(f"workspace   {selected_workspace.resolve()}")
    typer.echo("security    keep the tunnel and phone URL private")
    typer.echo("stop        press Ctrl+C")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        typer.echo("stopped")
    finally:
        server.server_close()


@app.command("inspect")
def inspect_media(
    media: InputFile,
    as_json: Annotated[bool, typer.Option("--json", help="Write machine-readable output.")] = False,
) -> None:
    """List the streams and chapters in a media file."""
    try:
        report = probe_media(media)
    except LingoMuxError as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(code=1) from error

    if as_json:
        typer.echo(report.model_dump_json(indent=2))
        return
    _write_media_report(report)


def _write_media_report(report: MediaReport) -> None:
    typer.echo(f"file       {report.path}")
    typer.echo(f"format     {report.format_long_name or report.format_name}")
    duration = (
        f"{report.duration_seconds:.3f} seconds"
        if report.duration_seconds is not None
        else "unknown"
    )
    typer.echo(f"duration   {duration}")
    typer.echo(f"streams    {len(report.streams)}")
    typer.echo()
    typer.echo("index  type        codec         language  flags     title")
    for stream in report.streams:
        flags = ",".join(
            name
            for name, enabled in (("default", stream.is_default), ("forced", stream.is_forced))
            if enabled
        )
        typer.echo(
            f"{stream.index:<6} {stream.kind:<11} {stream.codec:<13} "
            f"{stream.language:<9} {flags or '-':<9} {stream.title or '-'}"
        )
    if report.chapters:
        typer.echo()
        typer.echo(f"chapters   {len(report.chapters)}")


@app.command("lint")
def lint_subtitle(
    subtitle: InputFile,
    language: Annotated[
        str,
        typer.Option("--language", "-l", help="BCP 47 language tag for the subtitle."),
    ] = "und",
    as_json: Annotated[bool, typer.Option("--json", help="Write machine-readable output.")] = False,
    strict: Annotated[bool, typer.Option(help="Treat warnings as a failing result.")] = False,
    profile_id: Annotated[
        str | None,
        typer.Option(
            "--profile",
            help="Named thresholds: general, broadcast, or streaming.",
        ),
    ] = None,
) -> None:
    """Check an SRT file for timing, layout, and language problems."""
    try:
        document = read_srt(subtitle, language=language)
        profile = (
            get_lint_profile(profile_id, language=document.language)
            if profile_id is not None
            else None
        )
        report = lint_document(document, profile=profile)
    except LingoMuxError as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(code=1) from error

    if as_json:
        payload = report.model_dump(mode="json")
        payload["error_count"] = report.error_count
        payload["warning_count"] = report.warning_count
        payload["profile"] = profile_id or "default"
        typer.echo(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        for issue in report.issues:
            cue = f" cue {issue.cue_id}" if issue.cue_id is not None else ""
            typer.echo(f"{issue.severity.value:<7} {issue.code:<20}{cue}: {issue.message}")
        typer.echo(
            f"{report.cue_count} cues, {report.error_count} errors, {report.warning_count} warnings"
        )

    has_warnings = any(issue.severity is Severity.WARNING for issue in report.issues)
    if report.error_count or (strict and has_warnings):
        raise typer.Exit(code=2)


@app.command("extract")
def extract_subtitle_track(
    media: InputFile,
    track: Annotated[int, typer.Option("--track", "-t", min=0, help="Absolute stream index.")],
    output: OutputFile,
    overwrite: Annotated[bool, typer.Option(help="Replace an existing output file.")] = False,
) -> None:
    """Extract an embedded text subtitle as UTF-8 SRT."""
    try:
        result = extract_subtitle(
            media,
            stream_index=track,
            output=output,
            overwrite=overwrite,
        )
    except LingoMuxError as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(code=1) from error
    typer.echo(result)


@app.command("validate")
def validate_embedded_subtitle(
    media: InputFile,
    track: Annotated[int, typer.Option("--track", "-t", min=0, help="Absolute stream index.")],
    language: Annotated[
        str | None,
        typer.Option("--language", "-l", help="Override the embedded BCP 47 language tag."),
    ] = None,
    strict: Annotated[bool, typer.Option(help="Treat warnings as a failing result.")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Write machine-readable output.")] = False,
) -> None:
    """Extract and check one embedded text subtitle track."""
    try:
        report = validate_subtitle_track(
            media,
            stream_index=track,
            language=language,
            strict=strict,
        )
    except LingoMuxError as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(code=1) from error

    if as_json:
        typer.echo(report.model_dump_json(indent=2))
    else:
        typer.echo(f"track       {report.stream_index}")
        typer.echo(f"codec       {report.codec}")
        typer.echo(f"language    {report.language}")
        typer.echo(f"subtype     {report.subtype.value}")
        for issue in report.lint.issues:
            cue = f" cue {issue.cue_id}" if issue.cue_id is not None else ""
            typer.echo(f"{issue.severity.value:<7} {issue.code:<20}{cue}: {issue.message}")
        typer.echo(f"result      {'passed' if report.passed else 'failed'}")

    if not report.passed:
        raise typer.Exit(code=2)


@app.command("style")
def style_subtitle(
    subtitle: InputFile,
    output: OutputFile,
    language: Annotated[
        str,
        typer.Option("--language", "-l", help="BCP 47 language tag for the subtitle."),
    ] = "und",
    font_name: Annotated[str, typer.Option(help="Preferred playback font family.")] = "Arial",
    font_size: Annotated[
        float,
        typer.Option(min=8, max=200, help="ASS font size in script resolution units."),
    ] = 48.0,
    primary_color: Annotated[
        str,
        typer.Option(help="Text color as #RRGGBB or #RRGGBBAA."),
    ] = "#FFFFFF",
    outline_color: Annotated[
        str,
        typer.Option(help="Outline color as #RRGGBB or #RRGGBBAA."),
    ] = "#000000",
    background_color: Annotated[
        str,
        typer.Option(help="Shadow or box color as #RRGGBB or #RRGGBBAA."),
    ] = "#00000080",
    bold: Annotated[bool, typer.Option(help="Prefer bold text.")] = False,
    italic: Annotated[bool, typer.Option(help="Prefer italic text.")] = False,
    underline: Annotated[bool, typer.Option(help="Prefer underlined text.")] = False,
    strikeout: Annotated[bool, typer.Option(help="Prefer struck-out text.")] = False,
    scale_x: Annotated[float, typer.Option(min=10, max=500, help="Horizontal font scale.")] = 100,
    scale_y: Annotated[float, typer.Option(min=10, max=500, help="Vertical font scale.")] = 100,
    spacing: Annotated[float, typer.Option(min=-50, max=50, help="Character spacing.")] = 0,
    angle: Annotated[float, typer.Option(min=-360, max=360, help="Text rotation angle.")] = 0,
    opaque_box: Annotated[
        bool,
        typer.Option(help="Draw an opaque background box using the background color."),
    ] = False,
    outline: Annotated[
        float,
        typer.Option(min=0, max=10, help="Outline thickness."),
    ] = 2.0,
    shadow: Annotated[
        float,
        typer.Option(min=0, max=10, help="Shadow depth."),
    ] = 0.0,
    alignment: Annotated[
        int,
        typer.Option(min=1, max=9, help="ASS numpad alignment, 2 is bottom center."),
    ] = 2,
    margin_left: Annotated[int, typer.Option(min=0, max=2_000)] = 80,
    margin_right: Annotated[int, typer.Option(min=0, max=2_000)] = 80,
    margin_vertical: Annotated[int, typer.Option(min=0, max=2_000)] = 60,
    resolution_width: Annotated[
        int,
        typer.Option(min=16, max=16_384, help="ASS script width."),
    ] = 1_920,
    resolution_height: Annotated[
        int,
        typer.Option(min=16, max=16_384, help="ASS script height."),
    ] = 1_080,
    wrap_style: Annotated[
        int,
        typer.Option(min=0, max=3, help="ASS line wrapping mode."),
    ] = 0,
    overwrite: Annotated[bool, typer.Option(help="Replace an existing ASS file.")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Write machine-readable output.")] = False,
) -> None:
    """Convert SRT, ASS, SSA, or WebVTT to styled ASS."""
    try:
        document = read_subtitle(subtitle, language=language)
        style = AssStyle(
            font_name=font_name,
            font_size=font_size,
            primary_color=primary_color,
            outline_color=outline_color,
            background_color=background_color,
            bold=bold,
            italic=italic,
            underline=underline,
            strikeout=strikeout,
            scale_x=scale_x,
            scale_y=scale_y,
            spacing=spacing,
            angle=angle,
            opaque_box=opaque_box,
            outline=outline,
            shadow=shadow,
            alignment=alignment,
            margin_left=margin_left,
            margin_right=margin_right,
            margin_vertical=margin_vertical,
            play_resolution_x=resolution_width,
            play_resolution_y=resolution_height,
            wrap_style=wrap_style,
        )
        result = write_ass(
            document,
            output,
            style=style,
            overwrite=overwrite,
            inputs=(subtitle,),
        )
    except (LingoMuxError, ValueError) as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(code=1) from error

    if as_json:
        typer.echo(
            json.dumps(
                {"output": str(result), "language": document.language, "style": style.model_dump()},
                indent=2,
            )
        )
        return
    typer.echo(f"wrote       {result}")
    typer.echo(f"font        {style.font_name} {style.font_size:g}")
    typer.echo(f"alignment   {style.alignment}")
    typer.echo("player note soft-subtitle styles can be overridden by playback settings")


@app.command("auto-burn")
def auto_burn_subtitle(
    media: InputFile,
    language: Annotated[str, typer.Option("--language", "-l", help="Wanted BCP 47 language.")],
    subtitle: Annotated[
        Path | None,
        typer.Option(
            exists=True,
            file_okay=True,
            dir_okay=False,
            readable=True,
            resolve_path=True,
            help="Use this subtitle instead of automatic selection.",
        ),
    ] = None,
    output: Annotated[
        Path | None,
        typer.Option(
            "--output",
            "-o",
            file_okay=True,
            dir_okay=False,
            resolve_path=True,
            help="Output video. Defaults to LANGUAGE.hardsub.mkv beside the input.",
        ),
    ] = None,
    title: Annotated[str | None, typer.Option(help="Film or series title override.")] = None,
    year: Annotated[int | None, typer.Option(min=1878, max=9999)] = None,
    season: Annotated[int | None, typer.Option(min=0)] = None,
    episode: Annotated[int | None, typer.Option(min=0)] = None,
    source_language: Annotated[
        str | None,
        typer.Option(
            "--from",
            help=(
                "Source subtitle language for offline translation. Embedded tracks can be detected."
            ),
        ),
    ] = None,
    search_local: Annotated[
        bool,
        typer.Option("--local/--no-local", help="Search beside the media first."),
    ] = True,
    search_embedded: Annotated[
        bool,
        typer.Option("--embedded/--no-embedded", help="Check embedded text subtitles."),
    ] = True,
    allow_network: Annotated[
        bool,
        typer.Option(help="Permit OpenSubtitles requests when no local source matches."),
    ] = False,
    save_subtitle: Annotated[
        bool,
        typer.Option(
            "--save-subtitle/--temporary-subtitle",
            help="Keep an accepted provider subtitle beside the media for later runs.",
        ),
    ] = True,
    offline_translation: Annotated[
        bool,
        typer.Option(
            "--offline-translation/--no-offline-translation",
            help="Use installed Argos packages when no target subtitle is found.",
        ),
    ] = True,
    whisper_fallback: Annotated[
        bool,
        typer.Option(
            "--whisper/--no-whisper",
            help="Transcribe media when no usable text subtitle exists.",
        ),
    ] = False,
    speech_engine: Annotated[
        Literal["auto", "whisper", "faster-whisper"],
        typer.Option(help="Speech engine used by the automatic fallback."),
    ] = "auto",
    whisper_model: Annotated[
        str,
        typer.Option(help="Cached speech model, or auto to select an installed model."),
    ] = "auto",
    whisper_model_directory: Annotated[
        Path | None,
        typer.Option(
            file_okay=False,
            dir_okay=True,
            resolve_path=True,
            help="Whisper model cache directory.",
        ),
    ] = None,
    whisper_device: Annotated[
        str | None,
        typer.Option(help="Whisper device such as cpu or cuda."),
    ] = None,
    whisper_threads: Annotated[
        int,
        typer.Option(min=0, help="CPU threads used by Whisper, zero is automatic."),
    ] = 0,
    faster_compute_type: Annotated[
        str,
        typer.Option(help="faster-whisper compute type such as default, int8, or float16."),
    ] = "default",
    allow_model_download: Annotated[
        bool,
        typer.Option(help="Permit Whisper to download a missing model."),
    ] = False,
    model_inventory: Annotated[
        Path | None,
        typer.Option(
            "--model-inventory",
            exists=True,
            file_okay=True,
            dir_okay=False,
            readable=True,
            resolve_path=True,
            help="Model records used by automatic speech or translation fallbacks.",
        ),
    ] = None,
    sync_audio: Annotated[
        bool,
        typer.Option(help="Align a downloaded SRT to media speech activity."),
    ] = False,
    audio_track: Annotated[
        int | None,
        typer.Option("--audio-track", min=0, help="Absolute audio stream index for sync."),
    ] = None,
    sync_search_seconds: Annotated[
        float,
        typer.Option(min=0, help="Maximum absolute audio-sync offset to search."),
    ] = 30.0,
    minimum_sync_score: Annotated[
        float,
        typer.Option(min=0, max=1, help="Minimum speech activity match score."),
    ] = 0.45,
    minimum_sync_margin: Annotated[
        float,
        typer.Option(min=0, max=1, help="Minimum margin over another sync offset."),
    ] = 0.05,
    max_candidates: Annotated[int, typer.Option(min=1, max=1_000)] = 50,
    max_bytes: Annotated[int, typer.Option(min=1, max=100_000_000)] = 20_000_000,
    network_timeout: Annotated[
        float,
        typer.Option(min=1, max=300, help="Provider request timeout in seconds."),
    ] = 30.0,
    video_track: Annotated[
        int | None,
        typer.Option("--video-track", "-t", min=0, help="Absolute video stream index."),
    ] = None,
    font_name: Annotated[
        str,
        typer.Option("--font-name", "-f", help="Subtitle font family."),
    ] = "Arial",
    font_size: Annotated[
        float,
        typer.Option("--font-size", "-s", min=8, max=200, help="ASS font size."),
    ] = 48.0,
    primary_color: Annotated[
        str,
        typer.Option(help="Text color as #RRGGBB or #RRGGBBAA."),
    ] = "#FFFFFF",
    outline_color: Annotated[
        str,
        typer.Option(help="Outline color as #RRGGBB or #RRGGBBAA."),
    ] = "#000000",
    background_color: Annotated[
        str,
        typer.Option(help="Shadow or box color as #RRGGBB or #RRGGBBAA."),
    ] = "#00000080",
    bold: Annotated[bool, typer.Option(help="Use bold text.")] = False,
    italic: Annotated[bool, typer.Option(help="Use italic text.")] = False,
    underline: Annotated[bool, typer.Option(help="Use underlined text.")] = False,
    strikeout: Annotated[bool, typer.Option(help="Use struck-out text.")] = False,
    scale_x: Annotated[float, typer.Option(min=10, max=500)] = 100,
    scale_y: Annotated[float, typer.Option(min=10, max=500)] = 100,
    spacing: Annotated[float, typer.Option(min=-50, max=50)] = 0,
    angle: Annotated[float, typer.Option(min=-360, max=360)] = 0,
    opaque_box: Annotated[
        bool,
        typer.Option(help="Draw a background box using the background color."),
    ] = False,
    outline: Annotated[float, typer.Option(min=0, max=10)] = 2.0,
    shadow: Annotated[float, typer.Option(min=0, max=10)] = 0.0,
    alignment: Annotated[
        int,
        typer.Option("--alignment", "-a", min=1, max=9, help="ASS numpad alignment."),
    ] = 2,
    margin_left: Annotated[int, typer.Option(min=0, max=2_000)] = 80,
    margin_right: Annotated[int, typer.Option(min=0, max=2_000)] = 80,
    margin_vertical: Annotated[
        int,
        typer.Option("--margin-vertical", "-m", min=0, max=2_000),
    ] = 60,
    resolution_width: Annotated[int, typer.Option(min=16, max=16_384)] = 1_920,
    resolution_height: Annotated[int, typer.Option(min=16, max=16_384)] = 1_080,
    wrap_style: Annotated[int, typer.Option(min=0, max=3)] = 0,
    fonts_directory: Annotated[
        Path | None,
        typer.Option(
            "--fonts-dir",
            exists=True,
            file_okay=False,
            dir_okay=True,
            readable=True,
            resolve_path=True,
            help="Directory containing fonts for libass.",
        ),
    ] = None,
    video_encoder: Annotated[
        str,
        typer.Option(help="Video encoder: auto, libx264, libx265, or h264_nvenc."),
    ] = "auto",
    audio_encoder: Annotated[
        str,
        typer.Option(help="Audio encoder: auto, copy, or aac."),
    ] = "auto",
    audio_bit_rate: Annotated[str, typer.Option(help="AAC bit rate such as 192k.")] = "192k",
    preset: Annotated[
        str | None,
        typer.Option(help="Software speed preset or NVENC p1 through p7 preset."),
    ] = None,
    crf: Annotated[
        int | None,
        typer.Option(min=0, max=51, help="Video quality, where lower values retain more detail."),
    ] = None,
    pixel_format: Annotated[
        str,
        typer.Option(help="Pixel format: yuv420p, yuv420p10le, or auto."),
    ] = "yuv420p",
    threads: Annotated[int, typer.Option(min=0, help="Video encoder threads, zero is auto.")] = 0,
    quick: Annotated[
        bool,
        typer.Option("--quick/--quality", "-q", help="Prefer speed or higher encoding quality."),
    ] = True,
    verify_seconds: Annotated[
        float,
        typer.Option(min=0, help="Decode this many output seconds after encoding."),
    ] = 2.0,
    timeout: Annotated[
        float,
        typer.Option(min=1, help="Maximum encoding runtime in seconds."),
    ] = 21_600.0,
    overwrite: Annotated[bool, typer.Option(help="Replace an existing output file.")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Write machine-readable output.")] = False,
) -> None:
    """Find or build a subtitle with local tools, then hard-sub it."""
    try:
        model_records = (
            read_model_inventory(model_inventory).models if model_inventory is not None else ()
        )
        policy = ProviderNetworkPolicy(
            allow_network=allow_network,
            timeout_seconds=network_timeout,
            maximum_response_bytes=max_bytes,
        )

        def provider_factory() -> SubtitleAcquisitionProvider:
            return opensubtitles_from_environment(policy=policy)

        def translation_provider_factory() -> ArgosProvider:
            return ArgosProvider()

        style = AssStyle(
            font_name=font_name,
            font_size=font_size,
            primary_color=primary_color,
            outline_color=outline_color,
            background_color=background_color,
            bold=bold,
            italic=italic,
            underline=underline,
            strikeout=strikeout,
            scale_x=scale_x,
            scale_y=scale_y,
            spacing=spacing,
            angle=angle,
            opaque_box=opaque_box,
            outline=outline,
            shadow=shadow,
            alignment=alignment,
            margin_left=margin_left,
            margin_right=margin_right,
            margin_vertical=margin_vertical,
            play_resolution_x=resolution_width,
            play_resolution_y=resolution_height,
            wrap_style=wrap_style,
        )
        result = burn_automatically(
            media,
            language=language,
            subtitle=subtitle,
            output=output,
            provider_factory=provider_factory if allow_network else None,
            translation_provider_factory=(
                translation_provider_factory if offline_translation else None
            ),
            source_language=source_language,
            whisper_fallback=whisper_fallback,
            speech_engine=speech_engine,
            whisper_model=whisper_model,
            whisper_model_directory=whisper_model_directory,
            whisper_device=whisper_device,
            whisper_threads=whisper_threads,
            faster_compute_type=faster_compute_type,
            allow_model_download=allow_model_download,
            model_records=model_records,
            search_local=search_local,
            search_embedded=search_embedded,
            title=title,
            year=year,
            season=season,
            episode=episode,
            request_limits=AcquisitionRequestLimits(
                max_candidates=max_candidates,
                max_download_bytes=max_bytes,
            ),
            save_provider_subtitle=save_subtitle,
            sync_audio=sync_audio,
            audio_stream_index=audio_track,
            audio_search_us=round(sync_search_seconds * 1_000_000),
            minimum_sync_score=minimum_sync_score,
            minimum_sync_margin=minimum_sync_margin,
            video_stream_index=video_track,
            style=style,
            fonts_directory=fonts_directory,
            video_encoder=video_encoder,
            audio_encoder=audio_encoder,
            audio_bit_rate=audio_bit_rate,
            preset=preset,
            crf=crf,
            pixel_format=pixel_format,
            threads=threads,
            quick=quick,
            verify_seconds=verify_seconds,
            timeout_seconds=timeout,
            overwrite=overwrite,
        )
    except (LingoMuxError, ValueError) as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(code=1) from error

    if as_json:
        typer.echo(result.model_dump_json(indent=2))
        return
    typer.echo(f"wrote      {result.output}")
    typer.echo(f"subtitle   {result.selection.source}: {result.selection.detail}")
    if result.saved_subtitle is not None:
        typer.echo(f"saved      {result.saved_subtitle}")
    typer.echo(f"video      {result.burn.video_encoder}, {result.burn.preset}")
    typer.echo(f"cues       {result.burn.cue_count}, language {result.language}")
    if result.subtitle_fit.media_duration_seconds is not None:
        typer.echo(
            f"timeline   {result.subtitle_fit.last_cue_seconds:.2f} of "
            f"{result.subtitle_fit.media_duration_seconds:.2f} seconds"
        )
    typer.echo(f"find time  {result.timings.subtitle_seconds:.2f} seconds")
    typer.echo(f"encode     {result.timings.encoding_seconds:.2f} seconds")
    typer.echo(f"total      {result.timings.total_seconds:.2f} seconds")


@app.command("burn")
def burn_subtitle_track(
    media: InputFile,
    subtitle: InputFile,
    output: OutputFile,
    language: Annotated[
        str,
        typer.Option("--language", "-l", help="BCP 47 language tag for the subtitle."),
    ] = "und",
    video_track: Annotated[
        int | None,
        typer.Option("--video-track", "-t", min=0, help="Absolute video stream index."),
    ] = None,
    font_name: Annotated[
        str,
        typer.Option("--font-name", "-f", help="Subtitle font family."),
    ] = "Arial",
    font_size: Annotated[
        float,
        typer.Option("--font-size", "-s", min=8, max=200, help="ASS font size."),
    ] = 48.0,
    primary_color: Annotated[
        str,
        typer.Option(help="Text color as #RRGGBB or #RRGGBBAA."),
    ] = "#FFFFFF",
    outline_color: Annotated[
        str,
        typer.Option(help="Outline color as #RRGGBB or #RRGGBBAA."),
    ] = "#000000",
    background_color: Annotated[
        str,
        typer.Option(help="Shadow or box color as #RRGGBB or #RRGGBBAA."),
    ] = "#00000080",
    bold: Annotated[bool, typer.Option(help="Use bold text.")] = False,
    italic: Annotated[bool, typer.Option(help="Use italic text.")] = False,
    underline: Annotated[bool, typer.Option(help="Use underlined text.")] = False,
    strikeout: Annotated[bool, typer.Option(help="Use struck-out text.")] = False,
    scale_x: Annotated[float, typer.Option(min=10, max=500)] = 100,
    scale_y: Annotated[float, typer.Option(min=10, max=500)] = 100,
    spacing: Annotated[float, typer.Option(min=-50, max=50)] = 0,
    angle: Annotated[float, typer.Option(min=-360, max=360)] = 0,
    opaque_box: Annotated[
        bool,
        typer.Option(help="Draw a background box using the background color."),
    ] = False,
    outline: Annotated[float, typer.Option(min=0, max=10)] = 2.0,
    shadow: Annotated[float, typer.Option(min=0, max=10)] = 0.0,
    alignment: Annotated[
        int,
        typer.Option("--alignment", "-a", min=1, max=9, help="ASS numpad alignment."),
    ] = 2,
    margin_left: Annotated[int, typer.Option(min=0, max=2_000)] = 80,
    margin_right: Annotated[int, typer.Option(min=0, max=2_000)] = 80,
    margin_vertical: Annotated[
        int,
        typer.Option("--margin-vertical", "-m", min=0, max=2_000),
    ] = 60,
    resolution_width: Annotated[int, typer.Option(min=16, max=16_384)] = 1_920,
    resolution_height: Annotated[int, typer.Option(min=16, max=16_384)] = 1_080,
    wrap_style: Annotated[int, typer.Option(min=0, max=3)] = 0,
    fonts_directory: Annotated[
        Path | None,
        typer.Option(
            "--fonts-dir",
            exists=True,
            file_okay=False,
            dir_okay=True,
            readable=True,
            resolve_path=True,
            help="Directory containing fonts for libass.",
        ),
    ] = None,
    video_encoder: Annotated[
        str,
        typer.Option(help="Video encoder: libx264, libx265, or h264_nvenc."),
    ] = "libx264",
    audio_encoder: Annotated[
        str,
        typer.Option(help="Audio encoder: auto, copy, or aac."),
    ] = "auto",
    audio_bit_rate: Annotated[str, typer.Option(help="AAC bit rate such as 192k.")] = "192k",
    preset: Annotated[
        str | None,
        typer.Option(help="Software speed preset or NVENC p1 through p7 preset."),
    ] = None,
    crf: Annotated[
        int | None,
        typer.Option(min=0, max=51, help="Video quality, where lower values retain more detail."),
    ] = None,
    pixel_format: Annotated[
        str,
        typer.Option(help="Pixel format: yuv420p, yuv420p10le, or auto."),
    ] = "yuv420p",
    threads: Annotated[int, typer.Option(min=0, help="Video encoder threads, zero is auto.")] = 0,
    quick: Annotated[
        bool,
        typer.Option("--quick", "-q", help="Select a fast preset and quality value 23."),
    ] = False,
    verify_seconds: Annotated[
        float,
        typer.Option(min=0, help="Decode this many output seconds after encoding."),
    ] = 2.0,
    timeout: Annotated[
        float,
        typer.Option(min=1, help="Maximum encoding runtime in seconds."),
    ] = 21_600.0,
    overwrite: Annotated[bool, typer.Option(help="Replace an existing output file.")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Write machine-readable output.")] = False,
) -> None:
    """Burn a subtitle into video with one command."""
    try:
        style = AssStyle(
            font_name=font_name,
            font_size=font_size,
            primary_color=primary_color,
            outline_color=outline_color,
            background_color=background_color,
            bold=bold,
            italic=italic,
            underline=underline,
            strikeout=strikeout,
            scale_x=scale_x,
            scale_y=scale_y,
            spacing=spacing,
            angle=angle,
            opaque_box=opaque_box,
            outline=outline,
            shadow=shadow,
            alignment=alignment,
            margin_left=margin_left,
            margin_right=margin_right,
            margin_vertical=margin_vertical,
            play_resolution_x=resolution_width,
            play_resolution_y=resolution_height,
            wrap_style=wrap_style,
        )
        result = burn_subtitle(
            media,
            subtitle,
            output=output,
            language=language,
            video_stream_index=video_track,
            style=style,
            fonts_directory=fonts_directory,
            video_encoder=video_encoder,
            audio_encoder=audio_encoder,
            audio_bit_rate=audio_bit_rate,
            preset=preset,
            crf=crf,
            pixel_format=pixel_format,
            threads=threads,
            quick=quick,
            verify_seconds=verify_seconds,
            timeout_seconds=timeout,
            overwrite=overwrite,
        )
    except (LingoMuxError, ValueError) as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(code=1) from error

    if as_json:
        typer.echo(result.model_dump_json(indent=2))
        return
    typer.echo(f"wrote      {result.output}")
    typer.echo(f"video      stream {result.video_stream_index}, {result.video_encoder}")
    quality_label = "CQ" if result.video_encoder == "h264_nvenc" else "CRF"
    typer.echo(f"quality    {result.preset}, {quality_label} {result.crf}")
    typer.echo(f"audio      {result.audio_encoder}")
    typer.echo(f"subtitle   {result.cue_count} cues, {result.language}")
    typer.echo(f"style      {result.style.font_name} {result.style.font_size:g}")
    typer.echo(f"verified   {result.verification.decoded_seconds:g} decoded seconds")


@app.command("mux")
def mux_subtitle_track(
    media: InputFile,
    subtitle: InputFile,
    output: OutputFile,
    language: Annotated[
        str,
        typer.Option("--language", "-l", help="BCP 47 tag for the new track."),
    ],
    title: Annotated[str, typer.Option(help="Player-visible name for the new track.")],
    default_track: Annotated[
        bool,
        typer.Option("--default", help="Mark the new track as default."),
    ] = False,
    forced: Annotated[bool, typer.Option(help="Mark the new track as forced.")] = False,
    overwrite: Annotated[bool, typer.Option(help="Replace an existing output file.")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Write machine-readable output.")] = False,
) -> None:
    """Add an SRT, ASS, SSA, or WebVTT track to a new media file."""
    try:
        result = mux_subtitle(
            media,
            subtitle,
            output=output,
            language=language,
            title=title,
            default=default_track,
            forced=forced,
            overwrite=overwrite,
        )
    except LingoMuxError as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(code=1) from error
    if as_json:
        typer.echo(result.model_dump_json(indent=2))
    else:
        typer.echo(f"wrote      {result.output}")
        typer.echo(f"language   {result.language}")
        typer.echo(f"track      {result.title}")
        typer.echo(f"container  {result.container}")
        typer.echo(f"default    {'yes' if result.default else 'no'}")
        typer.echo(f"forced     {'yes' if result.forced else 'no'}")
        typer.echo("verified   stream inventory and subtitle metadata")


@app.command("verify")
def verify_media(
    source: InputFile,
    output: InputFile,
    language: Annotated[
        str,
        typer.Option("--language", "-l", help="Expected BCP 47 subtitle language."),
    ],
    title: Annotated[str, typer.Option(help="Expected subtitle track name.")],
    expected_subtitle: Annotated[
        Path | None,
        typer.Option(
            "--subtitle",
            exists=True,
            file_okay=True,
            dir_okay=False,
            readable=True,
            resolve_path=True,
            help="Expected SRT content for a round-trip check.",
        ),
    ] = None,
    default_track: Annotated[
        bool,
        typer.Option("--default", help="Expect the new track to be default."),
    ] = False,
    forced: Annotated[
        bool,
        typer.Option(help="Expect the new track to be forced."),
    ] = False,
    hash_media: Annotated[
        bool,
        typer.Option(help="Compare packet hashes for every original video and audio stream."),
    ] = False,
    decode_seconds: Annotated[
        float,
        typer.Option(min=0, help="Decode this many seconds of video and audio."),
    ] = 5.0,
    as_json: Annotated[bool, typer.Option("--json", help="Write machine-readable output.")] = False,
) -> None:
    """Check stream preservation, track metadata, packet hashes, and decoding."""
    try:
        report = verify_muxed_media(
            source,
            output,
            language=language,
            title=title,
            expected_subtitle=expected_subtitle,
            default=default_track,
            forced=forced,
            hash_media=hash_media,
            decode_seconds=decode_seconds,
        )
    except LingoMuxError as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(code=1) from error

    if as_json:
        payload = report.model_dump(mode="json")
        payload["passed"] = report.passed
        typer.echo(json.dumps(payload, indent=2))
    else:
        typer.echo(f"input streams    {report.input_stream_count}")
        typer.echo(f"output streams   {report.output_stream_count}")
        typer.echo(f"subtitle stream  {report.subtitle_stream_index}")
        typer.echo(f"packet hashes    {report.media_hashes_checked}")
        typer.echo(f"decoded          {report.decoded_seconds:g} seconds")
        for issue in report.issues:
            typer.echo(f"error {issue.code}: {issue.message}")
        typer.echo("result           passed" if report.passed else "result           failed")
    if not report.passed:
        raise typer.Exit(code=2)


@app.command("verify-manifest")
def verify_manifest_command(
    manifest: InputFile,
    verify_artifacts: Annotated[
        bool,
        typer.Option(
            "--verify-artifacts/--no-verify-artifacts",
            help="Check recorded artifact files and hashes.",
        ),
    ] = True,
    as_json: Annotated[bool, typer.Option("--json", help="Write machine-readable output.")] = False,
) -> None:
    """Check a pipeline manifest and its recorded artifacts."""
    report = verify_manifest(manifest, verify_artifacts=verify_artifacts)
    if as_json:
        payload = report.model_dump(mode="json")
        payload["passed"] = report.passed
        typer.echo(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        typer.echo(f"manifest   {report.manifest_path}")
        typer.echo(f"schema     {report.schema_version or 'unknown'}")
        typer.echo(
            f"artifacts  {report.artifact_files_checked} checked, "
            f"{report.artifact_hashes_checked} hashes, "
            f"{report.artifact_files_skipped} skipped"
        )
        typer.echo(f"tools      {report.tool_records_checked} checked")
        for issue in report.issues:
            typer.echo(f"error {issue.code}: {issue.message}")
        typer.echo("result     passed" if report.passed else "result     failed")
    if not report.passed:
        raise typer.Exit(code=2)


@app.command("migrate-manifest")
def migrate_manifest_command(
    manifest: InputFile,
    output: OutputFile,
    overwrite: Annotated[
        bool,
        typer.Option(help="Replace an existing migrated manifest."),
    ] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Write machine-readable output.")] = False,
) -> None:
    """Upgrade a completed version 3 manifest to version 4."""
    try:
        migrated = migrate_manifest_file(manifest, output, overwrite=overwrite)
    except LingoMuxError as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(code=1) from error

    if as_json:
        typer.echo(
            json.dumps(
                {
                    "source": str(manifest),
                    "output": str(output),
                    "from_schema_version": "3",
                    "to_schema_version": migrated.schema_version,
                    "operation": migrated.operation,
                    "stage_count": len(migrated.stages),
                },
                indent=2,
                ensure_ascii=False,
            )
        )
    else:
        typer.echo(f"source     {manifest}")
        typer.echo(f"output     {output}")
        typer.echo("schema     3 to 4")
        typer.echo(f"stages     {len(migrated.stages)}")
        typer.echo("result     migrated")


@app.command("translate")
def translate_subtitle(
    subtitle: InputFile,
    output: OutputFile,
    source_language: Annotated[
        str,
        typer.Option("--from", help="BCP 47 source language tag."),
    ],
    target_language: Annotated[
        str,
        typer.Option("--to", help="BCP 47 target language tag."),
    ],
    provider_name: Annotated[
        Literal["argos", "ollama"],
        typer.Option("--provider", help="Local translation provider."),
    ] = "ollama",
    model: Annotated[
        str | None,
        typer.Option(help="Installed Ollama model name. Not used by Argos."),
    ] = None,
    allow_network: Annotated[
        bool,
        typer.Option(help="Permit the request to the configured Ollama endpoint."),
    ] = False,
    model_inventory: Annotated[
        Path | None,
        typer.Option(
            "--model-inventory",
            exists=True,
            file_okay=True,
            dir_okay=False,
            readable=True,
            resolve_path=True,
            help="Versioned record for the selected translation model.",
        ),
    ] = None,
    base_url: Annotated[
        str,
        typer.Option(help="Ollama server URL."),
    ] = "http://127.0.0.1:11434",
    glossary_file: Annotated[
        Path | None,
        typer.Option(
            "--glossary",
            exists=True,
            file_okay=True,
            dir_okay=False,
            readable=True,
            resolve_path=True,
            help="JSON object containing preferred translations.",
        ),
    ] = None,
    register: Annotated[
        str,
        typer.Option(help="Requested dialogue register."),
    ] = "natural dialogue",
    batch_size: Annotated[
        int,
        typer.Option(min=1, max=100, help="Maximum cues sent in one request."),
    ] = 16,
    batch_characters: Annotated[
        int,
        typer.Option(
            "--max-batch-characters",
            min=1,
            help="Maximum cue text characters sent in one request.",
        ),
    ] = 12_000,
    batch_bytes: Annotated[
        int,
        typer.Option(
            "--max-batch-bytes",
            min=1,
            help="Maximum UTF-8 cue text bytes sent in one request.",
        ),
    ] = 48_000,
    context_cues: Annotated[
        int,
        typer.Option(min=0, max=20, help="Neighboring cues supplied as context."),
    ] = 3,
    timeout: Annotated[
        float,
        typer.Option(min=1, help="Provider request timeout in seconds."),
    ] = 120.0,
    overwrite: Annotated[bool, typer.Option(help="Replace an existing output file.")] = False,
) -> None:
    """Translate SRT cues through a local translation model."""
    if provider_name == "ollama" and not allow_network:
        typer.echo("error: translation requires --allow-network", err=True)
        raise typer.Exit(code=1)
    try:
        protected_inputs = (subtitle,) + ((glossary_file,) if glossary_file else ())
        prepare_output(output, inputs=protected_inputs, overwrite=overwrite, suffix=".srt")
        glossary = read_glossary(glossary_file) if glossary_file else {}
        document = read_srt(subtitle, language=source_language)
        source_lint = lint_document(document)
        if source_lint.error_count:
            raise LingoMuxError(
                f"Source subtitle has {source_lint.error_count} blocking lint errors"
            )
        if provider_name == "ollama" and model is None:
            raise ValueError("Ollama translation requires --model")
        if model_inventory is None:
            raise InvalidInputError("Translation requires --model-inventory")
        selected_model = "argos" if provider_name == "argos" else cast(str, model)
        model_record = require_selected_model(
            read_model_inventory(model_inventory).models,
            role="translation",
            name=selected_model,
        )
        if provider_name == "argos":
            provider = ArgosProvider()
        else:
            provider = OllamaProvider(
                model=selected_model,
                base_url=base_url,
                timeout_seconds=timeout,
            )
        translated = translate_document(
            document,
            provider,
            TranslationSettings(
                source_language=source_language,
                target_language=target_language,
                dialogue_register=register,
                glossary=glossary,
                max_batch_cues=batch_size,
                max_batch_characters=batch_characters,
                max_batch_bytes=batch_bytes,
                context_cues=context_cues,
            ),
        )
        translation_report = check_translation_integrity(
            document,
            translated,
            glossary=glossary,
        )
        if translation_report.error_count:
            raise LingoMuxError(
                f"Translation integrity failed: {translation_report.error_summary()}"
            )
        lint_report = lint_document(translated)
        if lint_report.error_count:
            raise LingoMuxError(
                f"Translated subtitle has {lint_report.error_count} blocking lint errors"
            )
        result = write_srt(
            translated,
            output,
            overwrite=overwrite,
            inputs=protected_inputs,
        )
    except (LingoMuxError, ValueError) as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(code=1) from error
    typer.echo(result)
    for issue in translation_report.issues:
        cue = f" cue {issue.cue_id}" if issue.cue_id else ""
        typer.echo(f"{issue.severity.value} {issue.code}{cue}: {issue.message}")
    typer.echo(
        f"translated {len(translated.cues)} cues with {provider.name}; "
        f"integrity found {translation_report.warning_count} warnings; "
        f"lint found {lint_report.warning_count} warnings"
    )
    typer.echo(
        f"model       {model_record.revision}, {model_record.sha256}, {model_record.license}"
    )


@app.command("transcribe")
def transcribe_media(
    media: InputFile,
    output: OutputFile,
    language: Annotated[
        str | None,
        typer.Option(
            "--language",
            "-l",
            help="Spoken BCP 47 language. Omit it to use Whisper detection.",
        ),
    ] = None,
    audio_track: Annotated[
        int | None,
        typer.Option("--audio-track", min=0, help="Absolute audio stream index."),
    ] = None,
    model: Annotated[
        str,
        typer.Option(help="Installed OpenAI Whisper model name."),
    ] = "turbo",
    model_inventory: Annotated[
        Path | None,
        typer.Option(
            "--model-inventory",
            exists=True,
            file_okay=True,
            dir_okay=False,
            readable=True,
            resolve_path=True,
            help="Versioned record for the selected speech model.",
        ),
    ] = None,
    model_directory: Annotated[
        Path | None,
        typer.Option(
            "--model-directory",
            file_okay=False,
            dir_okay=True,
            resolve_path=True,
            help="Whisper model cache directory.",
        ),
    ] = None,
    device: Annotated[
        str | None,
        typer.Option(help="Whisper device such as cpu, cuda, or mps."),
    ] = None,
    threads: Annotated[
        int,
        typer.Option(min=0, help="CPU inference threads. Zero keeps the Whisper default."),
    ] = 0,
    initial_prompt: Annotated[
        str | None,
        typer.Option(help="Names or terms that Whisper should expect in this media."),
    ] = None,
    allow_model_download: Annotated[
        bool,
        typer.Option(help="Permit Whisper to download a missing model."),
    ] = False,
    timeout: Annotated[
        float,
        typer.Option(min=1, help="Maximum transcription runtime in seconds."),
    ] = 21_600.0,
    overwrite: Annotated[bool, typer.Option(help="Replace an existing SRT file.")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Write machine-readable output.")] = False,
) -> None:
    """Create an SRT from a selected audio track with an installed Whisper CLI."""
    try:
        if model_inventory is None:
            raise InvalidInputError("Transcription requires --model-inventory")
        model_record = require_selected_model(
            read_model_inventory(model_inventory).models,
            role="speech-recognition",
            name=model,
        )
        report = transcribe_media_with_whisper(
            media,
            output=output,
            language=language,
            audio_stream_index=audio_track,
            model=model,
            model_directory=model_directory,
            device=device,
            threads=threads,
            initial_prompt=initial_prompt,
            allow_model_download=allow_model_download,
            timeout_seconds=timeout,
            overwrite=overwrite,
        )
    except LingoMuxError as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(code=1) from error

    if as_json:
        payload = report.model_dump(mode="json")
        payload["model_record"] = model_record.model_dump(mode="json")
        typer.echo(json.dumps(payload, indent=2))
        return
    typer.echo(f"output      {report.output}")
    typer.echo(f"language    {report.language}")
    typer.echo(f"audio track {report.audio_stream_index} ({report.audio_track_language})")
    typer.echo(f"model       {report.model} on {report.device}")
    typer.echo(
        f"model data  {model_record.revision}, {model_record.sha256}, {model_record.license}"
    )
    typer.echo(f"cues        {report.cue_count} ({report.warning_count} warnings)")
    for reason in report.selection_reasons:
        typer.echo(f"selection   {reason}")


@app.command("ocr")
def transcribe_bitmap_track(
    media: InputFile,
    output: OutputFile,
    language: Annotated[
        str,
        typer.Option("--language", "-l", help="BCP 47 language of the bitmap subtitles."),
    ],
    stream: Annotated[
        int | None,
        typer.Option("--stream", min=0, help="Absolute bitmap subtitle stream index."),
    ] = None,
    ocr_language: Annotated[
        str | None,
        typer.Option(help="Installed Tesseract language code, such as fas or eng."),
    ] = None,
    model_inventory: Annotated[
        Path | None,
        typer.Option(
            "--model-inventory",
            exists=True,
            file_okay=True,
            dir_okay=False,
            readable=True,
            resolve_path=True,
            help="Versioned record for the selected Tesseract language data.",
        ),
    ] = None,
    tesseract: Annotated[
        Path | None,
        typer.Option(
            exists=True,
            file_okay=True,
            dir_okay=False,
            resolve_path=True,
            help="Tesseract executable path.",
        ),
    ] = None,
    minimum_confidence: Annotated[
        float,
        typer.Option(min=0, max=1, help="Reject OCR text below this confidence."),
    ] = 0.35,
    page_segmentation_mode: Annotated[
        int,
        typer.Option("--psm", min=3, max=13, help="Tesseract page segmentation mode."),
    ] = 6,
    preprocess: Annotated[
        bool,
        typer.Option(help="Scale, increase contrast, and sharpen cue images."),
    ] = True,
    scale: Annotated[int, typer.Option(min=1, max=4, help="OCR image scale factor.")] = 2,
    contrast: Annotated[
        float,
        typer.Option(min=0.5, max=3, help="OCR image contrast multiplier."),
    ] = 1.4,
    overwrite: Annotated[bool, typer.Option(help="Replace an existing SRT file.")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Write machine-readable output.")] = False,
) -> None:
    """Convert a bitmap subtitle track to an editable SRT."""
    try:
        if model_inventory is None:
            raise InvalidInputError("The ocr command requires --model-inventory")
        inventory = read_model_inventory(model_inventory)
        report = transcribe_bitmap_subtitles(
            media,
            output=output,
            language=language,
            stream_index=stream,
            ocr_language=ocr_language,
            model_records=inventory.models,
            tesseract=tesseract,
            minimum_confidence=minimum_confidence,
            page_segmentation_mode=page_segmentation_mode,
            preprocess=preprocess,
            preprocess_settings=OcrPreprocessSettings(scale=scale, contrast=contrast),
            overwrite=overwrite,
        )
    except LingoMuxError as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(code=1) from error
    if as_json:
        typer.echo(report.model_dump_json(indent=2, exclude={"result"}))
        return
    typer.echo(f"wrote       {report.output}")
    typer.echo(f"stream      {report.stream_index} ({report.codec})")
    typer.echo(f"language    {report.language} ({report.ocr_language})")
    typer.echo(f"engine      {report.tesseract_version}")
    model_record = report.models[0]
    typer.echo(
        f"model data  {model_record.revision}, {model_record.sha256}, {model_record.license}"
    )
    typer.echo(f"cues        {report.cue_count} ({report.rejected_count} rejected)")


@app.command("transcribe-fast")
def transcribe_media_fast(
    media: InputFile,
    output: OutputFile,
    language: Annotated[
        str | None,
        typer.Option("--language", "-l", help="Spoken BCP 47 language. Omit for detection."),
    ] = None,
    audio_track: Annotated[
        int | None,
        typer.Option("--audio-track", min=0, help="Absolute audio stream index."),
    ] = None,
    model: Annotated[
        str, typer.Option(help="faster-whisper model name or local path.")
    ] = "large-v3",
    model_inventory: Annotated[
        Path | None,
        typer.Option(
            "--model-inventory",
            exists=True,
            file_okay=True,
            dir_okay=False,
            readable=True,
            resolve_path=True,
            help="Versioned record for the selected speech model.",
        ),
    ] = None,
    python_executable: Annotated[
        Path | None,
        typer.Option(
            "--python-executable",
            exists=True,
            file_okay=True,
            dir_okay=False,
            resolve_path=True,
            help="Python executable containing faster-whisper.",
        ),
    ] = None,
    model_directory: Annotated[
        Path | None,
        typer.Option(file_okay=False, dir_okay=True, resolve_path=True),
    ] = None,
    device: Annotated[
        str, typer.Option(help="Inference device such as auto, cuda, or cpu.")
    ] = "auto",
    compute_type: Annotated[
        str,
        typer.Option(help="CTranslate2 compute type such as default, float16, or int8."),
    ] = "default",
    threads: Annotated[int, typer.Option(min=0, help="CPU inference threads.")] = 0,
    beam_size: Annotated[int, typer.Option(min=1, max=20, help="Decoding beam size.")] = 5,
    initial_prompt: Annotated[
        str | None,
        typer.Option(help="Names or terms expected in this media."),
    ] = None,
    vad_filter: Annotated[bool, typer.Option(help="Filter non-speech regions.")] = True,
    condition_on_previous_text: Annotated[
        bool,
        typer.Option(help="Use earlier decoded text as context."),
    ] = True,
    minimum_word_confidence: Annotated[
        float,
        typer.Option(min=0, max=1, help="Report words below this confidence."),
    ] = 0.35,
    minimum_segment_confidence: Annotated[
        float,
        typer.Option(min=0, max=1, help="Report segments below this confidence."),
    ] = 0.35,
    maximum_no_speech_probability: Annotated[
        float,
        typer.Option(min=0, max=1, help="Report decoded text above this no-speech chance."),
    ] = 0.6,
    minimum_non_speech_seconds: Annotated[
        float,
        typer.Option(
            min=0.001,
            max=86_400,
            help="Report uncovered audio spans at least this long.",
        ),
    ] = 2.0,
    repeated_text_count: Annotated[
        int,
        typer.Option(min=2, max=100, help="Report this many repeated consecutive cues."),
    ] = 3,
    minimum_language_confidence: Annotated[
        float,
        typer.Option(
            min=0,
            max=1,
            help="Block automatic language detection below this confidence.",
        ),
    ] = 0.75,
    allow_model_download: Annotated[
        bool,
        typer.Option(help="Permit a missing model to be downloaded."),
    ] = False,
    timeout: Annotated[
        float,
        typer.Option(min=1, help="Maximum transcription runtime in seconds."),
    ] = 21_600.0,
    overwrite: Annotated[bool, typer.Option(help="Replace an existing SRT file.")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Write machine-readable output.")] = False,
) -> None:
    """Create an SRT with an installed faster-whisper Python package."""
    try:
        if model_inventory is None:
            raise InvalidInputError("Transcription requires --model-inventory")
        model_record = require_selected_model(
            read_model_inventory(model_inventory).models,
            role="speech-recognition",
            name=model,
        )
        report = transcribe_media_with_faster_whisper(
            media,
            output=output,
            language=language,
            audio_stream_index=audio_track,
            model=model,
            model_revision=model_record.revision,
            model_record=model_record,
            model_directory=model_directory,
            python_executable=python_executable,
            device=device,
            compute_type=compute_type,
            threads=threads,
            beam_size=beam_size,
            initial_prompt=initial_prompt,
            vad_filter=vad_filter,
            condition_on_previous_text=condition_on_previous_text,
            confidence_policy=AsrConfidencePolicy(
                minimum_word_confidence=minimum_word_confidence,
                minimum_segment_confidence=minimum_segment_confidence,
                maximum_no_speech_probability=maximum_no_speech_probability,
                minimum_non_speech_span_us=round(minimum_non_speech_seconds * 1_000_000),
                repeated_text_count=repeated_text_count,
            ),
            language_policy=SpeechLanguagePolicy(
                minimum_confidence=minimum_language_confidence,
            ),
            allow_model_download=allow_model_download,
            timeout_seconds=timeout,
            overwrite=overwrite,
        )
    except LingoMuxError as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(code=1) from error

    if as_json:
        payload = report.model_dump(mode="json", exclude={"result"})
        payload["model_record"] = model_record.model_dump(mode="json")
        typer.echo(json.dumps(payload, indent=2))
        return
    typer.echo(f"output      {report.output}")
    if report.language_decision is not None:
        decision = report.language_decision
        if decision.override is not None:
            typer.echo(f"language    {report.language} (override {decision.override})")
        else:
            typer.echo(f"language    {report.language} ({decision.confidence or 0:.1%} detected)")
    else:
        typer.echo(f"language    {report.language} ({report.language_probability or 0:.1%})")
    typer.echo(f"audio track {report.audio_stream_index} ({report.audio_track_language})")
    typer.echo(f"model       {report.model} on {report.device} {report.compute_type}")
    typer.echo(
        f"model data  {model_record.revision}, {model_record.sha256}, {model_record.license}"
    )
    typer.echo(
        f"engine      faster-whisper {report.package_version} on Python {report.python_version}"
    )
    typer.echo(
        f"cues        {report.cue_count}; words {report.word_count}; "
        f"timed {report.timed_word_coverage:.1%}"
    )
    if report.confidence_report is not None:
        confidence = report.confidence_report
        typer.echo(
            f"confidence  {confidence.issue_count} warnings; "
            f"{confidence.low_word_count}/{confidence.measured_word_count} low words; "
            f"{confidence.low_segment_count}/{confidence.measured_segment_count} low segments"
        )
        typer.echo(
            f"non-speech {confidence.non_speech_span_count} spans; "
            f"{confidence.non_speech_transcript_count} decoded; "
            f"repeats {confidence.repeated_text_run_count}"
        )


@app.command("transcribe-whisperx")
def transcribe_media_aligned(
    media: InputFile,
    output: OutputFile,
    language: Annotated[
        str | None,
        typer.Option("--language", "-l", help="Spoken BCP 47 language for alignment."),
    ] = None,
    audio_track: Annotated[
        int | None,
        typer.Option("--audio-track", min=0, help="Absolute audio stream index."),
    ] = None,
    model: Annotated[str, typer.Option(help="WhisperX speech model name.")] = "large-v3",
    alignment_model: Annotated[
        str | None,
        typer.Option(help="Alignment model name in the inventory."),
    ] = None,
    model_path: Annotated[
        Path | None,
        typer.Option(exists=True, file_okay=False, help="Local speech model directory."),
    ] = None,
    alignment_model_path: Annotated[
        Path | None,
        typer.Option(exists=True, file_okay=False, help="Local Wav2Vec2 model directory."),
    ] = None,
    model_inventory: Annotated[
        Path | None,
        typer.Option(
            "--model-inventory",
            exists=True,
            file_okay=True,
            dir_okay=False,
            readable=True,
            resolve_path=True,
            help="Versioned records for the speech and alignment models.",
        ),
    ] = None,
    python_executable: Annotated[
        Path | None,
        typer.Option(
            "--python-executable",
            exists=True,
            file_okay=True,
            dir_okay=False,
            resolve_path=True,
            help="Python executable containing WhisperX.",
        ),
    ] = None,
    model_directory: Annotated[
        Path | None,
        typer.Option(file_okay=False, dir_okay=True, resolve_path=True),
    ] = None,
    device: Annotated[str, typer.Option(help="Inference device such as cuda or cpu.")] = "cuda",
    compute_type: Annotated[
        str,
        typer.Option(help="Compute type: default, float16, float32, or int8."),
    ] = "float16",
    threads: Annotated[int, typer.Option(min=0, help="CPU inference threads.")] = 0,
    batch_size: Annotated[int, typer.Option(min=1, max=128, help="Inference batch size.")] = 8,
    initial_prompt: Annotated[
        str | None,
        typer.Option(help="Text to provide for the first decoding window."),
    ] = None,
    hotwords: Annotated[
        str | None,
        typer.Option(help="Rare names or technical terms expected in the audio."),
    ] = None,
    allow_model_download: Annotated[
        bool,
        typer.Option(help="Permit missing speech and alignment model downloads."),
    ] = False,
    timeout: Annotated[
        float,
        typer.Option(min=1, help="Maximum transcription runtime in seconds."),
    ] = 21_600.0,
    overwrite: Annotated[bool, typer.Option(help="Replace an existing SRT file.")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Write machine-readable output.")] = False,
) -> None:
    """Create a word-aligned SRT with an installed WhisperX package."""
    try:
        if alignment_model is None:
            raise InvalidInputError(
                "WhisperX requires --alignment-model for traceable model selection"
            )
        if model_inventory is None:
            raise InvalidInputError("WhisperX requires --model-inventory")
        if model_path is None or alignment_model_path is None or language is None:
            raise InvalidInputError(
                "WhisperX requires --model-path, --alignment-model-path, and --language "
                "to verify the selected model files"
            )
        inventory = read_model_inventory(model_inventory)
        model_record = require_selected_model(
            inventory.models,
            role="speech-recognition",
            name=model,
        )
        alignment_record = require_selected_model(
            inventory.models,
            role="alignment",
            name=alignment_model,
        )
        report = transcribe_media_with_whisperx(
            media,
            output=output,
            language=language,
            audio_stream_index=audio_track,
            model=model,
            model_revision=model_record.revision,
            alignment_model=alignment_model,
            model_artifact=(model_path, model_record),
            alignment_artifact=(alignment_model_path, alignment_record),
            model_directory=model_directory,
            python_executable=python_executable,
            device=device,
            compute_type=compute_type,
            threads=threads,
            batch_size=batch_size,
            initial_prompt=initial_prompt,
            hotwords=hotwords,
            allow_model_download=allow_model_download,
            timeout_seconds=timeout,
            overwrite=overwrite,
        )
    except LingoMuxError as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(code=1) from error

    if as_json:
        payload = report.model_dump(mode="json", exclude={"result"})
        payload["model_records"] = [
            model_record.model_dump(mode="json"),
            alignment_record.model_dump(mode="json"),
        ]
        typer.echo(json.dumps(payload, indent=2))
        return
    typer.echo(f"output      {report.output}")
    typer.echo(f"language    {report.language} ({report.language_probability or 0:.1%})")
    typer.echo(f"audio track {report.audio_stream_index} ({report.audio_track_language})")
    typer.echo(f"model       {report.model} on {report.device} {report.compute_type}")
    typer.echo(f"alignment   {report.alignment_model or 'language default'}")
    typer.echo(
        f"model data  {model_record.revision}, {model_record.sha256}, {model_record.license}"
    )
    typer.echo(
        "align data  "
        f"{alignment_record.revision}, {alignment_record.sha256}, {alignment_record.license}"
    )
    typer.echo(f"engine      WhisperX {report.package_version} on Python {report.python_version}")
    typer.echo(
        f"cues        {report.cue_count}; words {report.word_count}; "
        f"aligned {report.timed_word_coverage:.1%}"
    )


@app.command("speech")
def run_speech_pipeline(
    media: InputFile,
    output: OutputFile,
    source_language: Annotated[
        str,
        typer.Option("--from", help="BCP 47 spoken source language."),
    ],
    target_language: Annotated[
        str,
        typer.Option("--to", help="BCP 47 target subtitle language."),
    ],
    title: Annotated[str, typer.Option(help="Player-visible name for the new track.")],
    model: Annotated[str, typer.Option(help="Installed Ollama model name.")],
    whisper_model: Annotated[
        str,
        typer.Option("--whisper-model", help="Installed OpenAI Whisper model name."),
    ],
    allow_network: Annotated[
        bool,
        typer.Option(help="Permit the request to the configured Ollama endpoint."),
    ] = False,
    model_inventory: Annotated[
        Path | None,
        typer.Option(
            "--model-inventory",
            exists=True,
            file_okay=True,
            dir_okay=False,
            readable=True,
            resolve_path=True,
            help="Versioned JSON records for the speech and translation models.",
        ),
    ] = None,
    transcription_output: Annotated[
        Path | None,
        typer.Option(
            "--transcription-output",
            file_okay=True,
            dir_okay=False,
            resolve_path=True,
            help="Source SRT path. Defaults next to the MKV output.",
        ),
    ] = None,
    subtitle_output: Annotated[
        Path | None,
        typer.Option(
            "--subtitle-output",
            file_okay=True,
            dir_okay=False,
            resolve_path=True,
            help="Translated SRT path. Defaults next to the MKV output.",
        ),
    ] = None,
    audio_track: Annotated[
        int | None,
        typer.Option("--audio-track", min=0, help="Absolute audio stream index."),
    ] = None,
    whisper_model_directory: Annotated[
        Path | None,
        typer.Option(
            "--whisper-model-directory",
            "--model-directory",
            file_okay=False,
            dir_okay=True,
            resolve_path=True,
            help="Whisper model cache directory.",
        ),
    ] = None,
    whisper_device: Annotated[
        str | None,
        typer.Option("--whisper-device", "--device", help="Whisper inference device."),
    ] = None,
    whisper_threads: Annotated[
        int,
        typer.Option(
            "--whisper-threads",
            "--threads",
            min=0,
            help="CPU inference threads. Zero keeps the Whisper default.",
        ),
    ] = 0,
    whisper_initial_prompt: Annotated[
        str | None,
        typer.Option(
            "--whisper-initial-prompt",
            "--initial-prompt",
            help="Names or terms that Whisper should expect in this media.",
        ),
    ] = None,
    allow_model_download: Annotated[
        bool,
        typer.Option(help="Permit Whisper to download a missing model."),
    ] = False,
    whisper_timeout: Annotated[
        float,
        typer.Option("--whisper-timeout", min=1, help="Maximum transcription runtime."),
    ] = 21_600.0,
    base_url: Annotated[str, typer.Option(help="Ollama server URL.")] = "http://127.0.0.1:11434",
    timeout: Annotated[
        float,
        typer.Option(min=1, help="Provider request timeout in seconds."),
    ] = 120.0,
    glossary_file: Annotated[
        Path | None,
        typer.Option(
            "--glossary",
            exists=True,
            file_okay=True,
            dir_okay=False,
            readable=True,
            resolve_path=True,
            help="JSON object containing preferred translations.",
        ),
    ] = None,
    register: Annotated[
        str, typer.Option(help="Requested dialogue register.")
    ] = "natural dialogue",
    batch_size: Annotated[
        int,
        typer.Option(min=1, max=100, help="Maximum cues sent in one request."),
    ] = 16,
    batch_characters: Annotated[
        int,
        typer.Option(
            "--max-batch-characters",
            min=1,
            help="Maximum cue text characters sent in one request.",
        ),
    ] = 12_000,
    batch_bytes: Annotated[
        int,
        typer.Option(
            "--max-batch-bytes",
            min=1,
            help="Maximum UTF-8 cue text bytes sent in one request.",
        ),
    ] = 48_000,
    context_cues: Annotated[
        int,
        typer.Option(min=0, max=20, help="Neighboring cues supplied as context."),
    ] = 3,
    default_track: Annotated[
        bool,
        typer.Option("--default", help="Mark the new track as default."),
    ] = False,
    forced: Annotated[bool, typer.Option(help="Mark the new track as forced.")] = False,
    hash_media: Annotated[
        bool,
        typer.Option(help="Compare packet hashes for original video and audio streams."),
    ] = True,
    decode_seconds: Annotated[
        float,
        typer.Option(min=0, help="Decode this many seconds of the finished media."),
    ] = 5.0,
    overwrite: Annotated[bool, typer.Option(help="Replace existing output artifacts.")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Write machine-readable output.")] = False,
) -> None:
    """Transcribe speech, translate it, and add a checked soft subtitle track."""
    if not allow_network:
        typer.echo("error: the speech command requires --allow-network", err=True)
        raise typer.Exit(code=1)
    try:
        if model_inventory is None:
            raise InvalidInputError("The speech command requires --model-inventory")
        inventory = read_model_inventory(model_inventory)
        normalized_source = normalize_language_tag(source_language).replace("-", ".")
        transcription_target = transcription_output or output.with_suffix(
            f".{normalized_source}.srt"
        )
        subtitle_target = subtitle_output or output.with_suffix(".srt")
        protected_inputs = (media,) + ((glossary_file,) if glossary_file else ())
        prepare_output(output, inputs=protected_inputs, overwrite=overwrite, suffix=".mkv")
        prepare_output(
            transcription_target,
            inputs=protected_inputs,
            overwrite=overwrite,
            suffix=".srt",
        )
        prepare_output(
            subtitle_target,
            inputs=protected_inputs,
            overwrite=overwrite,
            suffix=".srt",
        )
        glossary = read_glossary(glossary_file) if glossary_file else {}
        provider = OllamaProvider(
            model=model,
            base_url=base_url,
            timeout_seconds=timeout,
        )
        result = run_speech_subtitle_pipeline(
            media,
            output=output,
            transcription_output=transcription_target,
            subtitle_output=subtitle_target,
            source_language=source_language,
            target_language=target_language,
            title=title,
            provider=provider,
            provider_model=model,
            whisper_model=whisper_model,
            settings=TranslationSettings(
                source_language=source_language,
                target_language=target_language,
                dialogue_register=register,
                glossary=glossary,
                max_batch_cues=batch_size,
                max_batch_characters=batch_characters,
                max_batch_bytes=batch_bytes,
                context_cues=context_cues,
            ),
            model_records=inventory.models,
            audio_stream_index=audio_track,
            whisper_model_directory=whisper_model_directory,
            whisper_device=whisper_device,
            whisper_threads=whisper_threads,
            whisper_initial_prompt=whisper_initial_prompt,
            allow_whisper_model_download=allow_model_download,
            whisper_timeout_seconds=whisper_timeout,
            overwrite=overwrite,
            hash_media_streams=hash_media,
            decode_seconds=decode_seconds,
            default=default_track,
            forced=forced,
        )
    except (LingoMuxError, ValueError) as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(code=1) from error

    if as_json:
        typer.echo(result.model_dump_json(indent=2))
        return
    typer.echo(f"media         {result.media_output}")
    typer.echo(f"transcription {result.transcription_output}")
    typer.echo(f"subtitle      {result.subtitle_output}")
    typer.echo(
        f"audio track   {result.transcription.audio_stream_index} "
        f"({result.transcription.audio_track_language})"
    )
    typer.echo(f"whisper       {result.whisper_model}")
    typer.echo(f"translation   {result.provider_name}, {result.provider_model}")
    typer.echo(f"integrity     {result.translation_quality.warning_count} warnings")
    typer.echo(f"lint          {result.lint.warning_count} warnings")
    typer.echo(f"hashes        {result.verification.media_hashes_checked} media streams")
    typer.echo("result        passed")


@app.command("plan")
def plan_media_pipeline(
    media: InputFile,
    target_language: Annotated[
        str,
        typer.Option("--to", help="BCP 47 target language tag."),
    ],
    source_language: Annotated[
        str | None,
        typer.Option("--from", help="Preferred source subtitle language."),
    ] = None,
    source_track: Annotated[
        int | None,
        typer.Option("--source-track", min=0, help="Use this absolute subtitle stream index."),
    ] = None,
    target_subtype: Annotated[
        SubtitleSubtype,
        typer.Option(
            "--target-subtype",
            help="Required target track type: full, forced, sdh, commentary, lyrics, or signs.",
        ),
    ] = SubtitleSubtype.FULL_DIALOGUE,
    as_json: Annotated[bool, typer.Option("--json", help="Write machine-readable output.")] = False,
) -> None:
    """Inspect a media file and show the proposed subtitle pipeline."""
    try:
        plan = plan_pipeline(
            media,
            target_language=target_language,
            source_language=source_language,
            source_stream_index=source_track,
            target_subtype=target_subtype,
        )
    except LingoMuxError as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(code=1) from error

    if as_json:
        typer.echo(plan.model_dump_json(indent=2))
        return
    typer.echo(f"target     {plan.target_language} ({plan.target_subtype.value})")
    source_subtype = f" ({plan.source_subtype.value})" if plan.source_subtype else ""
    typer.echo(f"source     {plan.source_kind}{source_subtype}")
    if plan.source_stream_index is not None:
        typer.echo(f"stream     {plan.source_stream_index}")
    typer.echo(f"output     {plan.output or 'no new file'}")
    typer.echo()
    for step in plan.steps:
        network = " network" if step.network else ""
        typer.echo(f"{step.status:<8} {step.name:<12} {step.detail}{network}")
    if not plan.ready_to_run:
        typer.echo()
        typer.echo("The plan requires a pipeline stage that is not implemented yet.")


@app.command("sync")
def sync_subtitle_to_reference(
    reference: InputFile,
    candidate: InputFile,
    output: OutputFile,
    language: Annotated[
        str,
        typer.Option("--language", "-l", help="BCP 47 language tag for both subtitles."),
    ] = "und",
    minimum_anchors: Annotated[
        int,
        typer.Option(min=2, help="Minimum matching text cues required."),
    ] = 3,
    minimum_coverage: Annotated[
        float,
        typer.Option(min=0.0, max=1.0, help="Minimum fraction of cues with text anchors."),
    ] = 0.1,
    maximum_residual_ms: Annotated[
        int,
        typer.Option(min=0, help="Maximum accepted p95 anchor residual in milliseconds."),
    ] = 750,
    overwrite: Annotated[bool, typer.Option(help="Replace an existing output file.")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Write machine-readable output.")] = False,
    include_anchors: Annotated[
        bool,
        typer.Option(help="Include sampled cue IDs and times in JSON output."),
    ] = False,
) -> None:
    """Align an SRT file to a known-timed SRT using matching text cues."""
    try:
        prepare_output(
            output,
            inputs=(reference, candidate),
            overwrite=overwrite,
            suffix=".srt",
        )
        reference_document = read_srt(reference, language=language)
        candidate_document = read_srt(candidate, language=language)
        aligned, report = align_to_reference(
            reference_document,
            candidate_document,
            minimum_anchors=minimum_anchors,
            minimum_coverage=minimum_coverage,
            maximum_p95_residual_us=maximum_residual_ms * 1_000,
        )
        result = write_srt(
            aligned,
            output,
            overwrite=overwrite,
            inputs=(reference, candidate),
        )
    except LingoMuxError as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(code=1) from error
    if as_json:
        payload = report.model_dump(mode="json")
        if not include_anchors:
            payload.pop("sampled_anchors", None)
        payload["output"] = str(result)
        typer.echo(json.dumps(payload, indent=2))
    else:
        typer.echo(f"wrote       {result}")
        typer.echo(f"mode        {report.mode}")
        typer.echo(f"scale       {report.scale:.8f}")
        typer.echo(f"offset      {report.offset_us / 1_000:.0f} ms")
        typer.echo(f"anchors     {report.anchor_count} ({report.coverage:.1%} coverage)")
        typer.echo(f"p95 error   {report.p95_residual_us / 1_000:.0f} ms")
        typer.echo(f"dropped     {report.dropped_cue_count} cues before media start")
        typer.echo(f"clipped     {report.clipped_cue_count} cues at media start")


@app.command("sync-audio")
def sync_subtitle_to_media_audio(
    media: InputFile,
    subtitle: InputFile,
    output: OutputFile,
    language: Annotated[
        str,
        typer.Option("--language", "-l", help="BCP 47 language tag for audio selection."),
    ] = "und",
    audio_track: Annotated[
        int | None,
        typer.Option("--audio-track", min=0, help="Absolute audio stream index."),
    ] = None,
    window_ms: Annotated[
        int,
        typer.Option(min=10, max=5_000, help="Speech activity window in milliseconds."),
    ] = 100,
    minimum_rms: Annotated[
        float,
        typer.Option(min=0, max=1, help="Minimum normalized RMS treated as speech."),
    ] = 0.015,
    padding_ms: Annotated[
        int,
        typer.Option(min=0, help="Subtitle activity padding in milliseconds."),
    ] = 100,
    search_seconds: Annotated[
        float,
        typer.Option(min=0, help="Maximum absolute offset to search."),
    ] = 30.0,
    ambiguity_seconds: Annotated[
        float,
        typer.Option(min=0.01, help="Distance used to compare competing offsets."),
    ] = 1.0,
    minimum_score: Annotated[
        float,
        typer.Option(min=0, max=1, help="Minimum speech activity F1 score."),
    ] = 0.45,
    minimum_margin: Annotated[
        float,
        typer.Option(min=0, max=1, help="Minimum score margin over another offset."),
    ] = 0.05,
    overwrite: Annotated[bool, typer.Option(help="Replace an existing output file.")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Write machine-readable output.")] = False,
) -> None:
    """Align an SRT to speech activity in a media audio track."""
    try:
        report = synchronize_subtitle_to_audio(
            media,
            subtitle,
            output=output,
            language=language,
            audio_stream_index=audio_track,
            window_us=window_ms * 1_000,
            minimum_rms=minimum_rms,
            subtitle_padding_us=padding_ms * 1_000,
            search_us=round(search_seconds * 1_000_000),
            ambiguity_radius_us=round(ambiguity_seconds * 1_000_000),
            minimum_score=minimum_score,
            minimum_margin=minimum_margin,
            overwrite=overwrite,
        )
    except LingoMuxError as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(code=1) from error
    if as_json:
        typer.echo(report.model_dump_json(indent=2))
        return
    typer.echo(f"wrote       {report.output}")
    typer.echo(f"audio track {report.audio_stream_index} ({report.audio_track_language})")
    typer.echo(f"offset      {report.alignment.offset_us / 1_000:.0f} ms")
    typer.echo(
        f"score       {report.alignment.score:.3f} "
        f"(margin {report.alignment.confidence_margin:.3f})"
    )
    typer.echo(f"cues        {report.cue_count} ({report.warning_count} warnings)")


@app.command("run")
def run_pipeline(
    media: InputFile,
    output: OutputFile,
    source_language: Annotated[
        str,
        typer.Option("--from", help="BCP 47 source subtitle language."),
    ],
    target_language: Annotated[
        str,
        typer.Option("--to", help="BCP 47 target subtitle language."),
    ],
    title: Annotated[str, typer.Option(help="Player-visible name for the new track.")],
    model: Annotated[str, typer.Option(help="Installed Ollama model name.")],
    source_track: Annotated[
        int | None,
        typer.Option("--source-track", min=0, help="Use this absolute subtitle stream index."),
    ] = None,
    default_track: Annotated[
        bool,
        typer.Option("--default", help="Mark the new track as default."),
    ] = False,
    forced: Annotated[
        bool,
        typer.Option(help="Mark the new track as forced."),
    ] = False,
    allow_network: Annotated[
        bool,
        typer.Option(help="Permit the request to the configured Ollama endpoint."),
    ] = False,
    model_inventory: Annotated[
        Path | None,
        typer.Option(
            "--model-inventory",
            exists=True,
            file_okay=True,
            dir_okay=False,
            readable=True,
            resolve_path=True,
            help="Versioned record for the selected translation model.",
        ),
    ] = None,
    subtitle_output: Annotated[
        Path | None,
        typer.Option(
            "--subtitle-output",
            file_okay=True,
            dir_okay=False,
            resolve_path=True,
            help="Translated SRT path. Defaults next to the MKV output.",
        ),
    ] = None,
    manifest_output: Annotated[
        Path | None,
        typer.Option(
            "--manifest-output",
            file_okay=True,
            dir_okay=False,
            resolve_path=True,
            help="Job manifest path. Defaults next to the MKV output.",
        ),
    ] = None,
    state: Annotated[
        Path | None,
        typer.Option(
            "--state",
            file_okay=True,
            dir_okay=False,
            resolve_path=True,
            help="Verified-stage checkpoint. Defaults next to the MKV output.",
        ),
    ] = None,
    base_url: Annotated[str, typer.Option(help="Ollama server URL.")] = "http://127.0.0.1:11434",
    glossary_file: Annotated[
        Path | None,
        typer.Option(
            "--glossary",
            exists=True,
            file_okay=True,
            dir_okay=False,
            readable=True,
            resolve_path=True,
            help="JSON object containing preferred translations.",
        ),
    ] = None,
    register: Annotated[
        str, typer.Option(help="Requested dialogue register.")
    ] = "natural dialogue",
    batch_size: Annotated[
        int,
        typer.Option(min=1, max=100, help="Maximum cues sent in one request."),
    ] = 16,
    batch_characters: Annotated[
        int,
        typer.Option(
            "--max-batch-characters",
            min=1,
            help="Maximum cue text characters sent in one request.",
        ),
    ] = 12_000,
    batch_bytes: Annotated[
        int,
        typer.Option(
            "--max-batch-bytes",
            min=1,
            help="Maximum UTF-8 cue text bytes sent in one request.",
        ),
    ] = 48_000,
    context_cues: Annotated[
        int,
        typer.Option(min=0, max=20, help="Neighboring cues supplied as context."),
    ] = 3,
    timeout: Annotated[
        float,
        typer.Option(min=1, help="Provider request timeout in seconds."),
    ] = 120.0,
    hash_media: Annotated[
        bool,
        typer.Option(help="Compare packet hashes for original video and audio streams."),
    ] = True,
    hash_artifacts: Annotated[
        bool,
        typer.Option(help="Record SHA-256 file hashes in the job manifest."),
    ] = True,
    manifest_path_privacy: Annotated[
        ManifestPathMode,
        typer.Option(
            "--manifest-path-privacy",
            help="Store absolute paths, relative names, or salted path identities.",
        ),
    ] = ManifestPathMode.ABSOLUTE,
    decode_seconds: Annotated[
        float,
        typer.Option(min=0, help="Decode this many seconds of the finished media."),
    ] = 5.0,
    overwrite: Annotated[bool, typer.Option(help="Replace existing output artifacts.")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Write machine-readable output.")] = False,
) -> None:
    """Run the embedded text subtitle pipeline and record a job manifest."""
    if not allow_network:
        typer.echo("error: the run command requires --allow-network", err=True)
        raise typer.Exit(code=1)
    subtitle_target = subtitle_output or output.with_suffix(".srt")
    manifest_target = manifest_output or output.with_suffix(".lingomux.json")
    try:
        if model_inventory is None:
            raise InvalidInputError("The run command requires --model-inventory")
        inventory = read_model_inventory(model_inventory)
        protected_inputs = (media,) + ((glossary_file,) if glossary_file else ())
        prepare_output(output, inputs=protected_inputs, overwrite=overwrite, suffix=".mkv")
        prepare_output(
            subtitle_target,
            inputs=protected_inputs,
            overwrite=overwrite,
            suffix=".srt",
        )
        prepare_output(
            manifest_target,
            inputs=protected_inputs,
            overwrite=overwrite,
            suffix=".json",
        )
        glossary = read_glossary(glossary_file) if glossary_file else {}
        provider = OllamaProvider(
            model=model,
            base_url=base_url,
            timeout_seconds=timeout,
        )
        result = run_embedded_subtitle_pipeline(
            media,
            output=output,
            subtitle_output=subtitle_target,
            manifest_output=manifest_target,
            source_language=source_language,
            target_language=target_language,
            title=title,
            provider=provider,
            model_name=model,
            settings=TranslationSettings(
                source_language=source_language,
                target_language=target_language,
                dialogue_register=register,
                glossary=glossary,
                max_batch_cues=batch_size,
                max_batch_characters=batch_characters,
                max_batch_bytes=batch_bytes,
                context_cues=context_cues,
            ),
            model_records=inventory.models,
            checkpoint_output=state,
            source_stream_index=source_track,
            overwrite=overwrite,
            hash_media_streams=hash_media,
            hash_artifacts=hash_artifacts,
            manifest_path_privacy=manifest_path_privacy,
            decode_seconds=decode_seconds,
            default=default_track,
            forced=forced,
        )
    except (LingoMuxError, ValueError) as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(code=1) from error

    if as_json:
        typer.echo(result.model_dump_json(indent=2))
        return
    typer.echo(f"media       {result.media_output}")
    typer.echo(f"subtitle    {result.subtitle_output}")
    typer.echo(f"manifest    {result.manifest_output}")
    typer.echo(f"resumed     {'yes' if result.resumed else 'no'}")
    typer.echo(f"integrity   {result.translation_quality.warning_count} warnings")
    typer.echo(f"lint        {result.lint.warning_count} warnings")
    typer.echo(f"hashes      {result.verification.media_hashes_checked} media streams")
    typer.echo("result      passed")
