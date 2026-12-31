from __future__ import annotations

import http.client
import json
import socket
import threading
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import cast
from unittest.mock import patch

import pytest
from typer.core import TyperGroup
from typer.main import get_command

from lingomux.cli import app
from lingomux.errors import InvalidInputError
from lingomux.studio import (
    CapabilityKind,
    StudioCapability,
    StudioHttpServer,
    StudioMediaInspection,
    StudioMediaStream,
    build_command_catalog,
    create_studio_server,
)


def catalog():
    return build_command_catalog(cast(TyperGroup, get_command(app)))


@contextmanager
def running_studio(
    workspace: Path,
    *,
    request_timeout: float = 15.0,
) -> Generator[tuple[StudioHttpServer, http.client.HTTPConnection, str]]:
    server = create_studio_server(
        workspace,
        catalog(),
        launch_token="test-launch-token",
        capabilities=(),
        request_timeout=request_timeout,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = cast(tuple[str, int], server.server_address)
    connection = http.client.HTTPConnection(host, port, timeout=5)
    try:
        yield server, connection, f"http://{host}:{port}"
    finally:
        connection.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def bootstrap(connection: http.client.HTTPConnection, origin: str) -> tuple[str, str]:
    connection.request(
        "POST",
        "/api/v1/session?token=test-launch-token",
        headers={"Origin": origin},
    )
    response = connection.getresponse()
    payload = json.loads(response.read())
    cookie = response.getheader("Set-Cookie")
    assert response.status == 200
    assert cookie is not None
    return cookie.split(";", 1)[0], payload["csrf_token"]


def test_studio_server_rejects_non_loopback_bind(tmp_path: Path) -> None:
    with pytest.raises(InvalidInputError, match="127.0.0.1"):
        create_studio_server(tmp_path, catalog(), host="0.0.0.0", capabilities=())


@pytest.mark.parametrize("timeout", [0, 301])
def test_studio_server_rejects_unsafe_request_timeouts(tmp_path: Path, timeout: float) -> None:
    with pytest.raises(InvalidInputError, match="request timeout"):
        create_studio_server(tmp_path, catalog(), capabilities=(), request_timeout=timeout)


def test_studio_server_times_out_incomplete_request_bodies(tmp_path: Path) -> None:
    with running_studio(tmp_path, request_timeout=0.05) as (server, connection, origin):
        cookie, csrf = bootstrap(connection, origin)
        host, port = cast(tuple[str, int], server.server_address)
        request = (
            "POST /api/v1/preview HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            f"Origin: {origin}\r\n"
            f"Cookie: {cookie}\r\n"
            f"X-LingoMux-CSRF: {csrf}\r\n"
            "Content-Type: application/json\r\n"
            "Content-Length: 100\r\n"
            "Connection: close\r\n\r\n"
            "{"
        ).encode()
        with socket.create_connection((host, port), timeout=2) as client:
            client.sendall(request)
            response = b""
            while chunk := client.recv(4_096):
                response += chunk

        assert b"408 Request Timeout" in response
        assert b'"code":"request-timeout"' in response


def test_studio_server_rejects_bad_and_reused_launch_tokens(tmp_path: Path) -> None:
    with running_studio(tmp_path) as (_, connection, origin):
        connection.request(
            "POST",
            "/api/v1/session?token=wrong",
            headers={"Origin": origin},
        )
        wrong = connection.getresponse()
        wrong.read()
        assert wrong.status == 403

        bootstrap(connection, origin)
        connection.request(
            "POST",
            "/api/v1/session?token=test-launch-token",
            headers={"Origin": origin},
        )
        reused = connection.getresponse()
        reused.read()
        assert reused.status == 403


@pytest.mark.parametrize("path", ["/", "/app.css", "/drafts.js", "/api/v1/status"])
def test_studio_server_sets_security_headers_on_every_response(
    tmp_path: Path,
    path: str,
) -> None:
    with running_studio(tmp_path) as (_, connection, _):
        connection.request("GET", path)
        response = connection.getresponse()
        response.read()

        assert response.getheader("Cache-Control") == "no-store"
        assert response.getheader("X-Content-Type-Options") == "nosniff"
        assert response.getheader("Referrer-Policy") == "no-referrer"
        assert response.getheader("Permissions-Policy") == (
            "camera=(), microphone=(), geolocation=()"
        )
        policy = response.getheader("Content-Security-Policy")
        assert policy is not None
        assert "default-src 'self'" in policy
        assert "frame-ancestors 'none'" in policy


def test_studio_server_validates_json_and_workspace_paths(tmp_path: Path) -> None:
    with running_studio(tmp_path) as (_, connection, origin):
        cookie, csrf = bootstrap(connection, origin)
        write_headers = {
            "Cookie": cookie,
            "Origin": origin,
            "X-LingoMux-CSRF": csrf,
        }

        connection.request("POST", "/api/v1/preview", body=b"{}", headers=write_headers)
        wrong_type = connection.getresponse()
        wrong_type.read()
        assert wrong_type.status == 415

        json_headers = {**write_headers, "Content-Type": "application/json"}
        connection.request("POST", "/api/v1/preview", body=b"{", headers=json_headers)
        invalid_json = connection.getresponse()
        invalid_json.read()
        assert invalid_json.status == 400

        invalid_model = json.dumps({"command": "inspect", "extra": True}).encode()
        connection.request(
            "POST",
            "/api/v1/preview",
            body=invalid_model,
            headers=json_headers,
        )
        invalid_request = connection.getresponse()
        invalid_request.read()
        assert invalid_request.status == 400

        connection.request("GET", "/api/v1/files?path=..", headers={"Cookie": cookie})
        bad_path = connection.getresponse()
        bad_path.read()
        assert bad_path.status == 400

        connection.request("GET", "/api/v1/media?path=..", headers={"Cookie": cookie})
        bad_media = connection.getresponse()
        bad_media_payload = json.loads(bad_media.read())
        assert bad_media.status == 400
        assert bad_media_payload["error"]["code"] == "media-inspection-failed"


def test_studio_server_returns_media_tracks_without_absolute_paths(tmp_path: Path) -> None:
    (tmp_path / "episode.mkv").write_bytes(b"media")
    inspection = StudioMediaInspection(
        path="episode.mkv",
        format_name="Matroska / WebM",
        duration_seconds=2_703.5,
        streams=(
            StudioMediaStream(index=0, kind="video", codec="h264", language="und"),
            StudioMediaStream(index=1, kind="audio", codec="eac3", language="fa"),
        ),
    )
    with (
        patch("lingomux.studio.server.inspect_workspace_media", return_value=inspection) as inspect,
        running_studio(tmp_path) as (server, connection, origin),
    ):
        cookie, _csrf = bootstrap(connection, origin)
        connection.request(
            "GET",
            "/api/v1/media?path=episode.mkv",
            headers={"Cookie": cookie},
        )
        response = connection.getresponse()
        payload = json.loads(response.read())

    assert response.status == 200
    assert payload["path"] == "episode.mkv"
    assert payload["streams"][1]["language"] == "fa"
    assert str(tmp_path) not in json.dumps(payload)
    inspect.assert_called_once_with(server.studio_state.workspace, "episode.mkv")


def test_studio_server_drains_body_before_csrf_rejection(tmp_path: Path) -> None:
    with running_studio(tmp_path) as (_, connection, origin):
        cookie, _csrf = bootstrap(connection, origin)
        body = b"x" * (64 * 1024)
        connection.request(
            "POST",
            "/api/v1/preview",
            body=body,
            headers={
                "Content-Type": "application/json",
                "Cookie": cookie,
                "Origin": origin,
            },
        )
        rejected = connection.getresponse()
        rejected.read()

        assert rejected.status == 403

        connection.request("GET", "/api/v1/status", headers={"Cookie": cookie})
        status = connection.getresponse()
        status.read()

        assert status.status == 200


def test_studio_server_accepts_json_charset_and_rejects_bad_utf8(tmp_path: Path) -> None:
    with running_studio(tmp_path) as (_, connection, origin):
        cookie, csrf = bootstrap(connection, origin)
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "Cookie": cookie,
            "Origin": origin,
            "X-LingoMux-CSRF": csrf,
        }
        body = json.dumps({"command": "doctor"}).encode()
        connection.request("POST", "/api/v1/preview", body=body, headers=headers)
        accepted = connection.getresponse()
        accepted.read()
        assert accepted.status == 200

        connection.request("POST", "/api/v1/preview", body=b"\xff", headers=headers)
        rejected = connection.getresponse()
        payload = json.loads(rejected.read())
        assert rejected.status == 400
        assert payload["error"]["code"] == "invalid-json"


