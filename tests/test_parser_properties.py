from __future__ import annotations

import string
import zipfile
from pathlib import Path

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from lingomux.acquisition.archive import inspect_subtitle_archive
from lingomux.acquisition.opensubtitles import parse_opensubtitles_search
from lingomux.errors import ExternalToolError, SubtitleParseError
from lingomux.languages import languages_match, normalize_language_tag
from lingomux.media.ffprobe import parse_probe_document
from lingomux.subtitles import (
    SrtParseLimits,
    SubtitleCue,
    TimedDocument,
    parse_srt,
    render_srt,
)

MAXIMUM_EXAMPLES = 50
WINDOWS_RESERVED_PARTS = {
    "con",
    "prn",
    "aux",
    "nul",
    *(f"com{number}" for number in range(1, 10)),
    *(f"lpt{number}" for number in range(1, 10)),
}
JSON_SCALARS = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(min_value=-(2**63), max_value=2**63 - 1),
    st.floats(allow_nan=True, allow_infinity=True, width=64),
    st.text(max_size=32),
)
JSON_VALUES = st.recursive(
    JSON_SCALARS,
    lambda children: st.one_of(
        st.lists(children, max_size=5),
        st.dictionaries(st.text(max_size=16), children, max_size=5),
    ),
    max_leaves=20,
)
SRT_WORDS = st.text(
    alphabet=string.ascii_letters + string.digits + "سلامدنیا.?!,",
    min_size=1,
    max_size=12,
)
SRT_LINES = st.lists(SRT_WORDS, min_size=1, max_size=5).map(" ".join)
SRT_TEXT = st.lists(SRT_LINES, min_size=1, max_size=3).map("\n".join)
SRT_CUES = st.lists(
    st.tuples(
        st.integers(min_value=0, max_value=2_000),
        st.integers(min_value=1, max_value=5_000),
        SRT_TEXT,
    ),
    max_size=12,
)
SAFE_PATH_PART = st.text(
    alphabet=string.ascii_lowercase + string.digits + "_-",
    min_size=1,
    max_size=12,
).filter(lambda value: value not in WINDOWS_RESERVED_PARTS)
PROVIDER_FILES = st.lists(
    st.tuples(
        st.integers(min_value=1, max_value=1_000_000),
        st.sampled_from((".srt", ".ass", ".ssa", ".vtt")),
    ),
    min_size=1,
    max_size=12,
    unique_by=lambda item: item[0],
)
ARCHIVE_ENTRIES = st.lists(
    st.tuples(
        st.one_of(st.none(), SAFE_PATH_PART),
        SAFE_PATH_PART,
        st.sampled_from((".srt", ".ass", ".ssa", ".vtt")),
        st.binary(min_size=1, max_size=128),
    ).map(
        lambda item: (
            f"{item[0]}/{item[1]}{item[2]}" if item[0] else f"{item[1]}{item[2]}",
            item[3],
        )
    ),
    min_size=1,
    max_size=8,
    unique_by=lambda item: item[0].casefold(),
)


@given(cues=SRT_CUES, language=st.sampled_from(("en", "fa-IR", "zh-Hant")))
@settings(max_examples=MAXIMUM_EXAMPLES, deadline=1_000)
def test_srt_documents_round_trip(cues: list[tuple[int, int, str]], language: str) -> None:
    cursor_ms = 0
    document_cues: list[SubtitleCue] = []
    for index, (gap_ms, duration_ms, text) in enumerate(cues, start=1):
        start_ms = cursor_ms + gap_ms
        end_ms = start_ms + duration_ms
        document_cues.append(
            SubtitleCue(
                id=str(index),
                start_us=start_ms * 1_000,
                end_us=end_ms * 1_000,
                text=text,
            )
        )
        cursor_ms = end_ms
    document = TimedDocument(language=language, cues=document_cues)

    reparsed = parse_srt(render_srt(document), language=language)

    assert reparsed == document


