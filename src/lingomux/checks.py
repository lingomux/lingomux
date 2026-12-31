from __future__ import annotations

import argparse
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Check:
    name: str
    command: tuple[str, ...]


STATIC_CHECKS = (
    Check("locked dependencies", ("uv", "lock", "--check")),
    Check("formatting", ("uv", "run", "ruff", "format", "--check", ".")),
    Check("lint", ("uv", "run", "ruff", "check", ".")),
    Check("types", ("uv", "run", "pyright")),
    Check(
        "Studio JavaScript",
        ("node", "--check", "src/lingomux/studio/static/app.js"),
    ),
    Check(
        "Studio draft JavaScript",
        ("node", "--check", "src/lingomux/studio/static/drafts.js"),
    ),
    Check(
        "Studio preference JavaScript",
        ("node", "--check", "src/lingomux/studio/static/preferences.js"),
    ),
    Check(
        "Studio draft tests",
        ("node", "--test", "tests/js/studio_drafts.test.mjs"),
    ),
    Check(
        "Studio preference tests",
        ("node", "--test", "tests/js/studio_preferences.test.mjs"),
    ),
    Check(
        "Review save state JavaScript",
        ("node", "--check", "src/lingomux/review/static/save-state.js"),
    ),
    Check(
        "Review save state tests",
        ("node", "--test", "tests/js/review_save_state.test.mjs"),
    ),
)
FULL_TESTS = Check(
    "tests and coverage",
    ("uv", "run", "pytest", "--cov=lingomux", "--cov-report=term-missing", "-q"),
)
UNIT_TESTS = Check(
    "tests without media integration",
    ("uv", "run", "pytest", "-m", "not integration", "-q"),
)


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Run the checks used by LingoMux CI.")
    parser.add_argument(
        "--tests",
        choices=("full", "unit", "none"),
        default="full",
        help="Select the test group. The default includes coverage and media integration.",
    )
    options = parser.parse_args(argv)
    checks = list(STATIC_CHECKS)
    if options.tests == "full":
        checks.append(FULL_TESTS)
    elif options.tests == "unit":
        checks.append(UNIT_TESTS)
    run_checks(checks)


def run_checks(checks: Sequence[Check]) -> None:
    for check in checks:
        print(f"check       {check.name}", flush=True)
        subprocess.run(check.command, check=True)
    print(f"passed      {len(checks)} checks", flush=True)
