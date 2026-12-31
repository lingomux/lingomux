from __future__ import annotations

import json
import mimetypes
import secrets
import threading
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from typing import cast
from urllib.parse import parse_qs, quote, urlsplit

from pydantic import ValidationError

from lingomux.errors import LingoMuxError
from lingomux.review.models import ReviewSaveRequest, ReviewSaveResult
from lingomux.review.ranges import parse_byte_range
from lingomux.review.session import load_review_document, save_review_document

MAXIMUM_REQUEST_BYTES = 25_000_000
STATIC_TYPES = {
    "app.css": "text/css; charset=utf-8",
    "app.js": "text/javascript; charset=utf-8",
    "save-state.js": "text/javascript; charset=utf-8",
}


@dataclass(frozen=True, slots=True)
class ReviewServerState:
    media: Path
    subtitle: Path
    language: str
    token: str
    save_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def save_document(self, request: ReviewSaveRequest) -> ReviewSaveResult:
        with self.save_lock:
            return save_review_document(self.subtitle, request)


class ReviewHttpServer(ThreadingHTTPServer):
    review_state: ReviewServerState


def create_review_server(
    media: Path,
    subtitle: Path,
    *,
    language: str,
    host: str = "127.0.0.1",
    port: int = 0,
    token: str | None = None,
) -> ReviewHttpServer:
    source_media = media.resolve()
    source_subtitle = subtitle.resolve()
    if not source_media.is_file():
        raise ValueError(f"Media file does not exist: {source_media}")
    load_review_document(source_subtitle, language=language)
    server = ReviewHttpServer((host, port), ReviewRequestHandler)
    server.review_state = ReviewServerState(
        media=source_media,
        subtitle=source_subtitle,
        language=language,
        token=token or secrets.token_urlsafe(24),
    )
    return server


def review_server_url(server: ReviewHttpServer) -> str:
    host, port = cast(tuple[str, int], server.server_address)
    token = quote(server.review_state.token, safe="")
    return f"http://{host}:{port}/?token={token}"


class ReviewRequestHandler(BaseHTTPRequestHandler):
    @property
    def review_server(self) -> ReviewHttpServer:
        return cast(ReviewHttpServer, self.server)

    def do_GET(self) -> None:
        route = urlsplit(self.path).path
        if route == "/":
            self._send_static("index.html", "text/html; charset=utf-8")
        elif route in {"/app.css", "/app.js", "/save-state.js"}:
            name = route.removeprefix("/")
            self._send_static(name, STATIC_TYPES[name])
        elif route == "/api/document":
            if self._authorized():
                self._send_document()
        elif route == "/media":
            if self._authorized():
                self._send_media()
        else:
            self.send_error(HTTPStatus.NOT_FOUND)

    def do_PUT(self) -> None:
        if urlsplit(self.path).path != "/api/document":
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        if not self._authorized():
            return
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            self._send_text(HTTPStatus.BAD_REQUEST, "Invalid Content-Length")
            return
        if not 0 < length <= MAXIMUM_REQUEST_BYTES:
            self._send_text(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Review request is too large")
            return
        try:
            payload = json.loads(self.rfile.read(length))
            request = ReviewSaveRequest.model_validate(payload)
            result = self.review_server.review_state.save_document(request)
        except (json.JSONDecodeError, UnicodeDecodeError, ValidationError) as error:
            self._send_text(HTTPStatus.BAD_REQUEST, f"Invalid review document: {error}")
            return
        except LingoMuxError as error:
            self._send_text(HTTPStatus.CONFLICT, str(error))
            return
        self._send_json(HTTPStatus.OK, result.model_dump(mode="json"))

    def _authorized(self) -> bool:
        query = parse_qs(urlsplit(self.path).query)
        supplied = query.get("token", [""])[0]
        if not secrets.compare_digest(supplied, self.review_server.review_state.token):
            self._send_text(HTTPStatus.FORBIDDEN, "Review token is invalid")
            return False
        return True

    def _send_document(self) -> None:
        try:
            document = load_review_document(
                self.review_server.review_state.subtitle,
                language=self.review_server.review_state.language,
            )
        except LingoMuxError as error:
            self._send_text(HTTPStatus.BAD_REQUEST, str(error))
            return
        self._send_json(HTTPStatus.OK, document.model_dump(mode="json"))

    def _send_static(self, name: str, content_type: str) -> None:
        content = files("lingomux.review").joinpath("static", name).read_bytes()
        self.send_response(HTTPStatus.OK)
        self._security_headers()
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def _send_media(self) -> None:
        media = self.review_server.review_state.media
        size = media.stat().st_size
        try:
            selected = parse_byte_range(self.headers.get("Range"), size=size)
        except LingoMuxError:
            self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
            self.send_header("Content-Range", f"bytes */{size}")
            self.end_headers()
            return
        partial = self.headers.get("Range") is not None
        self.send_response(HTTPStatus.PARTIAL_CONTENT if partial else HTTPStatus.OK)
        self._security_headers()
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(selected.length))
        self.send_header(
            "Content-Type", mimetypes.guess_type(media.name)[0] or "application/octet-stream"
        )
        if partial:
            self.send_header("Content-Range", selected.content_range)
        self.end_headers()
        with media.open("rb") as source:
            source.seek(selected.start)
            remaining = selected.length
            while remaining:
                block = source.read(min(64 * 1024, remaining))
                if not block:
                    break
                self.wfile.write(block)
                remaining -= len(block)

    def _send_json(self, status: HTTPStatus, payload: object) -> None:
        content = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self._security_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def _send_text(self, status: HTTPStatus, message: str) -> None:
        content = message.encode("utf-8", errors="replace")
        self.send_response(status)
        self._security_headers()
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def _security_headers(self) -> None:
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; media-src 'self'; "
            "connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
        )
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")

    def log_message(self, format: str, *args: object) -> None:
        return
