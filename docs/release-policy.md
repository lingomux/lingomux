# Release policy

LingoMux uses PEP 440 versions. Alpha versions are development previews. Interfaces, command
options, and manifest schemas can change before 1.0 when a correction cannot remain compatible.

## Release requirements

A release candidate must have:

- a clean full CI run on every supported Python version
- formatting, lint, type, JavaScript, coverage, and generated-schema checks
- a wheel and source archive that pass package metadata checks
- an installed-wheel check outside the source tree
- a secret scan covering the reachable Git history
- a dependency vulnerability check
- current README, website, security, contribution, and changelog text
- no credentials, private paths, copyrighted dialogue, or unlicensed media in artifacts

The release notes must identify known limits that can affect output quality, privacy, media
compatibility, or recovery. Translation and transcription output must not be described as approved
for publication without human review.

## Compatibility

Published manifest schemas are immutable. A new manifest contract receives a new schema version
and a migration path when automatic migration is safe. The latest code reads only the schema
versions named in its documentation and tests.

Before 1.0, a breaking command or library change is recorded in the changelog. After 1.0, a
deprecated public interface remains available for at least one minor release unless keeping it
would preserve a security or data-loss defect.

Python support follows the versions in `pyproject.toml` and CI. Removing a Python version requires
a changelog entry and a version release.

## Publishing

Release tags use the form `vX.Y.Z` or `vX.Y.ZaN` and point to a commit that passed the release
requirements. GitHub release artifacts include the wheel, source archive, and SHA-256 checksums.

PyPI publication remains disabled until the project has a trusted publisher configured for this
repository. Release credentials must not be stored as repository secrets when trusted publishing
is available.

Security fixes are released from the latest supported code. A report can remain private until a
fix and upgrade guidance are available.
