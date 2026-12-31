import zipfile
from pathlib import Path

import pytest
from pytest import MonkeyPatch

from lingomux.acquisition.download import (
    SubtitleDownloadEncoding,
    SubtitleDownloadPolicy,
    prepare_subtitle_download,
    write_subtitle_download,
)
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


def test_write_subtitle_download_rejects_unsupported_output(tmp_path: Path) -> None:
    with pytest.raises(InvalidInputError, match="must use one of"):
        write_subtitle_download(download_result(), tmp_path / "Example.fa.txt")


def test_write_subtitle_download_preserves_raw_sub_file(tmp_path: Path) -> None:
    result = download_result().model_copy(
        update={"file_name": "Example.fa.sub", "content": b"raw subtitle data"}
    )

    written = write_subtitle_download(result, tmp_path / "Example.fa.sub")

    assert written.read_bytes() == b"raw subtitle data"


def test_write_subtitle_download_reports_write_failure(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    def fail_write(_path: Path, _content: bytes) -> int:
        raise OSError("fixture write failure")

    monkeypatch.setattr(Path, "write_bytes", fail_write)

    with pytest.raises(InvalidInputError, match="Cannot write downloaded subtitle"):
        write_subtitle_download(download_result(), tmp_path / "Example.fa.srt")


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


def test_write_subtitle_download_enforces_post_download_size(tmp_path: Path) -> None:
    result = download_result()
    output = tmp_path / "Example.fa.srt"

    with pytest.raises(InvalidInputError, match="byte limit"):
        write_subtitle_download(
            result,
            output,
            policy=SubtitleDownloadPolicy(maximum_download_bytes=result.size_bytes - 1),
        )

    assert not output.exists()


def test_write_subtitle_download_rejects_non_utf8_ass(tmp_path: Path) -> None:
    result = download_result().model_copy(
        update={
            "file_name": "Example.fa.ass",
            "media_type": "text/x-ssa",
            "content": b"[Script Info]\n\xff",
        }
    )
    output = tmp_path / "Example.fa.ass"

    with pytest.raises(InvalidInputError, match="not valid UTF-8"):
        write_subtitle_download(result, output)

    assert not output.exists()


@pytest.mark.parametrize("archived", [False, True])
def test_persian_windows_download_is_published_as_utf8(tmp_path: Path, archived: bool) -> None:
    subtitle = "1\n00:00:00,000 --> 00:00:01,000\nقطار از راه آمد.\n"
    raw = subtitle.encode("windows-1256")
    result = download_result().model_copy(update={"content": raw})
    if archived:
        archive = tmp_path / "source.zip"
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as package:
            package.writestr("release/Example.fa.srt", raw)
        result = result.model_copy(
            update={"file_name": "source.zip", "content": archive.read_bytes()}
        )
    policy = SubtitleDownloadPolicy(source_encoding=SubtitleDownloadEncoding.WINDOWS_1256)
    prepared = prepare_subtitle_download(result, tmp_path / "work", policy=policy)

    output = write_subtitle_download(prepared.result, tmp_path / "Example.fa.srt")

    assert prepared.result.content == subtitle.encode("utf-8")
    assert output.read_bytes() == subtitle.encode("utf-8")
    assert prepared.archive_member == ("release/Example.fa.srt" if archived else None)


def test_legacy_conversion_rechecks_expanded_size(tmp_path: Path) -> None:
    raw = "1\n00:00:00,000 --> 00:00:01,000\nCafé\n".encode("windows-1252")
    result = download_result().model_copy(update={"content": raw})
    output = tmp_path / "Example.srt"
    policy = SubtitleDownloadPolicy(
        source_encoding=SubtitleDownloadEncoding.WINDOWS_1252, maximum_download_bytes=len(raw)
    )

    with pytest.raises(InvalidInputError, match="byte limit"):
        write_subtitle_download(result, output, policy=policy)

    assert not output.exists()


def test_write_subtitle_download_enforces_cue_limit(tmp_path: Path) -> None:
    content = (
        b"1\n00:00:00,000 --> 00:00:01,000\nFirst\n\n2\n00:00:02,000 --> 00:00:03,000\nSecond\n"
    )
    result = download_result().model_copy(update={"content": content})
    output = tmp_path / "Example.fa.srt"

    with pytest.raises(InvalidInputError, match="1 cue limit"):
        write_subtitle_download(
            result,
            output,
            policy=SubtitleDownloadPolicy(maximum_cues=1),
        )

    assert not output.exists()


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


def test_prepare_subtitle_download_selects_and_validates_archive_member(tmp_path: Path) -> None:
    archive = tmp_path / "source.zip"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as package:
        package.writestr("release/Example.en.srt", "1\n00:00:00,000 --> 00:00:01,000\nHi\n")
        package.writestr("release/Example.fa.srt", "1\n00:00:00,000 --> 00:00:01,000\nSalam\n")
    result = download_result().model_copy(
        update={
            "file_name": "Example.zip",
            "media_type": "application/zip",
            "content": archive.read_bytes(),
        }
    )

    prepared = prepare_subtitle_download(
        result,
        tmp_path / "work",
        archive_member="release/Example.fa.srt",
    )

    assert prepared.archive_member == "release/Example.fa.srt"
    assert prepared.result.file_name == "Example.fa.srt"
    assert prepared.result.media_type == "application/x-subrip"
    assert prepared.result.content.endswith(b"Salam\n")


def test_prepare_subtitle_download_rejects_member_for_plain_file(tmp_path: Path) -> None:
    with pytest.raises(InvalidInputError, match="requires a ZIP"):
        prepare_subtitle_download(
            download_result(),
            tmp_path,
            archive_member="Example.fa.srt",
        )


def test_prepare_subtitle_download_rejects_non_utf8_archive_member(tmp_path: Path) -> None:
    archive = tmp_path / "source.zip"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as package:
        package.writestr("Example.fa.srt", b"\xff")
    result = download_result().model_copy(
        update={
            "file_name": "Example.zip",
            "media_type": "application/zip",
            "content": archive.read_bytes(),
        }
    )

    with pytest.raises(InvalidInputError, match="not valid UTF-8"):
        prepare_subtitle_download(result, tmp_path / "work")


def test_prepare_subtitle_download_reports_directory_failure(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    result = download_result().model_copy(
        update={"file_name": "Example.zip", "media_type": "application/zip"}
    )

    def fail_mkdir(_path: Path, **_options: object) -> None:
        raise OSError("fixture directory failure")

    monkeypatch.setattr(Path, "mkdir", fail_mkdir)

    with pytest.raises(InvalidInputError, match="Cannot create subtitle download directory"):
        prepare_subtitle_download(result, tmp_path / "work")


def test_prepare_subtitle_download_reports_selected_member_read_failure(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    archive = tmp_path / "source.zip"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as package:
        package.writestr("Example.fa.srt", "1\n00:00:00,000 --> 00:00:01,000\nSalam\n")
    result = download_result().model_copy(
        update={
            "file_name": "Example.zip",
            "media_type": "application/zip",
            "content": archive.read_bytes(),
        }
    )
    real_read_bytes = Path.read_bytes

    def fail_selected_read(path: Path) -> bytes:
        if path.suffix.casefold() == ".srt":
            raise OSError("fixture member failure")
        return real_read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", fail_selected_read)

    with pytest.raises(InvalidInputError, match="Cannot read selected subtitle archive member"):
        prepare_subtitle_download(result, tmp_path / "work")
