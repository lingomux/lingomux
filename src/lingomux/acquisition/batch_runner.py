from __future__ import annotations

import time
from collections.abc import Sequence
from pathlib import Path
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_serializer,
    model_validator,
)

from lingomux.acquisition.batch import (
    BatchAcquisitionItem,
    BatchAcquisitionPlan,
    plan_directory_acquisition,
)
from lingomux.acquisition.provider import (
    AcquisitionRequestLimits,
    NormalizedLanguage,
    ProviderId,
    SubtitleAcquisitionProvider,
)
from lingomux.acquisition.workflow import SubtitleAcquisitionReport, acquire_media_subtitle
from lingomux.errors import (
    InvalidInputError,
    LingoMuxError,
    RetryableProviderError,
    sanitize_external_text,
)
from lingomux.paths import prepare_output, promote_outputs, temporary_sibling
from lingomux.subtitles import SubtitleSubtype, read_subtitle

MAXIMUM_BATCH_STATE_BYTES = 20_000_000


def _freeze_sequence(value: Sequence[object]) -> Sequence[object]:
    return tuple(value)


ImmutableOutputPaths = Annotated[Sequence[str], AfterValidator(_freeze_sequence)]
ImmutableRunItems = Annotated[
    Sequence["BatchAcquisitionOutcome"],
    Field(max_length=10_000),
    AfterValidator(_freeze_sequence),
]


