from pathlib import Path

import pytest

from lingomux.acquisition.download import write_subtitle_download
from lingomux.acquisition.provider import ProviderAttribution, SubtitleDownloadResult
from lingomux.errors import InvalidInputError


def download_result() -> SubtitleDownloadResult:
    return SubtitleDownloadResult(
        provider_id="fixture",
        candidate_id="file:1",
        file_name="Example.fa.srt",
        media_type="application/x-subrip",
        content=b"1\n00:00:00,000 --> 00:00:01,000\nSalam\n",
        attribution=ProviderAttribution(text="Fixture data"),
        terms_url="https://example.com/terms",
    )


def test_write_subtitle_download_publishes_atomically(tmp_path: Path) -> None:
    output = tmp_path / "Example.fa.srt"

    written = write_subtitle_download(download_result(), output)

    assert written == output
    assert output.read_bytes().endswith(b"Salam\n")
    assert not list(tmp_path.glob("*.lingomux.tmp.*"))


def test_write_subtitle_download_rejects_extension_change(tmp_path: Path) -> None:
    with pytest.raises(InvalidInputError, match="output uses"):
        write_subtitle_download(download_result(), tmp_path / "Example.fa.zip")


def test_write_subtitle_download_rejects_invalid_srt(tmp_path: Path) -> None:
    result = download_result().model_copy(update={"content": b"not a subtitle"})
    output = tmp_path / "Example.fa.srt"

    with pytest.raises(InvalidInputError, match="fewer than three lines"):
        write_subtitle_download(result, output)

    assert not output.exists()
    assert not list(tmp_path.glob("*.lingomux.tmp.*"))


def test_write_subtitle_download_rejects_empty_srt(tmp_path: Path) -> None:
    result = download_result().model_copy(update={"content": b"\n"})

    with pytest.raises(InvalidInputError, match="contains no cues"):
        write_subtitle_download(result, tmp_path / "Example.fa.srt")


def test_write_subtitle_download_rejects_invalid_zip(tmp_path: Path) -> None:
    result = download_result().model_copy(
        update={
            "file_name": "Example.fa.zip",
            "media_type": "application/zip",
            "content": b"not a zip archive",
        }
    )
    output = tmp_path / "Example.fa.zip"

    with pytest.raises(InvalidInputError, match="Cannot read subtitle ZIP"):
        write_subtitle_download(result, output)

    assert not output.exists()
