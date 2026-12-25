import http.client
import json
import sys
import threading
import time
from pathlib import Path
from typing import cast

import pytest
from typer.core import TyperGroup
from typer.main import get_command

from lingomux.cli import app
from lingomux.errors import InvalidInputError
from lingomux.studio import build_command_catalog, create_studio_server


def test_studio_server_bootstraps_session_and_lists_files(tmp_path: Path) -> None:
    (tmp_path / "film.mkv").write_bytes(b"video")
    catalog = build_command_catalog(cast(TyperGroup, get_command(app)))
    server = create_studio_server(
        tmp_path,
        catalog,
        launch_token="test-launch-token",
        capabilities=(),
        command_prefix=(sys.executable, "-c", "import sys; print(sys.argv[-1])"),
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = cast(tuple[str, int], server.server_address)
    origin = f"http://{host}:{port}"
    connection = http.client.HTTPConnection(host, port, timeout=5)
    try:
        connection.request("GET", "/api/v1/status")
        denied = connection.getresponse()
        denied.read()
        assert denied.status == 401

        connection.request(
            "POST",
            "/api/v1/session?token=test-launch-token",
            headers={"Origin": origin},
        )
        bootstrapped = connection.getresponse()
        session_payload = json.loads(bootstrapped.read())
        cookie = bootstrapped.getheader("Set-Cookie")
        assert bootstrapped.status == 200
        assert len(session_payload["csrf_token"]) >= 32
        assert cookie is not None
        session_cookie = cookie.split(";", 1)[0]

        connection.request("GET", "/api/v1/session", headers={"Cookie": session_cookie})
        resumed = connection.getresponse()
        resumed_payload = json.loads(resumed.read())
        assert resumed.status == 200
        assert resumed_payload["csrf_token"] == session_payload["csrf_token"]

        connection.request("GET", "/api/v1/status", headers={"Cookie": session_cookie})
        status = connection.getresponse()
        status_payload = json.loads(status.read())
        assert status.status == 200
        assert status_payload["workspace"] == str(tmp_path)

        connection.request("GET", "/api/v1/commands", headers={"Cookie": session_cookie})
        commands = connection.getresponse()
        commands_payload = json.loads(commands.read())
        assert commands.status == 200
        assert "transcribe-fast" in {item["name"] for item in commands_payload}

        connection.request("GET", "/api/v1/recipes", headers={"Cookie": session_cookie})
        recipes = connection.getresponse()
        recipes_payload = json.loads(recipes.read())
        assert recipes.status == 200
        assert "fast-transcript" in {item["recipe_id"] for item in recipes_payload}

        preview_body = json.dumps({"command": "inspect", "values": {"media": "film.mkv"}}).encode()
        preview_headers = {
            "Content-Type": "application/json",
            "Cookie": session_cookie,
            "Origin": origin,
            "X-LingoMux-CSRF": session_payload["csrf_token"],
        }
        connection.request(
            "POST",
            "/api/v1/preview",
            body=preview_body,
            headers=preview_headers,
        )
        preview = connection.getresponse()
        preview_payload = json.loads(preview.read())
        assert preview.status == 200
        assert preview_payload["arguments"] == ["inspect", "film.mkv"]

        denied_headers = dict(preview_headers)
        del denied_headers["X-LingoMux-CSRF"]
        connection.request(
            "POST",
            "/api/v1/preview",
            body=preview_body,
            headers=denied_headers,
        )
        denied_preview = connection.getresponse()
        denied_preview.read()
        assert denied_preview.status == 403

        job_body = json.dumps({"operation": {"command": "doctor"}}).encode()
        connection.request(
            "POST",
            "/api/v1/jobs",
            body=job_body,
            headers=preview_headers,
        )
        submitted = connection.getresponse()
        submitted_payload = json.loads(submitted.read())
        assert submitted.status == 202
        job_id = submitted_payload["job_id"]

        deadline = time.monotonic() + 5
        job_payload = submitted_payload
        while time.monotonic() < deadline and job_payload["status"] in {"queued", "running"}:
            connection.request(
                "GET",
                f"/api/v1/jobs/{job_id}",
                headers={"Cookie": session_cookie},
            )
            job = connection.getresponse()
            job_payload = json.loads(job.read())
            time.sleep(0.01)
        assert job_payload["status"] == "succeeded"
        assert job_payload["stdout"] == "doctor"

        connection.request("GET", "/api/v1/jobs", headers={"Cookie": session_cookie})
        jobs = connection.getresponse()
        jobs_payload = json.loads(jobs.read())
        assert jobs.status == 200
        assert jobs_payload[0]["job_id"] == job_id

        connection.request("GET", "/api/v1/files", headers={"Cookie": session_cookie})
        listing = connection.getresponse()
        listing_payload = json.loads(listing.read())
        assert listing.status == 200
        assert listing_payload["entries"][0]["name"] == "film.mkv"
    finally:
        connection.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_studio_server_rejects_bad_origin_and_host(tmp_path: Path) -> None:
    catalog = build_command_catalog(cast(TyperGroup, get_command(app)))
    server = create_studio_server(
        tmp_path,
        catalog,
        launch_token="test-launch-token",
        capabilities=(),
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = cast(tuple[str, int], server.server_address)
    connection = http.client.HTTPConnection(host, port, timeout=5)
    try:
        connection.request(
            "POST",
            "/api/v1/session?token=test-launch-token",
            headers={"Origin": "http://example.com"},
        )
        bad_origin = connection.getresponse()
        bad_origin.read()
        assert bad_origin.status == 403

        connection.request("GET", "/api/v1/status", headers={"Host": "example.com"})
        bad_host = connection.getresponse()
        bad_host.read()
        assert bad_host.status == 421
    finally:
        connection.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_studio_server_accepts_one_forwarded_loopback_port(tmp_path: Path) -> None:
    catalog = build_command_catalog(cast(TyperGroup, get_command(app)))
    forwarded_port = 9_080
    server = create_studio_server(
        tmp_path,
        catalog,
        launch_token="test-launch-token",
        capabilities=(),
        allowed_loopback_ports=frozenset({forwarded_port}),
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = cast(tuple[str, int], server.server_address)
    connection = http.client.HTTPConnection(host, port, timeout=5)
    forwarded_origin = f"http://127.0.0.1:{forwarded_port}"
    try:
        connection.request(
            "POST",
            "/api/v1/session?token=test-launch-token",
            headers={"Host": f"127.0.0.1:{forwarded_port}", "Origin": forwarded_origin},
        )
        response = connection.getresponse()
        response.read()

        assert response.status == 200
    finally:
        connection.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_studio_server_rejects_invalid_forwarded_port(tmp_path: Path) -> None:
    catalog = build_command_catalog(cast(TyperGroup, get_command(app)))

    with pytest.raises(InvalidInputError, match="between 1 and 65535"):
        create_studio_server(
            tmp_path,
            catalog,
            capabilities=(),
            allowed_loopback_ports=frozenset({0}),
        )


def test_studio_server_cancels_running_job(tmp_path: Path) -> None:
    catalog = build_command_catalog(cast(TyperGroup, get_command(app)))
    server = create_studio_server(
        tmp_path,
        catalog,
        launch_token="test-launch-token",
        capabilities=(),
        command_prefix=(sys.executable, "-c", "import time; time.sleep(30)"),
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = cast(tuple[str, int], server.server_address)
    origin = f"http://{host}:{port}"
    connection = http.client.HTTPConnection(host, port, timeout=5)
    try:
        connection.request(
            "POST",
            "/api/v1/session?token=test-launch-token",
            headers={"Origin": origin},
        )
        session_response = connection.getresponse()
        session_payload = json.loads(session_response.read())
        cookie = session_response.getheader("Set-Cookie")
        assert cookie is not None
        headers = {
            "Content-Type": "application/json",
            "Cookie": cookie.split(";", 1)[0],
            "Origin": origin,
            "X-LingoMux-CSRF": session_payload["csrf_token"],
        }
        body = json.dumps({"operation": {"command": "doctor"}}).encode()
        connection.request("POST", "/api/v1/jobs", body=body, headers=headers)
        submitted = connection.getresponse()
        job_id = json.loads(submitted.read())["job_id"]

        deadline = time.monotonic() + 5
        status = "queued"
        while time.monotonic() < deadline and status == "queued":
            connection.request(
                "GET",
                f"/api/v1/jobs/{job_id}",
                headers={"Cookie": headers["Cookie"]},
            )
            status = json.loads(connection.getresponse().read())["status"]
            time.sleep(0.01)
        assert status == "running"

        connection.request(
            "POST",
            f"/api/v1/jobs/{job_id}/cancel",
            headers={
                "Cookie": headers["Cookie"],
                "Origin": origin,
                "X-LingoMux-CSRF": headers["X-LingoMux-CSRF"],
            },
        )
        cancelled = connection.getresponse()
        cancelled_payload = json.loads(cancelled.read())
        assert cancelled.status == 200
        assert cancelled_payload["status"] == "cancel_requested"

        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and cancelled_payload["status"] != "cancelled":
            connection.request(
                "GET",
                f"/api/v1/jobs/{job_id}",
                headers={"Cookie": headers["Cookie"]},
            )
            cancelled_payload = json.loads(connection.getresponse().read())
            time.sleep(0.01)
        assert cancelled_payload["status"] == "cancelled"
    finally:
        connection.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_studio_server_downloads_job_artifact(tmp_path: Path) -> None:
    (tmp_path / "film.mkv").write_bytes(b"video")
    code = (
        "import pathlib,sys; "
        "output=sys.argv[sys.argv.index('--output')+1]; "
        "pathlib.Path(output).write_text('subtitle', encoding='utf-8')"
    )
    catalog = build_command_catalog(cast(TyperGroup, get_command(app)))
    server = create_studio_server(
        tmp_path,
        catalog,
        launch_token="test-launch-token",
        capabilities=(),
        command_prefix=(sys.executable, "-c", code),
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = cast(tuple[str, int], server.server_address)
    origin = f"http://{host}:{port}"
    connection = http.client.HTTPConnection(host, port, timeout=5)
    try:
        connection.request(
            "POST",
            "/api/v1/session?token=test-launch-token",
            headers={"Origin": origin},
        )
        session_response = connection.getresponse()
        session_payload = json.loads(session_response.read())
        cookie = session_response.getheader("Set-Cookie")
        assert cookie is not None
        session_cookie = cookie.split(";", 1)[0]
        headers = {
            "Content-Type": "application/json",
            "Cookie": session_cookie,
            "Origin": origin,
            "X-LingoMux-CSRF": session_payload["csrf_token"],
        }
        body = json.dumps(
            {
                "operation": {
                    "command": "transcribe-fast",
                    "values": {"media": "film.mkv", "output": "film.fa.srt"},
                }
            }
        ).encode()
        connection.request("POST", "/api/v1/jobs", body=body, headers=headers)
        submitted = connection.getresponse()
        job_payload = json.loads(submitted.read())
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and job_payload["status"] in {"queued", "running"}:
            connection.request(
                "GET",
                f"/api/v1/jobs/{job_payload['job_id']}",
                headers={"Cookie": session_cookie},
            )
            job_payload = json.loads(connection.getresponse().read())
            time.sleep(0.01)

        assert job_payload["status"] == "succeeded"
        assert job_payload["artifacts"][0]["path"] == "film.fa.srt"
        for invalid_index in ("missing", "9"):
            connection.request(
                "GET",
                f"/api/v1/jobs/{job_payload['job_id']}/artifacts/{invalid_index}",
                headers={"Cookie": session_cookie},
            )
            missing_artifact = connection.getresponse()
            missing_payload = json.loads(missing_artifact.read())
            assert missing_artifact.status == 404
            assert missing_payload["error"]["code"] == "artifact-not-found"

        connection.request(
            "GET",
            f"/api/v1/jobs/{job_payload['job_id']}/artifacts/0",
        )
        denied_download = connection.getresponse()
        denied_payload = json.loads(denied_download.read())
        assert denied_download.status == 401
        assert denied_payload["error"]["code"] == "session-required"

        connection.request(
            "GET",
            f"/api/v1/jobs/{job_payload['job_id']}/artifacts/0",
            headers={"Cookie": session_cookie},
        )
        download = connection.getresponse()
        assert download.status == 200
        assert download.getheader("Content-Type") == "application/x-subrip; charset=utf-8"
        assert download.getheader("Content-Disposition") == (
            "attachment; filename*=UTF-8''film.fa.srt"
        )
        assert download.read() == b"subtitle"

        artifact_path = tmp_path / "film.fa.srt"
        deadline = time.monotonic() + 1
        while True:
            try:
                artifact_path.unlink()
                break
            except PermissionError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.01)
        connection.request(
            "GET",
            f"/api/v1/jobs/{job_payload['job_id']}/artifacts/0",
            headers={"Cookie": session_cookie},
        )
        deleted = connection.getresponse()
        deleted_payload = json.loads(deleted.read())
        assert deleted.status == 404
        assert deleted_payload["error"]["code"] == "artifact-unavailable"

        artifact_path.write_bytes(b"replaced")
        connection.request(
            "GET",
            f"/api/v1/jobs/{job_payload['job_id']}/artifacts/0",
            headers={"Cookie": session_cookie},
        )
        changed = connection.getresponse()
        changed_payload = json.loads(changed.read())
        assert changed.status == 409
        assert changed_payload["error"]["code"] == "artifact-changed"
    finally:
        connection.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