def test_studio_server_reports_missing_jobs_and_routes(tmp_path: Path) -> None:
    with running_studio(tmp_path) as (_, connection, origin):
        cookie, csrf = bootstrap(connection, origin)
        connection.request("GET", f"/api/v1/jobs/{'0' * 32}", headers={"Cookie": cookie})
        missing = connection.getresponse()
        missing.read()
        assert missing.status == 404

        connection.request(
            "POST",
            f"/api/v1/jobs/{'0' * 32}/cancel",
            headers={
                "Cookie": cookie,
                "Origin": origin,
                "X-LingoMux-CSRF": csrf,
            },
        )
        missing_cancel = connection.getresponse()
        missing_cancel.read()
        assert missing_cancel.status == 404

        connection.request("GET", "/api/v1/unknown", headers={"Cookie": cookie})
        unknown = connection.getresponse()
        payload = json.loads(unknown.read())
        assert unknown.status == 404
        assert payload["error"]["code"] == "route-not-found"


@pytest.mark.parametrize("method", ["DELETE", "HEAD", "OPTIONS", "PATCH", "PUT", "TRACE"])
def test_studio_server_rejects_unsupported_methods(tmp_path: Path, method: str) -> None:
    with running_studio(tmp_path) as (_, connection, _):
        connection.request(method, "/api/v1/status")
        response = connection.getresponse()
        content = response.read()

        assert response.status == 405
        assert response.getheader("Allow") == "GET, POST"
        assert response.getheader("Cache-Control") == "no-store"
        assert response.getheader("Content-Security-Policy") is not None
        if method == "HEAD":
            assert content == b""
        else:
            assert json.loads(content)["error"]["code"] == "method-not-allowed"


def test_studio_status_refreshes_local_capabilities(tmp_path: Path) -> None:
    missing = StudioCapability(
        capability_id="ffmpeg",
        label="ffmpeg",
        kind=CapabilityKind.EXECUTABLE,
        available=False,
        required=True,
    )
    available = missing.model_copy(update={"available": True, "detail": "ffmpeg 8"})
    with patch(
        "lingomux.studio.server.collect_studio_capabilities",
        side_effect=[(missing,), (available,)],
    ):
        server = create_studio_server(
            tmp_path,
            catalog(),
            launch_token="test-launch-token",
        )
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        host, port = cast(tuple[str, int], server.server_address)
        origin = f"http://{host}:{port}"
        connection = http.client.HTTPConnection(host, port, timeout=5)
        try:
            cookie, _ = bootstrap(connection, origin)
            connection.request("GET", "/api/v1/status", headers={"Cookie": cookie})
            first = json.loads(connection.getresponse().read())
            connection.request("GET", "/api/v1/status", headers={"Cookie": cookie})
            second = json.loads(connection.getresponse().read())
        finally:
            connection.close()
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    assert first["capabilities"][0]["available"] is False
    assert second["capabilities"][0]["available"] is True
