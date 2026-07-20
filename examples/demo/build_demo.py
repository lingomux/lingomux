from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import uuid
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the generated LingoMux demo media")
    parser.add_argument("--overwrite", action="store_true", help="Replace generated source.mkv")
    parser.add_argument("--output", type=Path, help="Write the MKV to this path")
    arguments = parser.parse_args()

    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise SystemExit("ffmpeg is not available on PATH")

    demo = Path(__file__).resolve().parent
    output = arguments.output.resolve() if arguments.output else demo / "generated" / "source.mkv"
    if output.exists() and not arguments.overwrite:
        raise SystemExit(f"output already exists: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(
        f".{output.stem}.lingomux.tmp.{uuid.uuid4().hex}{output.suffix.lower()}"
    )

    try:
        subprocess.run(
            (
                ffmpeg,
                "-nostdin",
                "-hide_banner",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=0x111827:s=640x360:r=24:d=6",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:sample_rate=48000:duration=6",
                "-i",
                str(demo / "source.en.srt"),
                "-map",
                "0:v",
                "-map",
                "1:a",
                "-map",
                "2:s",
                "-c:v",
                "mpeg4",
                "-q:v",
                "5",
                "-c:a",
                "aac",
                "-c:s",
                "srt",
                "-metadata:s:s:0",
                "language=eng",
                "-metadata:s:s:0",
                "title=English",
                "-f",
                "matroska",
                str(temporary),
            ),
            check=True,
        )
        os.replace(temporary, output)
    finally:
        temporary.unlink(missing_ok=True)
    print(output)


if __name__ == "__main__":
    main()
