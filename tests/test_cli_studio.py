from pathlib import Path
from typing import cast

from pytest import MonkeyPatch
from typer.testing import CliRunner

from lingomux.cli import app
from lingomux.studio import CommandDefinition

runner = CliRunner()


def test_ui_command_starts_in_selected_workspace(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    class FakeServer:
        closed = False

        def serve_forever(self) -> None:
            raise KeyboardInterrupt

        def server_close(self) -> None:
            self.closed = True

    server = FakeServer()
    seen: dict[str, object] = {}

    def fake_create(workspace: Path, catalog: object, **options: object) -> FakeServer:
        seen["workspace"] = workspace
        seen["catalog"] = catalog
        seen["options"] = options
        return server

    def fake_url(value: object) -> str:
        assert value is server
        return "http://127.0.0.1:8090/?token=example"

    monkeypatch.setattr("lingomux.cli.create_studio_server", fake_create)
    monkeypatch.setattr("lingomux.cli.studio_server_url", fake_url)

    invoked = runner.invoke(
        app,
        ["ui", "--workspace", str(tmp_path), "--port", "8090", "--no-open"],
    )

    assert invoked.exit_code == 0
    assert seen["workspace"] == tmp_path
    assert seen["options"] == {"port": 8090}
    catalog = cast(tuple[CommandDefinition, ...], seen["catalog"])
    assert "transcribe-fast" in {item.name for item in catalog}
    assert "mobile" not in {item.name for item in catalog}
    assert "studio" in invoked.stdout
    assert "stopped" in invoked.stdout
    assert server.closed is True


def test_mobile_command_prints_tunnel_and_phone_url(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    class FakeSessions:
        launch_token = "secret token"

    class FakeState:
        sessions = FakeSessions()

    class FakeServer:
        server_address = ("127.0.0.1", 8090)
        studio_state = FakeState()
        closed = False

        def serve_forever(self) -> None:
            raise KeyboardInterrupt

        def server_close(self) -> None:
            self.closed = True

    server = FakeServer()
    seen: dict[str, object] = {}

    def fake_create(workspace: Path, catalog: object, **options: object) -> FakeServer:
        seen["workspace"] = workspace
        seen["catalog"] = catalog
        seen["options"] = options
        return server

    monkeypatch.setattr("lingomux.cli.create_studio_server", fake_create)

    invoked = runner.invoke(
        app,
        [
            "mobile",
            "--ssh",
            "iman@desktop",
            "--workspace",
            str(tmp_path),
            "--port",
            "8090",
            "--phone-port",
            "9080",
        ],
    )

    assert invoked.exit_code == 0
    assert seen["workspace"] == tmp_path
    assert seen["options"] == {
        "allowed_loopback_ports": frozenset({9080}),
        "port": 8090,
    }
    catalog = cast(tuple[CommandDefinition, ...], seen["catalog"])
    assert "ui" not in {item.name for item in catalog}
    assert "mobile" not in {item.name for item in catalog}
    assert "http://127.0.0.1:9080/?token=secret%20token" in invoked.stdout
    assert "ssh -N -L 9080:127.0.0.1:8090 iman@desktop" in invoked.stdout
    assert "keep the tunnel and phone URL private" in invoked.stdout
    assert "stopped" in invoked.stdout
    assert server.closed is True
