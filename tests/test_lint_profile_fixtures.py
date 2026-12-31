from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from lingomux.subtitles.profiles import LINT_PROFILE_REGISTRY, get_lint_profile
from lingomux.subtitles.quality import lint_document
from lingomux.subtitles.srt import read_srt

FIXTURE_ROOT = Path(__file__).parents[1] / "examples" / "lint-profiles"


@dataclass(frozen=True, slots=True)
class LintFixtureCase:
    id: str
    profile: str
    language: str
    path: str
    expected_codes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class LintFixtureManifest:
    version: int
    license: str
    cases: tuple[LintFixtureCase, ...]


def load_fixture_manifest() -> LintFixtureManifest:
    loaded: object = json.loads((FIXTURE_ROOT / "manifest.json").read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    payload = cast(dict[str, object], loaded)
    version = payload.get("version")
    license_id = payload.get("license")
    loaded_cases = payload.get("cases")
    assert isinstance(version, int)
    assert isinstance(license_id, str)
    assert isinstance(loaded_cases, list)

    cases: list[LintFixtureCase] = []
    for loaded_case in cast(list[object], loaded_cases):
        assert isinstance(loaded_case, dict)
        case = cast(dict[str, object], loaded_case)
        case_id = case.get("id")
        profile = case.get("profile")
        language = case.get("language")
        path = case.get("path")
        loaded_codes = case.get("expected_codes")
        assert isinstance(case_id, str)
        assert isinstance(profile, str)
        assert isinstance(language, str)
        assert isinstance(path, str)
        assert isinstance(loaded_codes, list)
        code_values = cast(list[object], loaded_codes)
        assert all(isinstance(code, str) for code in code_values)
        cases.append(
            LintFixtureCase(
                id=case_id,
                profile=profile,
                language=language,
                path=path,
                expected_codes=tuple(cast(str, code) for code in code_values),
            )
        )
    return LintFixtureManifest(version=version, license=license_id, cases=tuple(cases))


def test_lint_fixture_manifest_covers_every_named_profile() -> None:
    manifest = load_fixture_manifest()
    coverage: dict[str, set[str]] = defaultdict(set)

    for case in manifest.cases:
        coverage[case.profile].add("pass" if not case.expected_codes else "fail")

    assert manifest.version == 1
    assert manifest.license == "Apache-2.0"
    assert set(coverage) == set(LINT_PROFILE_REGISTRY.ids)
    assert all(outcomes == {"pass", "fail"} for outcomes in coverage.values())


def test_lint_profile_fixtures_match_expected_issue_codes() -> None:
    cases = load_fixture_manifest().cases
    seen_ids: set[str] = set()
    seen_paths: set[Path] = set()

    for case in cases:
        assert list(case.expected_codes) == sorted(set(case.expected_codes))

        fixture = (FIXTURE_ROOT / case.path).resolve()
        fixture.relative_to(FIXTURE_ROOT.resolve())
        assert fixture.suffix == ".srt"
        assert fixture.is_file()
        assert case.id not in seen_ids
        assert fixture not in seen_paths
        seen_ids.add(case.id)
        seen_paths.add(fixture)

        document = read_srt(fixture, language=case.language)
        report = lint_document(
            document,
            profile=get_lint_profile(case.profile, language=case.language),
        )
        actual_codes = sorted({issue.code for issue in report.issues})
        assert actual_codes == list(case.expected_codes), case.id
