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
    assert "studio" in invoked.stdout
    assert "stopped" in invoked.stdout
    assert server.closed is True
