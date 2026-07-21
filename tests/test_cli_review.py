from pathlib import Path

from pytest import MonkeyPatch
from typer.testing import CliRunner

from lingomux.cli import app

runner = CliRunner()


def test_review_command_stops_cleanly(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "film.mp4"
    subtitle = tmp_path / "film.srt"
    media.write_bytes(b"fixture")
    subtitle.write_text(
        "1\n00:00:01,000 --> 00:00:02,000\nHello\n",
        encoding="utf-8",
    )

    class FakeServer:
        closed = False

        def serve_forever(self) -> None:
            raise KeyboardInterrupt

        def server_close(self) -> None:
            self.closed = True

    server = FakeServer()

    def fake_create(*args: object, **kwargs: object) -> FakeServer:
        return server

    def fake_url(value: object) -> str:
        assert value is server
        return "http://127.0.0.1:8080/?token=example"

    monkeypatch.setattr("lingomux.cli.create_review_server", fake_create)
    monkeypatch.setattr("lingomux.cli.review_server_url", fake_url)

    invoked = runner.invoke(
        app,
        ["review", str(media), str(subtitle), "--language", "en", "--no-open"],
    )

    assert invoked.exit_code == 0
    assert "127.0.0.1:8080" in invoked.stdout
    assert "stopped" in invoked.stdout
    assert server.closed
