# Security policy

## Supported versions

LingoMux is public alpha software. Security fixes are applied to the latest commit on `main`.
Older commits and local forks do not receive separate security updates yet.

## Reporting a vulnerability

Do not open a public issue for a suspected vulnerability or include private media, credentials,
provider responses, or local file paths in a report.

Use the repository's [private vulnerability report](https://github.com/lingomux/lingomux/security/advisories/new).
Include the affected command or library call, the LingoMux version or commit, the operating system,
and the smallest safe reproduction you can provide. Generated subtitle or media samples are
preferred. Remove tokens, cookies, personal paths, and copyrighted dialogue.

You should receive an initial response within seven days. A fix may be published before technical
details when disclosure could put users or their files at risk.

## Security boundaries

LingoMux treats subtitle files, archives, media metadata, provider output, and model output as
untrusted input. Network access and model downloads require explicit command options. A valid
subtitle or media result is not proof that downloaded text, fonts, models, or provider data are
safe for another application.
