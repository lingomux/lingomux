# CI without paid Actions minutes

The private repository uses one repository-level Windows runner with the custom label
`lingomux-ci`. GitHub does not charge Actions minutes for self-hosted runners. The machine owner is
responsible for the machine, network connection, and installed tools.

The public website can keep using a standard GitHub-hosted runner because standard runners are
free for public repositories and GitHub Pages.

## Spending guard

Keep the organization Actions budget at `$0` and enable **Stop usage when budget limit is reached**.
Do not add a payment method solely to unblock hosted Actions. A zero budget protects the account if
a future workflow accidentally selects a paid runner.

Check the budget in the account that owns `lingomux`:

1. Open **Settings**.
2. Open **Billing and licensing**.
3. Open **Budgets and alerts**.
4. Create or edit the GitHub Actions budget for the organization.
5. Set the monthly amount to `$0` and enable the stop-usage option.

GitHub can apply a new budget only to usage after the budget is created. Review the usage page once
after saving it.

## Add the Windows runner

Use a repository-level runner so it cannot accept jobs from every repository in the organization.

1. Open `lingomux/lingomux` on GitHub.
2. Open **Settings**, **Actions**, **Runners**.
3. Select **New self-hosted runner**, Windows, and x64.
4. Follow GitHub's download and configuration commands in a dedicated directory outside any Git
   checkout, such as `C:\actions-runner\lingomux`.
5. Add the custom label when running the configuration command:

   ```powershell
   .\config.cmd --url https://github.com/lingomux/lingomux --token TOKEN_FROM_GITHUB --labels lingomux-ci
   ```

6. Start the runner interactively with `.\run.cmd`, or use the service option shown by GitHub if the
   machine should accept jobs after a restart.

The registration token is short-lived. Never add it to a file, command example, issue, log, or Git
commit. The placeholder above is not a working credential.

The runner needs these tools on `PATH`:

- Git
- Node.js, for the Studio JavaScript syntax check
- FFmpeg and ffprobe

The workflow installs uv and supported Python versions. It does not use Actions caches or upload
artifacts, which avoids storage growth in the private account.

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

## Runner security

Only trusted repository members should be able to change or start workflows on a persistent
self-hosted runner. A workflow can run commands with the runner account's permissions.

- Use a dedicated, non-administrator Windows account when possible.
- Do not keep personal documents, browser profiles, SSH keys, or unrelated repository credentials
  under that account.
- Keep the runner directory outside the LingoMux checkout.
- Do not use this runner for a public repository or for untrusted pull requests.
- Remove the runner from repository settings before disposing of or repurposing the machine.
