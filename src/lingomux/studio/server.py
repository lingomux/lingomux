from __future__ import annotations

import json
import mimetypes
import os
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from typing import cast
from urllib.parse import parse_qs, quote, urlsplit

from pydantic import ValidationError

from lingomux import __version__
from lingomux.errors import InvalidInputError, LingoMuxError, sanitize_external_text
from lingomux.studio.auth import StudioSessionStore, StudioSessionTokens, session_cookie
from lingomux.studio.capabilities import StudioCapability, collect_studio_capabilities
from lingomux.studio.jobs import StudioJobManager
from lingomux.studio.media import inspect_workspace_media
from lingomux.studio.models import (
    CommandDefinition,
    CommandRequest,
    StudioJobRequest,
    StudioSession,
    StudioStatus,
)
from lingomux.studio.preview import preview_command
from lingomux.studio.recipes import StudioRecipe, build_recipe_catalog
from lingomux.studio.workspace import StudioWorkspace, validate_workspace_request

STATIC_TYPES = {
    "app.css": "text/css; charset=utf-8",
    "app.js": "text/javascript; charset=utf-8",
    "drafts.js": "text/javascript; charset=utf-8",
    "preferences.js": "text/javascript; charset=utf-8",
    "index.html": "text/html; charset=utf-8",
}
ARTIFACT_TYPES = {
    ".ass": "text/x-ssa; charset=utf-8",
    ".srt": "application/x-subrip; charset=utf-8",
    ".ssa": "text/x-ssa; charset=utf-8",
    ".vtt": "text/vtt; charset=utf-8",
}
MAXIMUM_API_BYTES = 1_000_000


@dataclass(frozen=True, slots=True)
class StudioServerState:
    workspace: StudioWorkspace
    catalog: tuple[CommandDefinition, ...]
    recipes: tuple[StudioRecipe, ...]
    capabilities: tuple[StudioCapability, ...]
    refresh_capabilities: bool
    sessions: StudioSessionStore
    jobs: StudioJobManager
    allowed_loopback_ports: frozenset[int]


class StudioHttpServer(ThreadingHTTPServer):
    studio_state: StudioServerState
    request_timeout: float

    def server_close(self) -> None:
        self.studio_state.jobs.close(wait=False)
        super().server_close()


def create_studio_server(
    workspace: Path,
    catalog: tuple[CommandDefinition, ...],
    *,
    host: str = "127.0.0.1",
    port: int = 0,
    launch_token: str | None = None,
    capabilities: tuple[StudioCapability, ...] | None = None,
    command_prefix: tuple[str, ...] | None = None,
    request_timeout: float = 15.0,
    allowed_loopback_ports: frozenset[int] | None = None,
) -> StudioHttpServer:
    if host != "127.0.0.1":
        raise InvalidInputError("Studio server must bind to 127.0.0.1")
    if not 0.05 <= request_timeout <= 300:
        raise InvalidInputError("Studio request timeout must be between 0.05 and 300 seconds")
    extra_ports = allowed_loopback_ports or frozenset()
    if any(port_number < 1 or port_number > 65_535 for port_number in extra_ports):
        raise InvalidInputError("Studio loopback ports must be between 1 and 65535")
    selected_workspace = StudioWorkspace(workspace)
    sessions = StudioSessionStore(launch_token)
    jobs = StudioJobManager(catalog, selected_workspace, command_prefix=command_prefix)
    try:
        server = StudioHttpServer((host, port), StudioRequestHandler)
    except OSError:
        jobs.close(wait=False)
        raise
    server.studio_state = StudioServerState(
        workspace=selected_workspace,
        catalog=catalog,
        recipes=build_recipe_catalog(catalog),
        capabilities=capabilities or (),
        refresh_capabilities=capabilities is None,
        sessions=sessions,
        jobs=jobs,
        allowed_loopback_ports=frozenset(
            {cast(tuple[str, int], server.server_address)[1], *extra_ports}
        ),
    )
    server.request_timeout = request_timeout
    return server


def studio_server_url(server: StudioHttpServer) -> str:
    host, port = cast(tuple[str, int], server.server_address)
    token = quote(server.studio_state.sessions.launch_token, safe="")
    return f"http://{host}:{port}/?token={token}"


