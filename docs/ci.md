# CI for a public repository

The main repository uses standard GitHub-hosted Windows and macOS runners. GitHub does not charge
Actions minutes for standard hosted runners in public repositories. Each job receives a new
virtual machine, so pull requests never execute on a contributor's computer.

Do not change the workflow to a larger runner. Larger runners can be billed even for a public
repository. Do not run this workflow on a private repository after its included minutes are used.

## Spending guard

Keep the organization Actions budget at `$0` and enable **Stop usage when budget limit is reached**.
Do not add a payment method solely to unblock Actions. A zero budget protects the account if a
future workflow selects a paid runner.

Check the budget in the account that owns `lingomux`:

1. Open **Settings**.
2. Open **Billing and licensing**.
3. Open **Budgets and alerts**.
4. Create or edit the GitHub Actions budget for the organization.
5. Set the monthly amount to `$0` and enable the stop-usage option.

GitHub can apply a new budget only to later usage. Review the usage page once after saving it. The
current billing rules are documented in [GitHub Actions billing](https://docs.github.com/en/actions/concepts/billing-and-usage).

## Workflow coverage

The Windows job installs FFmpeg, uv, and Python 3.11 through 3.14. Python 3.12 runs formatting,
lint, strict type checks, Studio JavaScript checks, integration tests, and the coverage gate. The
other supported Python versions run the unit and contract suite. The job then builds the wheel and
source archive, installs the wheel into a clean environment, and checks packaged schemas and web
assets.

The macOS job installs FFmpeg, uv, and Python 3.12 on a current Apple Silicon image. It runs the
same full local gate, including generated media integration tests. The `macos-15` label and
`ffmpeg-full` formula are intentional: the prebuilt package includes the `ass` subtitle filter on
that image. An Intel image may compile FFmpeg from source and make the required check much slower.

The workflow uses no external actions. It checks out the public revision with Git and installs a
fixed uv version through Python. No repository credential is written to the working directory. The
workflow token has read-only repository permission. Caches and uploaded artifacts stay disabled,
which avoids storage usage.

## Run the same checks without GitHub

From the repository root:

```powershell
uv sync --locked --all-groups --python 3.12
uv run python scripts/run_checks.py
```

For a faster change check that skips FFmpeg integration tests:

```powershell
uv run python scripts/run_checks.py --tests unit
```

The full command checks the lock file, formatting, lint, types, Studio JavaScript, tests, and the
coverage threshold. It stops after the first failure.

## Pull request security

Do not attach a self-hosted runner to this public workflow. A pull request can execute repository
code, so a persistent runner could expose its machine or credentials. GitHub's
[secure use reference](https://docs.github.com/en/actions/reference/security/secure-use) explains
the public-repository risk.

Keep workflow permissions read-only. Do not add repository secrets to pull-request jobs. A release
workflow that needs write permission should use a separate protected environment and run only from
an approved tag.
