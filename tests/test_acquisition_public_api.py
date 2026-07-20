import lingomux.acquisition as acquisition
from lingomux.acquisition.archive import (
    ArchiveEntry,
    ArchiveInspection,
    ArchivePolicy,
    inspect_subtitle_archive,
)


def test_acquisition_exports_archive_quarantine_api() -> None:
    assert acquisition.ArchiveEntry is ArchiveEntry
    assert acquisition.ArchiveInspection is ArchiveInspection
    assert acquisition.ArchivePolicy is ArchivePolicy
    assert acquisition.inspect_subtitle_archive is inspect_subtitle_archive
    assert {
        "ArchiveEntry",
        "ArchiveInspection",
        "ArchivePolicy",
        "inspect_subtitle_archive",
    } <= set(acquisition.__all__)
