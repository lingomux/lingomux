from lingomux.acquisition.opensubtitles import parse_opensubtitles_search


def test_parse_opensubtitles_search_builds_file_candidates() -> None:
    report = parse_opensubtitles_search(
        {
            "total_count": 2,
            "total_pages": 1,
            "data": [
                {
                    "id": "100",
                    "attributes": {
                        "language": "fa",
                        "release": "Example.2026.1080p",
                        "format": "srt",
                        "fps": 23.976,
                        "hearing_impaired": True,
                        "files": [
                            {"file_id": 501, "file_name": "Example.fa.srt"},
                            {"file_id": 502, "file_name": "Example.forced.fa.srt"},
                        ],
                    },
                }
            ],
        },
        maximum_candidates=10,
    )

    assert [item.candidate_id for item in report.candidates] == ["file:501", "file:502"]
    assert report.candidates[0].language == "fa"
    assert report.candidates[0].subtype == "sdh"
    assert report.candidates[0].frame_rate is not None
    assert report.candidates[0].frame_rate.frames_per_second == 23.976


def test_parse_opensubtitles_search_rejects_unsafe_file_names() -> None:
    report = parse_opensubtitles_search(
        {
            "data": [
                {
                    "id": 100,
                    "attributes": {
                        "language": "en",
                        "files": [{"file_id": 501, "file_name": "../escape.srt"}],
                    },
                }
            ]
        },
        maximum_candidates=10,
    )

    assert report.candidates == ()
    assert report.rejected_file_count == 1


def test_parse_opensubtitles_search_honors_candidate_limit() -> None:
    report = parse_opensubtitles_search(
        {
            "data": [
                {
                    "id": 100,
                    "attributes": {
                        "language": "en",
                        "files": [
                            {"file_id": 501, "file_name": "one.srt"},
                            {"file_id": 502, "file_name": "two.srt"},
                        ],
                    },
                }
            ]
        },
        maximum_candidates=1,
    )

    assert [item.candidate_id for item in report.candidates] == ["file:501"]
