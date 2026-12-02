from collections.abc import Sequence
from pathlib import Path

import pytest

from lingomux.alignment.activity import WaveEnergyProfile, activity_profile
from lingomux.alignment.audio_sync import synchronize_subtitle_to_audio
from lingomux.errors import InvalidInputError
from lingomux.media.models import MediaReport, StreamInfo
from lingomux.process import CommandResult
from lingomux.stages import StageKind, StageRecord, StageState


def test_audio_sync_writes_shifted_subtitle(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    media = tmp_path / "movie.mkv"
    media.write_bytes(b"media")
    subtitle = tmp_path / "movie.en.srt"
    subtitle.write_text(
        "1\n00:00:00,100 --> 00:00:00,300\nOne\n\n2\n00:00:00,600 --> 00:00:00,800\nTwo\n",
        encoding="utf-8",
    )
    output = tmp_path / "movie.synced.srt"
    observed: list[StageRecord] = []

    def fake_probe(_path: Path) -> MediaReport:
        return MediaReport(
            path=str(media),
            format_name="matroska",
            streams=[StreamInfo(index=1, kind="audio", codec="aac", language="eng")],
        )

    def fake_run(
        arguments: Sequence[str | Path],
        *,
        timeout: float | None = None,
    ) -> CommandResult:
        rendered = tuple(str(item) for item in arguments)
        return CommandResult(args=rendered, stdout="", stderr="")

    def fake_measure(
        _path: Path,
        *,
        window_us: int = 100_000,
        minimum_rms: float = 0.015,
    ) -> WaveEnergyProfile:
        profile = activity_profile(
            (False, False, False, True, True, False, False, False, True, True),
            window_us=window_us,
            source="audio",
        )
        return WaveEnergyProfile(
            activity=profile,
            rms=(0.0,) * len(profile.active),
            threshold=minimum_rms,
            sample_rate_hz=16_000,
        )

    monkeypatch.setattr("lingomux.alignment.audio_sync.probe_media", fake_probe)
    monkeypatch.setattr("lingomux.alignment.audio_sync.run_command", fake_run)
    monkeypatch.setattr("lingomux.alignment.audio_sync.measure_wave_activity", fake_measure)

    def stage_callback(record: StageRecord) -> None:
        observed.append(record)
        if record.stage is StageKind.LINT and record.state is StageState.COMPLETED:
            raise RuntimeError("fixture callback failure")

    report = synchronize_subtitle_to_audio(
        media,
        subtitle,
        output=output,
        language="en",
        subtitle_padding_us=0,
        search_us=500_000,
        ambiguity_radius_us=100_000,
        minimum_score=0.9,
        minimum_margin=0,
        stage_callback=stage_callback,
    )

    assert report.alignment.offset_us == 200_000
    assert "00:00:00,300 --> 00:00:00,500" in output.read_text(encoding="utf-8")
    assert report.audio_stream_index == 1
    assert [record.stage for record in report.stages] == [
        StageKind.INSPECT,
        StageKind.ALIGN,
        StageKind.LINT,
        StageKind.PUBLISH,
    ]
    assert all(record.state is StageState.COMPLETED for record in report.stages)
    assert observed[-1] == report.stages[-1]
    assert all(
        resource.location is None
        for record in report.stages
        for resource in (*record.inputs, *record.outputs)
    )
    alignment_values = {value.name: value.value for value in report.stages[1].evidence[0].values}
    assert alignment_values["offset"] == 200_000
    assert alignment_values["score"] == 1.0
    assert report.stages[-1].outputs[0].size_bytes == output.stat().st_size


def test_audio_sync_rejects_source_subtitle_replacement(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    media = tmp_path / "movie.mkv"
    media.write_bytes(b"media")
    subtitle = tmp_path / "movie.en.srt"
    subtitle.write_text(
        "1\n00:00:00,100 --> 00:00:00,300\nOne\n\n2\n00:00:00,600 --> 00:00:00,800\nTwo\n",
        encoding="utf-8",
    )
    output = tmp_path / "movie.synced.srt"
    observed: list[StageRecord] = []

    def fake_probe(_path: Path) -> MediaReport:
        return MediaReport(
            path=str(media),
            format_name="matroska",
            streams=[StreamInfo(index=1, kind="audio", codec="aac", language="eng")],
        )

    def fake_run(
        arguments: Sequence[str | Path],
        *,
        timeout: float | None = None,
    ) -> CommandResult:
        del timeout
        return CommandResult(
            args=tuple(str(item) for item in arguments),
            stdout="",
            stderr="",
        )

    def replacing_measure(
        _path: Path,
        *,
        window_us: int = 100_000,
        minimum_rms: float = 0.015,
    ) -> WaveEnergyProfile:
        subtitle.write_text(
            "1\n00:00:00,100 --> 00:00:00,300\nReplacement\n",
            encoding="utf-8",
        )
        profile = activity_profile(
            (False, False, False, True, True, False, False, False, True, True),
            window_us=window_us,
            source="audio",
        )
        return WaveEnergyProfile(
            activity=profile,
            rms=(0.0,) * len(profile.active),
            threshold=minimum_rms,
            sample_rate_hz=16_000,
        )

    monkeypatch.setattr("lingomux.alignment.audio_sync.probe_media", fake_probe)
    monkeypatch.setattr("lingomux.alignment.audio_sync.run_command", fake_run)
    monkeypatch.setattr("lingomux.alignment.audio_sync.measure_wave_activity", replacing_measure)

    with pytest.raises(InvalidInputError, match="Source subtitle changed"):
        synchronize_subtitle_to_audio(
            media,
            subtitle,
            output=output,
            language="en",
            subtitle_padding_us=0,
            search_us=500_000,
            ambiguity_radius_us=100_000,
            minimum_score=0.9,
            minimum_margin=0,
            stage_callback=observed.append,
        )

    assert not output.exists()
    assert observed[-1].stage is StageKind.ALIGN
    assert observed[-1].state is StageState.FAILED


def test_alignment_package_exports_audio_sync() -> None:
    from lingomux import alignment

    assert alignment.synchronize_subtitle_to_audio is synchronize_subtitle_to_audio
    assert "AudioSyncReport" in alignment.__all__
    assert "ActivityAlignment" in alignment.__all__