@given(content=st.text(max_size=512))
@settings(max_examples=MAXIMUM_EXAMPLES, deadline=1_000)
def test_srt_text_fuzz_is_bounded(content: str) -> None:
    limits = SrtParseLimits(
        maximum_input_characters=512,
        maximum_cues=8,
        maximum_cue_text_characters=128,
        maximum_line_characters=64,
    )
    try:
        document = parse_srt(content, limits=limits)
    except SubtitleParseError:
        return

    assert len(document.cues) <= limits.maximum_cues
    assert parse_srt(render_srt(document)).cues == document.cues


@given(payload=st.dictionaries(st.text(max_size=16), JSON_VALUES, max_size=12))
@settings(max_examples=MAXIMUM_EXAMPLES, deadline=1_000)
def test_ffprobe_json_fuzz_is_bounded(payload: dict[str, object]) -> None:
    report = parse_probe_document(Path("fuzz.mkv"), payload)

    assert [item.index for item in report.streams] == sorted(item.index for item in report.streams)
    assert [item.start_seconds for item in report.chapters] == sorted(
        item.start_seconds for item in report.chapters
    )
    report.model_dump(mode="json")


@given(
    primary=st.sampled_from(("en", "EN", "fa", "FA", "zh", "ZH", "de", "DE")),
    script=st.sampled_from((None, "Latn", "LATN", "Arab", "ARAB", "Hant", "HANT")),
    region=st.sampled_from((None, "US", "us", "IR", "ir", "419")),
    separator=st.sampled_from(("-", "_")),
)
@settings(max_examples=MAXIMUM_EXAMPLES, deadline=1_000)
def test_language_normalization_is_idempotent(
    primary: str,
    script: str | None,
    region: str | None,
    separator: str,
) -> None:
    tag = separator.join(part for part in (primary, script, region) if part is not None)

    normalized = normalize_language_tag(tag)

    assert normalize_language_tag(normalized) == normalized
    assert normalized.isascii()
    assert "_" not in normalized
    assert languages_match(tag, normalized)


@given(entries=ARCHIVE_ENTRIES)
@settings(
    max_examples=MAXIMUM_EXAMPLES,
    deadline=1_000,
    suppress_health_check=(HealthCheck.function_scoped_fixture,),
)
def test_archive_documents_preserve_safe_entries(
    entries: list[tuple[str, bytes]],
    tmp_path: Path,
) -> None:
    archive_path = tmp_path / "properties.zip"
    with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_STORED) as archive:
        for name, content in entries:
            archive.writestr(name, content)

    inspection = inspect_subtitle_archive(archive_path)

    assert [entry.path for entry in inspection.entries] == [name for name, _content in entries]
    assert inspection.total_uncompressed_bytes == sum(len(content) for _name, content in entries)


@given(payload=JSON_VALUES, maximum_candidates=st.integers(min_value=1, max_value=20))
@settings(max_examples=MAXIMUM_EXAMPLES, deadline=1_000)
def test_provider_json_fuzz_fails_closed(payload: object, maximum_candidates: int) -> None:
    try:
        report = parse_opensubtitles_search(
            payload,
            maximum_candidates=maximum_candidates,
        )
    except ExternalToolError:
        return

    assert len(report.candidates) <= maximum_candidates
    assert all(candidate.provider_id == "opensubtitles" for candidate in report.candidates)


@given(
    files=PROVIDER_FILES,
    language=st.sampled_from(("en", "fa", "de", "zh-Hant")),
    maximum_candidates=st.integers(min_value=1, max_value=10),
)
@settings(max_examples=MAXIMUM_EXAMPLES, deadline=1_000)
def test_provider_json_respects_candidate_limit(
    files: list[tuple[int, str]],
    language: str,
    maximum_candidates: int,
) -> None:
    payload = {
        "data": [
            {
                "id": "release-1",
                "attributes": {
                    "language": language,
                    "files": [
                        {
                            "file_id": file_id,
                            "file_name": f"subtitle-{file_id}{suffix}",
                        }
                        for file_id, suffix in files
                    ],
                },
            }
        ]
    }

    report = parse_opensubtitles_search(payload, maximum_candidates=maximum_candidates)

    expected_count = min(len(files), maximum_candidates)
    assert len(report.candidates) == expected_count
    assert [candidate.candidate_id for candidate in report.candidates] == [
        f"file:{file_id}" for file_id, _suffix in files[:expected_count]
    ]
