from __future__ import annotations

import subprocess
import sys
from importlib.resources import files


def main() -> None:
    studio = files("lingomux.studio").joinpath("static")
    for name in ("index.html", "app.css", "app.js"):
        content = studio.joinpath(name).read_bytes()
        if not content:
            raise RuntimeError(f"Installed Studio asset is empty: {name}")
    schema = files("lingomux.schemas").joinpath("manifest-v3.schema.json").read_bytes()
    if not schema:
        raise RuntimeError("Installed manifest schema is empty")
    subprocess.run(
        [sys.executable, "-I", "-m", "lingomux", "--version"],
        check=True,
    )
    print("Installed package check passed")


if __name__ == "__main__":
    main()
