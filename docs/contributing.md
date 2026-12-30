# Contributing to LingoMux

LingoMux is public alpha software. Small changes should be easy to review, but media handling,
provider boundaries, and subtitle correctness need evidence. This guide covers the local
repository workflow. The organization-wide [contribution guide](https://github.com/lingomux/.github/blob/main/CONTRIBUTING.md)
still governs issue scope and pull request process.

Use the stable IDs in the [contribution backlog](backlog.md) when an item already describes
the work. A focused bug fix or test can start without a backlog change. Open a design issue
before changing a public contract, manifest schema, command interface, file format, provider
protocol, dependency set, or network policy.

## Set up the repository

The supported development environment requires:

- Python 3.11 or later
- [uv](https://docs.astral.sh/uv/)
- FFmpeg and ffprobe on `PATH`
- mkvmerge only when working on optional MKVToolNix behavior

From the repository root:

```console
uv sync --locked --all-groups
uv run lingomux doctor
```

`doctor` should find FFmpeg and ffprobe before media tests are run. Ollama is not required for
the test suite. Provider tests use local fakes and must not contact a live model or service.

## Choose the test boundary

Run the smallest useful test while developing. Examples:

```console
uv run pytest tests/test_srt.py
uv run pytest tests/test_alignment.py
uv run pytest -k translation
```

The parser property suite exercises SRT text, ffprobe JSON, language tags, ZIP paths, and provider
responses with generated inputs and no network access:

```console
uv run pytest tests/test_parser_properties.py
```

Unit and contract tests do not need external media tools:

```console
uv run pytest -m "not integration"
```

Integration tests generate their own short media and require FFmpeg and ffprobe:

```console
uv run pytest -m integration
```

The integration suite covers extraction, muxing, attachments, subtitle round trips, hard-sub
pixels and audio preservation, packet hashes, decoding, and artifact promotion. A generated
demo can also be exercised by following
[examples/demo/README.md](../examples/demo/README.md).

Before requesting review for a code change, run the repository checks:

```console
uv run python scripts/run_checks.py
uv build
```

The configured line-coverage floor is 88 percent. A full coverage run fails below it. Focused
test commands should omit `--cov` because a single module is not expected to satisfy the
repository floor.

If a check cannot run in the local environment, state which command was skipped and why. Do
not describe an unrun check as passing.

## Diagnose an Actions run that never starts

A repository failure normally contains a checked-out revision, named steps, and a command log. A
platform or account rejection is different: the job has no executed steps and no command log.

Open the check annotation before changing workflow files. Standard GitHub-hosted runners are free
for public repositories. Do not select a paid larger runner or attach a personal self-hosted runner
to unblock a public pull request. Follow the [public CI policy](ci.md) and check GitHub's service
status when a standard runner remains queued.

Do not remove test jobs, disable required checks, or reduce the test command to make a zero-step run
look green. Record local results while the hosted job is unavailable.

## Keep changes reviewable

One contribution should address one behavior or one backlog item. Tests belong in the same
change as the behavior they prove. Documentation should be updated when a command, JSON field,
error, requirement, or supported path changes.

Changes to these areas need an issue and dependency discussion first:

- public Pydantic models and provider contracts
- manifest schema or privacy behavior
- subprocess construction and stream mapping
- hosted services, credentials, or telemetry
- new runtime dependencies
- benchmark data or model licenses
- repository boundaries and release workflows

Do not combine cleanup with a behavior change unless the cleanup is required for that change.
Avoid generated file churn. Never commit local output media, model weights, credentials,
provider responses, coverage files, or editor state.

Manifest schemas are exact-version contracts. Do not overwrite an existing schema after it is
published. For a new contract, update the manifest version and generator output name, then run:

```console
uv run python scripts/generate_manifest_schema.py
uv run pytest tests/test_manifest_schema.py
```

Commit the model, new schema file, generator change, and compatibility note together. The drift
test must prove that the generated file matches the model for its version.

## Write tests around observable behavior

A regression test should fail for the original defect and pass after the fix. Prefer assertions
on typed results, issue codes, exit codes, stream metadata, and file contents. Avoid assertions
that depend on temporary absolute paths, platform-specific prose, network access, or a model's
wording.

Media changes should test the generated fixture that exercises the affected stream layout.
When a defect depends on a codec or container, include the smallest FFmpeg recipe that reproduces
it. Provider adapters need mocked transport tests for success, timeout, malformed JSON, missing
IDs, duplicate IDs, rate limits, secret redaction, and request-size limits.

Tests must leave the working tree clean. Temporary media belongs under pytest temporary
directories or the ignored `examples/demo/generated` directory.

## Fixture rights and privacy

Fixtures may be generated, public domain, or supplied under terms that permit redistribution in
this Apache-2.0 repository. Record the source and license for any fixture not generated by the
test itself.

Do not commit:

- dialogue, subtitle downloads, screenshots, or clips taken from a commercial film or series
- media copied from a disc, streaming service, or private library
- provider data whose terms prohibit redistribution
- personal names, emails, phone numbers, access tokens, or private file paths
- model files without recorded revision, checksum, source, and license

Use synthetic names and `example.com` addresses in samples. Generated speech, tones, test video,
and subtitle text written for the repository are preferred. A benchmark with restricted media
must keep that media outside Git history and document how authorized reviewers obtain it.

## Commit style

Each commit must contain a real, coherent change. A test plus the code it proves can be one
commit. A documentation page that records a new contract can be one commit. Whitespace-only,
placeholder, and vague update commits are not accepted.

Commit subjects must:

- be shorter than 50 characters
- start with a capital letter
- use an imperative phrase
- omit a trailing period
- describe the behavior changed

Examples:

```text
Reject unsafe subtitle archives
Record alignment confidence
Test attachment stream mapping
```

Use your own Git identity. Do not add automated co-author trailers. Do not rewrite shared
history to repair review feedback; add a new focused commit unless a maintainer asks for another
workflow.

## Pull request evidence

A pull request should state:

- the problem and affected backlog ID or issue
- the behavior before and after the change
- the commands run and their results
- fixture origin and license when media or language data was added
- privacy, compatibility, and provider-terms effects
- work intentionally left for a later issue

Screenshots are useful for review-interface or rendering work, but they do not replace tests.
Performance claims need the command, input description, platform, tool versions, and repeated
measurements.

## Labels and triage

Issue forms add the initial type label. Maintainers then assign one priority, one status, and every
area needed to route the work.

- `priority:p0`: security, data loss, corrupted output, or a public release blocker
- `priority:p1`: required for the next supported product path
- `priority:p2`: planned work with a defined acceptance test
- `priority:p3`: valid later work without a scheduled milestone
- `status:ready`: scoped work with a clear test boundary and no unmet dependency
- `status:in-progress`: an accepted contributor is actively working on the issue
- `status:blocked`: progress depends on another issue, policy decision, or external change
- `status:needs-info`: the report cannot be reproduced or scoped from the current evidence

Area labels use the `area:` prefix. Apply all that materially own the change, but keep one area as
the main review route. The current routes are acquisition, core, documentation, media, OCR,
release, review, speech, Studio, synchronization, and translation.

Use `terms-review` when provider terms, quotas, attribution, or removal rules need verification.
Use `fixture-license` until the origin and redistribution rights of a non-generated fixture are
recorded. `good first issue` is reserved for ready work with a narrow file boundary, a named test,
and no provider-terms or fixture-license decision.

A blocked issue must name its dependency. Remove `status:blocked` only when that dependency is
closed or the issue is rescoped. Close duplicate, invalid, and declined reports with a short public
reason unless the report contains private security information.

## Organization policy boundaries

This file does not replace the organization Code of Conduct, contribution policy, or security
policy. If this guide conflicts with an organization policy, follow the organization policy and
open an issue to correct this file.

Report suspected vulnerabilities through the private process in the organization
[security policy](https://github.com/lingomux/.github/blob/main/SECURITY.md). Do not include a
vulnerability, credential, private media path, or provider secret in a public issue.

Provider work must use documented APIs and respect current terms, attribution, request limits,
and removal requirements. LingoMux does not scrape provider sites, bypass DRM, or grant rights to
media and subtitle text supplied by a user.
