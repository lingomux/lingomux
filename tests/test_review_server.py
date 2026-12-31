import http.client
import json
import threading
from pathlib import Path
from typing import cast

from pytest import MonkeyPatch

from lingomux.errors import InvalidInputError
from lingomux.review import create_review_server
from lingomux.review.models import ReviewSaveRequest, ReviewSaveResult
from lingomux.review.server import ReviewServerState
from lingomux.review.session import load_review_document, save_review_document
from lingomux.subtitles import SubtitleCue, TimedDocument


def test_review_server_guards_document_and_streams_ranges(tmp_path: Path) -> None:
    media = tmp_path / "film.mp4"
    subtitle = tmp_path / "film.srt"
    media.write_bytes(b"0123456789")
    subtitle.write_text(
        "1\n00:00:01,000 --> 00:00:02,000\nHello\n",
        encoding="utf-8",
    )
    server = create_review_server(
        media,
        subtitle,
        language="en",
        token="test-access-token",
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = cast(tuple[str, int], server.server_address)
    connection = http.client.HTTPConnection(host, port, timeout=5)
    try:
        connection.request("GET", "/api/document")
        denied = connection.getresponse()
        denied.read()
        assert denied.status == 403

        connection.request("GET", "/api/document?token=test-access-token")
        document = connection.getresponse()
        payload = json.loads(document.read())
        assert document.status == 200
        assert payload["document"]["cues"][0]["text"] == "Hello"

        payload["document"]["cues"][0]["text"] = "Reviewed"
        body = json.dumps(
            {"revision": payload["revision"], "document": payload["document"]}
        ).encode()
        connection.request(
            "PUT",
            "/api/document?token=test-access-token",
            body=body,
            headers={"Content-Type": "application/json", "Content-Length": str(len(body))},
        )
        saved = connection.getresponse()
        saved_payload = json.loads(saved.read())
        assert saved.status == 200
        assert saved_payload["cue_count"] == 1
        assert "Reviewed" in subtitle.read_text(encoding="utf-8")

        connection.request(
            "PUT",
            "/api/document?token=test-access-token",
            body=body,
            headers={"Content-Type": "application/json", "Content-Length": str(len(body))},
        )
        stale = connection.getresponse()
        stale_message = stale.read().decode()
        assert stale.status == 409
        assert "reload before saving" in stale_message

        connection.request(
            "GET",
            "/media?token=test-access-token",
            headers={"Range": "bytes=2-5"},
        )
        partial = connection.getresponse()
        assert partial.status == 206
        assert partial.getheader("Content-Range") == "bytes 2-5/10"
        assert partial.read() == b"2345"
    finally:
        connection.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_review_server_serializes_revision_checks(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "film.mp4"
    subtitle = tmp_path / "film.srt"
    media.write_bytes(b"media")
    subtitle.write_text(
        "1\n00:00:01,000 --> 00:00:02,000\nHello\n",
        encoding="utf-8",
    )
    revision = load_review_document(subtitle, language="en").revision
    first_entered = threading.Event()
    release_first = threading.Event()
    original_save = save_review_document

    def delayed_save(path: Path, request: ReviewSaveRequest) -> ReviewSaveResult:
        if not first_entered.is_set():
            first_entered.set()
            assert release_first.wait(timeout=5)
        return original_save(path, request)

    monkeypatch.setattr("lingomux.review.server.save_review_document", delayed_save)
    state = ReviewServerState(
        media=media,
        subtitle=subtitle,
        language="en",
        token="test-access-token",
    )
    outcomes: list[ReviewSaveResult | InvalidInputError] = []

    def save(text: str) -> None:
        request = ReviewSaveRequest(
            revision=revision,
            document=TimedDocument(
                language="en",
                cues=[
                    SubtitleCue(
                        id="1",
                        start_us=1_000_000,
                        end_us=2_000_000,
                        text=text,
                    )
                ],
            ),
        )
        try:
            outcomes.append(state.save_document(request))
        except InvalidInputError as error:
            outcomes.append(error)

    first = threading.Thread(target=save, args=("First",))
    second = threading.Thread(target=save, args=("Second",))
    first.start()
    assert first_entered.wait(timeout=5)
    second.start()
    assert not state.save_lock.acquire(blocking=False)
    release_first.set()
    first.join(timeout=5)
    second.join(timeout=5)

    assert not first.is_alive()
    assert not second.is_alive()
    assert len([item for item in outcomes if isinstance(item, ReviewSaveResult)]) == 1
    errors = [item for item in outcomes if isinstance(item, InvalidInputError)]
    assert len(errors) == 1
    assert "reload before saving" in str(errors[0])
    assert subtitle.read_text(encoding="utf-8").endswith("First\n")
