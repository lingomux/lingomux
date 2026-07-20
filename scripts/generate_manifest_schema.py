from __future__ import annotations

import json
from pathlib import Path

from lingomux.manifest import PipelineManifest

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "src" / "lingomux" / "schemas" / "manifest-v3.schema.json"


def main() -> None:
    schema = PipelineManifest.model_json_schema()
    OUTPUT.write_text(
        json.dumps(schema, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )


if __name__ == "__main__":
    main()
