from __future__ import annotations

import json
from pathlib import Path

from lingomux.manifest import JobManifest, PipelineManifest
from lingomux.model_records import ModelInventory

ROOT = Path(__file__).resolve().parents[1]
SCHEMAS = {
    ROOT / "src" / "lingomux" / "schemas" / "model-inventory-v1.schema.json": ModelInventory,
    ROOT / "src" / "lingomux" / "schemas" / "manifest-v3.schema.json": PipelineManifest,
    ROOT / "src" / "lingomux" / "schemas" / "manifest-v4.schema.json": JobManifest,
}


def main() -> None:
    for output, model in SCHEMAS.items():
        output.write_text(
            json.dumps(model.model_json_schema(), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
            newline="\n",
        )


if __name__ == "__main__":
    main()
