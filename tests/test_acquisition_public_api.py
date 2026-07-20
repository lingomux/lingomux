import lingomux.acquisition as acquisition
from lingomux.acquisition.archive import (
    ArchiveEntry,
    ArchiveExtractionResult,
    ArchiveInspection,
    ArchivePolicy,
    ExtractedArchiveEntry,
    extract_inspected_subtitle_archive,
    inspect_subtitle_archive,
)


def test_acquisition_exports_archive_quarantine_api() -> None:
    assert acquisition.ArchiveEntry is ArchiveEntry
    assert acquisition.ArchiveExtractionResult is ArchiveExtractionResult
    assert acquisition.ArchiveInspection is ArchiveInspection
    assert acquisition.ArchivePolicy is ArchivePolicy
    assert acquisition.ExtractedArchiveEntry is ExtractedArchiveEntry
    assert acquisition.extract_inspected_subtitle_archive is extract_inspected_subtitle_archive
    assert acquisition.inspect_subtitle_archive is inspect_subtitle_archive
    assert {
        "ArchiveEntry",
        "ArchiveExtractionResult",
        "ArchiveInspection",
        "ArchivePolicy",
        "ExtractedArchiveEntry",
        "extract_inspected_subtitle_archive",
        "inspect_subtitle_archive",
    } <= set(acquisition.__all__)
