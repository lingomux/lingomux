# 0005: Separate repository scope

Status: Accepted

## Context

LingoMux has application code, organization policy, and a public website. Mixing their release and
review boundaries would make a documentation edit publish application code or make a package
release depend on site presentation.

## Decision

The organization uses these repository boundaries:

- `lingomux/lingomux` owns the Python library, command line, local Studio, schemas, technical docs,
  generated fixtures, and application CI.
- `lingomux/lingomux.github.io` owns the public project site, command guide, and schema endpoints
  served from the site.
- `lingomux/.github` owns the organization profile and shared community policy.

Copyrighted media, downloaded subtitles, model weights, credentials, user output, and private
provider responses do not belong in any public repository. A hosted provider, media worker, or
analytics service is outside the current product boundary.

Split a new component only when it needs an independent deployment, release cadence, or security
owner. Shared contracts remain defined in the application repository and are copied to the site
only as published artifacts.

## Consequences

- Application behavior is documented and tested with its source.
- Site changes cannot redefine a command or schema on their own.
- Organization policy stays independent of one package release.
- Cross-repository copies need a visible source version and a drift check where practical.

## Revisit when

Revisit this decision before creating a hosted service, native client, separate provider package,
or another repository that ships an application contract.