class StudioRequestHandler(BaseHTTPRequestHandler):
    request_body_consumed: bool

    def setup(self) -> None:
        super().setup()
        self.connection.settimeout(self.studio_server.request_timeout)
        self.request_body_consumed = False

    @property
    def studio_server(self) -> StudioHttpServer:
        return cast(StudioHttpServer, self.server)

    def do_GET(self) -> None:
        if not self._valid_host():
            return
        route = urlsplit(self.path).path
        if route == "/":
            self._send_static("index.html")
            return
        if route in {"/app.css", "/app.js", "/drafts.js", "/preferences.js"}:
            self._send_static(route.removeprefix("/"))
            return
        session = self._authorized_session()
        if session is None:
            return
        if route == "/api/v1/session":
            payload = StudioSession(csrf_token=session.csrf_token)
            self._send_json(HTTPStatus.OK, payload.model_dump(mode="json"))
        elif route == "/api/v1/status":
            self._send_status()
        elif route == "/api/v1/commands":
            self._send_json(
                HTTPStatus.OK,
                [item.model_dump(mode="json") for item in self.studio_server.studio_state.catalog],
            )
        elif route == "/api/v1/recipes":
            self._send_json(
                HTTPStatus.OK,
                [item.model_dump(mode="json") for item in self.studio_server.studio_state.recipes],
            )
        elif route == "/api/v1/files":
            query = parse_qs(urlsplit(self.path).query)
            selected = query.get("path", ["."])[0]
            self._send_listing(selected)
        elif route == "/api/v1/media":
            query = parse_qs(urlsplit(self.path).query)
            selected = query.get("path", [""])[0]
            self._send_media_inspection(selected)
        elif route == "/api/v1/jobs":
            self._send_json(
                HTTPStatus.OK,
                [
                    item.model_dump(mode="json")
                    for item in self.studio_server.studio_state.jobs.list()
                ],
            )
        elif route.startswith("/api/v1/jobs/"):
            self._send_job_resource(route.removeprefix("/api/v1/jobs/"))
        else:
            self._send_error(HTTPStatus.NOT_FOUND, "route-not-found", "Route was not found")

    def do_POST(self) -> None:
        if not self._valid_host() or not self._valid_origin():
            return
        route = urlsplit(self.path).path
        if route == "/api/v1/session":
            self._bootstrap_session()
            return
        session = self._authorized_session()
        if session is None or not self._valid_csrf(session):
            return
        if route == "/api/v1/preview":
            self._preview_command()
            return
        if route == "/api/v1/jobs":
            self._create_job()
            return
        if route.startswith("/api/v1/jobs/") and route.endswith("/cancel"):
            job_id = route.removeprefix("/api/v1/jobs/").removesuffix("/cancel")
            self._cancel_job(job_id)
            return
        self._send_error(HTTPStatus.NOT_FOUND, "route-not-found", "Route was not found")

    def do_DELETE(self) -> None:
        self._method_not_allowed()

    def do_HEAD(self) -> None:
        self._method_not_allowed()

    def do_OPTIONS(self) -> None:
        self._method_not_allowed()

    def do_PATCH(self) -> None:
        self._method_not_allowed()

    def do_PUT(self) -> None:
        self._method_not_allowed()

    def do_TRACE(self) -> None:
        self._method_not_allowed()

    def _method_not_allowed(self) -> None:
        if not self._valid_host():
            return
        self._send_json(
            HTTPStatus.METHOD_NOT_ALLOWED,
            {
                "error": {
                    "code": "method-not-allowed",
                    "message": "HTTP method is not allowed",
                }
            },
            headers={"Allow": "GET, POST"},
        )

    def _bootstrap_session(self) -> None:
        query = parse_qs(urlsplit(self.path).query)
        supplied = query.get("token", [""])[0]
        try:
            session = self.studio_server.studio_state.sessions.bootstrap(supplied)
        except InvalidInputError as error:
            self._send_error(HTTPStatus.FORBIDDEN, "invalid-launch-token", str(error))
            return
        payload = StudioSession(csrf_token=session.csrf_token)
        self._send_json(
            HTTPStatus.OK,
            payload.model_dump(mode="json"),
            headers={"Set-Cookie": session_cookie(session.session_token)},
        )

    def _send_status(self) -> None:
        state = self.studio_server.studio_state
        capabilities = (
            collect_studio_capabilities() if state.refresh_capabilities else state.capabilities
        )
        status = StudioStatus(
            version=__version__,
            workspace=state.workspace.root,
            capabilities=tuple(item.model_dump(mode="json") for item in capabilities),
        )
        self._send_json(HTTPStatus.OK, status.model_dump(mode="json"))

    def _preview_command(self) -> None:
        request = self._read_command_request()
        if request is None:
            return
        state = self.studio_server.studio_state
        try:
            validated = validate_workspace_request(state.catalog, request, state.workspace)
            preview = preview_command(state.catalog, validated)
        except LingoMuxError as error:
            self._send_error(HTTPStatus.BAD_REQUEST, "invalid-command", str(error))
            return
        self._send_json(HTTPStatus.OK, preview.model_dump(mode="json"))

    def _create_job(self) -> None:
        request = self._read_job_request()
        if request is None:
            return
        try:
            snapshot = self.studio_server.studio_state.jobs.submit(request)
        except LingoMuxError as error:
            self._send_error(HTTPStatus.BAD_REQUEST, "invalid-job", str(error))
            return
        self._send_json(HTTPStatus.ACCEPTED, snapshot.model_dump(mode="json"))

    def _send_job(self, job_id: str) -> None:
        try:
            snapshot = self.studio_server.studio_state.jobs.get(job_id)
        except LingoMuxError as error:
            self._send_error(HTTPStatus.NOT_FOUND, "job-not-found", str(error))
            return
        self._send_json(HTTPStatus.OK, snapshot.model_dump(mode="json"))

    def _send_job_resource(self, resource: str) -> None:
        parts = resource.split("/")
        if len(parts) == 1:
            self._send_job(parts[0])
            return
        if len(parts) == 3 and parts[1] == "artifacts":
            try:
                artifact_index = int(parts[2])
            except ValueError:
                artifact_index = -1
            self._send_artifact(parts[0], artifact_index)
            return
        self._send_error(HTTPStatus.NOT_FOUND, "route-not-found", "Route was not found")

    def _send_artifact(self, job_id: str, artifact_index: int) -> None:
        try:
            snapshot = self.studio_server.studio_state.jobs.get(job_id)
            artifact = snapshot.artifacts[artifact_index] if artifact_index >= 0 else None
        except (LingoMuxError, IndexError):
            artifact = None
        if artifact is None:
            self._send_error(HTTPStatus.NOT_FOUND, "artifact-not-found", "Artifact was not found")
            return
        try:
            path = self.studio_server.studio_state.workspace.resolve(artifact.path)
            source = path.open("rb")
            status = os.fstat(source.fileno())
        except (LingoMuxError, OSError):
            self._send_error(
                HTTPStatus.NOT_FOUND,
                "artifact-unavailable",
                "Artifact is no longer available",
            )
            return
        marker = (status.st_dev, status.st_ino, status.st_size, status.st_mtime_ns)
        expected = (
            artifact.device,
            artifact.file_id,
            artifact.size_bytes,
            artifact.modified_ns,
        )
        if marker != expected:
            source.close()
            self._send_error(
                HTTPStatus.CONFLICT,
                "artifact-changed",
                "Artifact changed after the job finished",
            )
            return
        content_type = ARTIFACT_TYPES.get(
            path.suffix.casefold(),
            mimetypes.guess_type(artifact.name)[0] or "application/octet-stream",
        )
        self.send_response(HTTPStatus.OK)
        self._security_headers()
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(status.st_size))
        self.send_header(
            "Content-Disposition",
            f"attachment; filename*=UTF-8''{quote(artifact.name, safe='')}",
        )
        self.end_headers()
        with source:
            try:
                while chunk := source.read(64 * 1024):
                    self.wfile.write(chunk)
            except (BrokenPipeError, ConnectionResetError):
                return

    def _cancel_job(self, job_id: str) -> None:
        try:
            snapshot = self.studio_server.studio_state.jobs.cancel(job_id)
        except LingoMuxError as error:
            self._send_error(HTTPStatus.NOT_FOUND, "job-not-found", str(error))
            return
        self._send_json(HTTPStatus.OK, snapshot.model_dump(mode="json"))

    def _send_listing(self, selected: str) -> None:
        try:
            listing = self.studio_server.studio_state.workspace.listing(selected)
        except LingoMuxError as error:
            self._send_error(HTTPStatus.BAD_REQUEST, "invalid-workspace-path", str(error))
            return
        self._send_json(HTTPStatus.OK, listing.model_dump(mode="json"))

    def _send_media_inspection(self, selected: str) -> None:
        try:
            inspection = inspect_workspace_media(
                self.studio_server.studio_state.workspace,
                selected,
            )
        except LingoMuxError as error:
            self._send_error(HTTPStatus.BAD_REQUEST, "media-inspection-failed", str(error))
            return
        self._send_json(HTTPStatus.OK, inspection.model_dump(mode="json"))

    def _authorized_session(self) -> StudioSessionTokens | None:
        session = self.studio_server.studio_state.sessions.session_from_cookie(
            self.headers.get("Cookie")
        )
        if session is None:
            self._send_error(
                HTTPStatus.UNAUTHORIZED,
                "session-required",
                "Studio session is required",
            )
        return session

    def _valid_csrf(self, session: StudioSessionTokens) -> bool:
        supplied = self.headers.get("X-LingoMux-CSRF")
        if not self.studio_server.studio_state.sessions.valid_csrf(session, supplied):
            self._discard_request_body()
            self._send_error(HTTPStatus.FORBIDDEN, "invalid-csrf", "CSRF token is invalid")
            return False
        return True

    def _read_command_request(self) -> CommandRequest | None:
        payload = self._read_json_payload()
        if payload is None:
            return None
        try:
            return CommandRequest.model_validate(payload)
        except ValidationError as error:
            self._send_error(HTTPStatus.BAD_REQUEST, "invalid-json", str(error))
            return None

    def _read_job_request(self) -> StudioJobRequest | None:
        payload = self._read_json_payload()
        if payload is None:
            return None
        try:
            return StudioJobRequest.model_validate(payload)
        except ValidationError as error:
            self._send_error(HTTPStatus.BAD_REQUEST, "invalid-json", str(error))
            return None

    def _read_json_payload(self) -> object | None:
        content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().casefold()
        if content_type != "application/json":
            self._discard_request_body()
            self._send_error(
                HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
                "json-required",
                "Content-Type must be application/json",
            )
            return None
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            length = -1
        if length < 1:
            self._send_error(HTTPStatus.BAD_REQUEST, "invalid-length", "Request body is empty")
            return None
        if length > MAXIMUM_API_BYTES:
            self._send_error(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                "request-too-large",
                "Request body is too large",
            )
            return None
        try:
            content = self.rfile.read(length)
            self.request_body_consumed = True
            return json.loads(content)
        except TimeoutError:
            self.request_body_consumed = True
            self._send_error(
                HTTPStatus.REQUEST_TIMEOUT,
                "request-timeout",
                "Request body was not received in time",
            )
            return None
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            self._send_error(HTTPStatus.BAD_REQUEST, "invalid-json", str(error))
            return None

    def _discard_request_body(self) -> None:
        if self.request_body_consumed:
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0 or length > MAXIMUM_API_BYTES:
            return
        remaining = length
        try:
            while remaining:
                chunk = self.rfile.read(min(remaining, 64 * 1024))
                if not chunk:
                    break
                remaining -= len(chunk)
        except (OSError, TimeoutError):
            pass
        finally:
            self.request_body_consumed = True

    def _valid_host(self) -> bool:
        supplied = self.headers.get("Host", "")
        host, _port = cast(tuple[str, int], self.studio_server.server_address)
        allowed = {
            value
            for port in self.studio_server.studio_state.allowed_loopback_ports
            for value in (f"{host}:{port}", f"localhost:{port}")
        }
        if supplied not in allowed:
            self._send_error(HTTPStatus.MISDIRECTED_REQUEST, "invalid-host", "Host is not allowed")
            return False
        return True

    def _valid_origin(self) -> bool:
        supplied = self.headers.get("Origin", "")
        host, _port = cast(tuple[str, int], self.studio_server.server_address)
        allowed = {
            value
            for port in self.studio_server.studio_state.allowed_loopback_ports
            for value in (f"http://{host}:{port}", f"http://localhost:{port}")
        }
        if supplied not in allowed:
            self._send_error(HTTPStatus.FORBIDDEN, "invalid-origin", "Origin is not allowed")
            return False
        return True

    def _send_static(self, name: str) -> None:
        try:
            content = files("lingomux.studio").joinpath("static", name).read_bytes()
        except FileNotFoundError:
            self._send_error(HTTPStatus.NOT_FOUND, "asset-not-found", "Asset was not found")
            return
        self.send_response(HTTPStatus.OK)
        self._security_headers()
        self.send_header("Content-Type", STATIC_TYPES[name])
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(content)

    def _send_json(
        self,
        status: HTTPStatus,
        payload: object,
        *,
        headers: dict[str, str] | None = None,
    ) -> None:
        content = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self._security_headers()
        if headers:
            for name, value in headers.items():
                self.send_header(name, value)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def _send_error(self, status: HTTPStatus, code: str, message: str) -> None:
        self._send_json(
            status,
            {"error": {"code": code, "message": sanitize_external_text(message)}},
        )

    def _security_headers(self) -> None:
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            "media-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; "
            "frame-ancestors 'none'; form-action 'none'",
        )
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")

    def log_message(self, format: str, *args: object) -> None:
        return
