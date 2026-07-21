import http.client
import json
import threading
from pathlib import Path
from typing import cast

from lingomux.review import create_review_server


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
