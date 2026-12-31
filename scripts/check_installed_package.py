from __future__ import annotations

import subprocess
import sys
import threading
from http.client import HTTPConnection
from importlib.resources import files
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import cast

from typer.core import TyperGroup
from typer.main import get_command

from lingomux.cli import app
from lingomux.studio import build_command_catalog, create_studio_server


def main() -> None:
    studio = files("lingomux.studio").joinpath("static")
    for name in ("index.html", "app.css", "drafts.js", "preferences.js", "app.js"):
        content = studio.joinpath(name).read_bytes()
        if not content:
            raise RuntimeError(f"Installed Studio asset is empty: {name}")
    review = files("lingomux.review").joinpath("static")
    for name in ("index.html", "app.css", "save-state.js", "app.js"):
        content = review.joinpath(name).read_bytes()
        if not content:
            raise RuntimeError(f"Installed Review asset is empty: {name}")
    schema = files("lingomux.schemas").joinpath("manifest-v3.schema.json").read_bytes()
    if not schema:
        raise RuntimeError("Installed manifest schema is empty")
    subprocess.run(
        [sys.executable, "-I", "-m", "lingomux", "--version"],
        check=True,
    )
    check_studio_server()
    print("Installed package check passed")


def check_studio_server() -> None:
    with TemporaryDirectory(prefix="lingomux-wheel-") as directory:
        catalog = build_command_catalog(
            cast(TyperGroup, get_command(app)), excluded=frozenset({"ui"})
        )
        server = create_studio_server(
            Path(directory),
            catalog,
            launch_token="package-check-token",
            capabilities=(),
        )
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        host, port = cast(tuple[str, int], server.server_address)
        connection = HTTPConnection(host, port, timeout=5)
        try:
            origin = f"http://{host}:{port}"
            connection.request(
                "POST",
                "/api/v1/session?token=package-check-token",
                headers={"Origin": origin},
            )
            session = connection.getresponse()
            session.read()
            if session.status != 200:
                raise RuntimeError(f"Installed Studio session returned HTTP {session.status}")
            connection.request("GET", "/app.js")
            asset = connection.getresponse()
            content = asset.read()
            if asset.status != 200 or not content:
                raise RuntimeError(f"Installed Studio asset returned HTTP {asset.status}")
        finally:
            connection.close()
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


if __name__ == "__main__":
    main()