class BatchAcquisitionOutcome(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    media_path: str = Field(min_length=1)
    status: Literal["pending", "downloaded", "accepted", "resumed", "ambiguous", "failed"]
    output_paths: ImmutableOutputPaths = Field(default_factory=tuple, validate_default=True)
    candidate_id: str | None = Field(default=None, min_length=1, max_length=256)
    attempt_count: int = Field(default=0, ge=0, le=10)
    reason: str | None = Field(default=None, min_length=1, max_length=2_000)

    @model_validator(mode="after")
    def validate_status_details(self) -> BatchAcquisitionOutcome:
        complete = self.status in {"downloaded", "accepted", "resumed"}
        blocked = self.status in {"ambiguous", "failed"}
        if complete != bool(self.output_paths):
            raise ValueError("completed batch outcome must name output paths")
        if blocked != (self.reason is not None):
            raise ValueError("blocked batch outcome must explain its reason")
        if self.status == "downloaded" and self.attempt_count < 1:
            raise ValueError("downloaded batch outcome must record an attempt")
        if self.status != "downloaded" and self.attempt_count != 0:
            raise ValueError("only downloaded batch outcomes can record attempts")
        if self.status != "downloaded" and self.candidate_id is not None:
            raise ValueError("only downloaded batch outcomes can name a candidate")
        return self

    @field_serializer("output_paths")
    def serialize_output_paths(self, value: Sequence[str]) -> list[str]:
        return list(value)


class BatchAcquisitionRun(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal[1] = 1
    provider_id: ProviderId
    directory: str = Field(min_length=1)
    output_directory: str | None = Field(default=None, min_length=1)
    state_path: str = Field(min_length=1)
    language: NormalizedLanguage
    recursive: bool
    items: ImmutableRunItems = Field(default_factory=tuple, validate_default=True)

    @property
    def completed_count(self) -> int:
        return sum(item.status in {"downloaded", "accepted", "resumed"} for item in self.items)

    @property
    def downloaded_count(self) -> int:
        return sum(item.status == "downloaded" for item in self.items)

    @property
    def failed_count(self) -> int:
        return sum(item.status == "failed" for item in self.items)

    @property
    def ambiguous_count(self) -> int:
        return sum(item.status == "ambiguous" for item in self.items)

    @property
    def pending_count(self) -> int:
        return sum(item.status == "pending" for item in self.items)

    @field_serializer("items")
    def serialize_items(
        self, value: Sequence[BatchAcquisitionOutcome]
    ) -> list[BatchAcquisitionOutcome]:
        return list(value)


class _SearchPacer:
    def __init__(self, requests_per_minute: int | None) -> None:
        self._interval_seconds = (
            60.0 / requests_per_minute if requests_per_minute is not None else 0.0
        )
        self._last_request_at: float | None = None

    def wait(self) -> None:
        current = time.monotonic()
        if self._last_request_at is not None:
            remaining = self._interval_seconds - (current - self._last_request_at)
            if remaining > 0:
                time.sleep(remaining)
        self._last_request_at = time.monotonic()


def acquire_directory_subtitles(
    provider: SubtitleAcquisitionProvider,
    directory: Path,
    *,
    language: str,
    output_directory: Path | None = None,
    state_path: Path | None = None,
    recursive: bool = True,
    maximum_media_files: int = 10_000,
    subtype: SubtitleSubtype = SubtitleSubtype.FULL_DIALOGUE,
    limits: AcquisitionRequestLimits | None = None,
    sync_audio: bool = False,
    audio_stream_index: int | None = None,
    audio_search_us: int = 30_000_000,
    minimum_sync_score: float = 0.45,
    minimum_sync_margin: float = 0.05,
) -> BatchAcquisitionRun:
    plan = plan_directory_acquisition(
        directory,
        language=language,
        output_directory=output_directory,
        recursive=recursive,
        maximum_media_files=maximum_media_files,
    )
    identity = provider.identity
    target_state = (
        state_path.resolve() if state_path is not None else _default_state_path(plan).resolve()
    )
    previous = _read_batch_state(target_state)
    if previous is not None:
        _validate_previous_scope(previous, plan, provider_id=identity.provider_id)

    outcomes = _initial_outcomes(plan, previous)
    ready_count = sum(outcome.status == "pending" for outcome in outcomes.values())
    quota = identity.capabilities.quota_policy
    if quota.accounting == "static" and quota.downloads_per_day is not None:
        if ready_count > quota.downloads_per_day:
            raise InvalidInputError(
                f"Batch needs {ready_count} downloads, but provider policy allows "
                f"{quota.downloads_per_day} per day"
            )
    request_limits = limits or AcquisitionRequestLimits()
    pacer = _SearchPacer(quota.search_requests_per_minute if quota.accounting == "static" else None)

    current = _build_run(plan, identity.provider_id, target_state, outcomes)
    _write_batch_state(current, target_state)
    for item in plan.items:
        if outcomes[item.media_path].status != "pending":
            continue
        outcome = _acquire_item(
            provider,
            item,
            language=plan.language,
            subtype=subtype,
            limits=request_limits,
            pacer=pacer,
            sync_audio=sync_audio,
            audio_stream_index=audio_stream_index,
            audio_search_us=audio_search_us,
            minimum_sync_score=minimum_sync_score,
            minimum_sync_margin=minimum_sync_margin,
        )
        outcomes[item.media_path] = outcome
        current = _build_run(plan, identity.provider_id, target_state, outcomes)
        _write_batch_state(current, target_state)
    return current


def _default_state_path(plan: BatchAcquisitionPlan) -> Path:
    parent = Path(plan.output_directory or plan.directory)
    return parent / f".lingomux-acquire-{plan.language}.json"


def _initial_outcomes(
    plan: BatchAcquisitionPlan,
    previous: BatchAcquisitionRun | None,
) -> dict[str, BatchAcquisitionOutcome]:
    previous_items = {item.media_path: item for item in previous.items} if previous else {}
    outcomes: dict[str, BatchAcquisitionOutcome] = {}
    for item in plan.items:
        if item.status == "accepted":
            outcomes[item.media_path] = BatchAcquisitionOutcome(
                media_path=item.media_path,
                status="accepted",
                output_paths=item.accepted_outputs,
            )
            continue
        if item.status == "ambiguous":
            outcomes[item.media_path] = BatchAcquisitionOutcome(
                media_path=item.media_path,
                status="ambiguous",
                reason=item.reason,
            )
            continue
        previous_item = previous_items.get(item.media_path)
        if previous_item is not None and previous_item.status in {
            "downloaded",
            "accepted",
            "resumed",
        }:
            valid_outputs = tuple(
                path
                for path in previous_item.output_paths
                if _valid_subtitle_output(Path(path), plan.language)
            )
            if valid_outputs:
                outcomes[item.media_path] = BatchAcquisitionOutcome(
                    media_path=item.media_path,
                    status="resumed",
                    output_paths=valid_outputs,
                )
                continue
        outcomes[item.media_path] = BatchAcquisitionOutcome(
            media_path=item.media_path,
            status="pending",
        )
    return outcomes


def _acquire_item(
    provider: SubtitleAcquisitionProvider,
    item: BatchAcquisitionItem,
    *,
    language: str,
    subtype: SubtitleSubtype,
    limits: AcquisitionRequestLimits,
    pacer: _SearchPacer,
    sync_audio: bool,
    audio_stream_index: int | None,
    audio_search_us: int,
    minimum_sync_score: float,
    minimum_sync_margin: float,
) -> BatchAcquisitionOutcome:
    output_directory = Path(item.output_directory)
    try:
        output_directory.mkdir(parents=True, exist_ok=True)
        report, attempts = _acquire_with_retry(
            provider,
            Path(item.media_path),
            output_directory=output_directory,
            language=language,
            title=item.identity.title,
            year=item.identity.year,
            season=item.identity.season,
            episode=item.identity.episode,
            subtype=subtype,
            limits=limits,
            pacer=pacer,
            sync_audio=sync_audio,
            audio_stream_index=audio_stream_index,
            audio_search_us=audio_search_us,
            minimum_sync_score=minimum_sync_score,
            minimum_sync_margin=minimum_sync_margin,
        )
    except (LingoMuxError, OSError, ValueError) as error:
        return BatchAcquisitionOutcome(
            media_path=item.media_path,
            status="failed",
            reason=sanitize_external_text(str(error)),
        )
    return BatchAcquisitionOutcome(
        media_path=item.media_path,
        status="downloaded",
        output_paths=(report.output,),
        candidate_id=report.candidate_id,
        attempt_count=attempts,
    )


def _acquire_with_retry(
    provider: SubtitleAcquisitionProvider,
    media: Path,
    *,
    output_directory: Path,
    language: str,
    title: str,
    year: int | None,
    season: int | None,
    episode: int | None,
    subtype: SubtitleSubtype,
    limits: AcquisitionRequestLimits,
    pacer: _SearchPacer,
    sync_audio: bool,
    audio_stream_index: int | None,
    audio_search_us: int,
    minimum_sync_score: float,
    minimum_sync_margin: float,
) -> tuple[SubtitleAcquisitionReport, int]:
    retry = provider.identity.capabilities.retry_policy
    delay = retry.initial_delay_seconds
    for attempt in range(1, retry.max_attempts + 1):
        pacer.wait()
        try:
            report = acquire_media_subtitle(
                provider,
                media,
                language=language,
                output_directory=output_directory,
                title=title,
                year=year,
                season=season,
                episode=episode,
                subtype=subtype,
                limits=limits,
                sync_audio=sync_audio,
                audio_stream_index=audio_stream_index,
                audio_search_us=audio_search_us,
                minimum_sync_score=minimum_sync_score,
                minimum_sync_margin=minimum_sync_margin,
            )
        except RetryableProviderError:
            if attempt == retry.max_attempts:
                raise
            if delay > 0:
                time.sleep(delay)
            delay = min(retry.maximum_delay_seconds, delay * 2)
            continue
        return report, attempt
    raise AssertionError("acquisition retry loop did not return or raise")


def _valid_subtitle_output(path: Path, language: str) -> bool:
    try:
        return bool(read_subtitle(path, language=language).cues)
    except (LingoMuxError, OSError):
        return False


def _build_run(
    plan: BatchAcquisitionPlan,
    provider_id: str,
    state_path: Path,
    outcomes: dict[str, BatchAcquisitionOutcome],
) -> BatchAcquisitionRun:
    return BatchAcquisitionRun(
        provider_id=provider_id,
        directory=plan.directory,
        output_directory=plan.output_directory,
        state_path=str(state_path),
        language=plan.language,
        recursive=plan.recursive,
        items=[outcomes[item.media_path] for item in plan.items],
    )


def _validate_previous_scope(
    previous: BatchAcquisitionRun,
    plan: BatchAcquisitionPlan,
    *,
    provider_id: str,
) -> None:
    expected = (provider_id, plan.directory, plan.output_directory, plan.language, plan.recursive)
    actual = (
        previous.provider_id,
        previous.directory,
        previous.output_directory,
        previous.language,
        previous.recursive,
    )
    if actual != expected:
        raise InvalidInputError("Batch state belongs to different provider, paths, or options")


def _read_batch_state(path: Path) -> BatchAcquisitionRun | None:
    if not path.exists():
        return None
    try:
        if not path.is_file():
            raise InvalidInputError(f"Batch state path is not a file: {path}")
        size = path.stat().st_size
        if size > MAXIMUM_BATCH_STATE_BYTES:
            raise InvalidInputError(
                f"Batch state exceeds the {MAXIMUM_BATCH_STATE_BYTES} byte limit"
            )
        return BatchAcquisitionRun.model_validate_json(path.read_bytes())
    except InvalidInputError:
        raise
    except (OSError, ValidationError, ValueError) as error:
        raise InvalidInputError(f"Cannot read batch state: {path}") from error


def _write_batch_state(state: BatchAcquisitionRun, path: Path) -> None:
    target = prepare_output(path, overwrite=True, suffix=".json")
    temporary = temporary_sibling(target)
    try:
        temporary.write_text(state.model_dump_json(indent=2) + "\n", encoding="utf-8", newline="\n")
        promote_outputs(((temporary, target),), overwrite=True)
    except OSError as error:
        raise InvalidInputError(f"Cannot write batch state: {target}") from error
    finally:
        temporary.unlink(missing_ok=True)
