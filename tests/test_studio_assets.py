import re
from importlib.resources import files


def studio_assets() -> tuple[str, str, str, str, str]:
    static = files("lingomux.studio").joinpath("static")
    return (
        static.joinpath("index.html").read_text(encoding="utf-8"),
        static.joinpath("app.css").read_text(encoding="utf-8"),
        static.joinpath("drafts.js").read_text(encoding="utf-8"),
        static.joinpath("preferences.js").read_text(encoding="utf-8"),
        static.joinpath("app.js").read_text(encoding="utf-8"),
    )


def test_studio_assets_are_packaged_without_inline_code() -> None:
    html, css, drafts, preferences, script = studio_assets()

    assert '<link rel="stylesheet" href="/app.css">' in html
    assert '<script src="/drafts.js" defer></script>' in html
    assert '<script src="/preferences.js" defer></script>' in html
    assert '<script src="/app.js" defer></script>' in html
    assert "<style" not in html.casefold()
    assert not re.search(r"<script(?![^>]+src=)", html, flags=re.IGNORECASE)
    assert not re.search(r"\son[a-z]+\s*=", html, flags=re.IGNORECASE)
    assert "https://" not in html + css + drafts + preferences + script
    assert "http://" not in html + css + drafts + preferences + script


def test_studio_client_covers_local_api_routes() -> None:
    html, _, _, _, script = studio_assets()

    for route in (
        "/session",
        "/status",
        "/commands",
        "/recipes",
        "/files?path=",
        "/media?path=",
        "/preview",
        "/jobs",
        "/cancel",
    ):
        assert route in script

    assert 'id="command-form"' in html
    assert 'id="workflow-grid"' in html
    assert 'id="workspace-path"' in html
    assert 'class="hero-facts"' in html
    assert 'id="advanced-section"' in html
    assert 'id="command-preview-text"' in html
    assert 'id="command-readiness"' in html
    assert 'id="path-dialog"' in html
    assert 'id="risk-dialog"' in html
    assert 'id="language-tags"' in html
    assert '<option value="fa">Persian</option>' in html
    assert 'id="job-list"' in html
    assert 'id="job-status-filter"' in html
    assert 'class="job-artifacts"' in html
    assert "command.fields.forEach" in script
    assert "function renderRecipes()" in script
    assert 'workflowBadge("Network confirmation")' in script
    assert 'workflowBadge("Optional model download")' in script
    assert "function renderCommandReadiness()" in script
    assert "function saveCurrentDraft()" in script
    assert "commandDrafts: new Map()" in script
    assert "function restoreDirection()" in script
    assert "elements.workspacePath.textContent = status.workspace" in script
    assert "focus({ preventScroll: false })" in script
    assert "LingoMuxPreferences.writeDirection" in script
    assert 'filter === "active"' in script
    assert "function editJobSettings(jobId)" in script
    assert "edit.dataset.editJob = job.job_id" in script
    assert "X-LingoMux-CSRF" in script
    assert "function clearLaunchToken(url)" in script
    assert script.index("clearLaunchToken(url);") < script.index("const launchToken")
    assert "/artifacts/${index}" in script
    assert "link.download = artifact.name" in script
    assert 'role="listbox"' not in html
    assert 'setAttribute("role", "option")' not in script
    assert "Number.parseInt" not in script
    assert 'field.value_kind === "integer" || field.value_kind === "float"' in script
    assert "if (!state.csrfToken) await establishSession()" in script
    assert "elements.sessionError.hidden = true" in script
    assert "function activeCommandRisks(operation)" in script
    assert "acknowledged_risks: acknowledgedRisks" in script
    assert "function matchesFieldSuffix(entry, field)" in script
    assert 'Accepted file types: ${field.suffixes.join(", ")}.' in script
    assert "function suggestOutputPath(fieldName)" in script
    assert "suggest.dataset.suggestPath = field.name" in script
    assert 'input.setAttribute("list", "language-tags")' in script
    assert "function validateLanguagePair()" in script
    assert "Choose a target language that differs" in script
    assert "const TRACK_FIELD_KINDS" in script
    assert "function scheduleMediaInspection()" in script
    assert "function renderTrackSelectors(selectors, inspection)" in script
    assert 'select.dataset.trackKind === "bitmap-subtitle"' in script
    assert "streamOptionLabel(stream)" in script
    assert "function persistCommandDrafts()" in script
    assert "function restoreCommandDrafts()" in script
    assert 'window.addEventListener("beforeunload", saveCurrentDraft)' in script


def test_studio_client_has_accessible_local_controls() -> None:
    html, css, _, _, script = studio_assets()

    assert 'class="skip-link"' in html
    assert 'aria-label="Main navigation"' in html
    assert 'data-view="home" aria-current="page" aria-label="Home"' in html
    assert 'data-view="tools" aria-label="All tools"' in html
    assert 'data-view="jobs" aria-label="Jobs"' in html
    assert 'class="icon-button direction-button"' in html
    assert 'id="run-command" class="primary-button" type="submit"' in html
    assert 'id="command-workbench" class="command-workbench"' in html
    assert 'id="job-list" class="job-list"' in html
    assert 'id="job-status-announcer" class="sr-only" role="status"' in html
    assert 'aria-live="polite"' in html
    assert 'role="alert"' in html
    assert 'input.dir = "auto"' in script
    assert 'input.setAttribute("aria-describedby", helpId)' in script
    assert 'browse.setAttribute("aria-label", `Browse for ${field.label}`)' in script
    assert 'suggest.setAttribute("aria-label", `Suggest ${field.label} path`)' in script
    assert "selectCommand(tool.dataset.command);" in script
    assert 'elements.commandForm.addEventListener("submit"' in script
    assert "event.preventDefault();" in script
    assert 'document.createElement("li")' in script
    assert "function updateDirectionToggle()" in script
    assert "function announceJobChanges(jobs)" in script
    assert "function captureJobViewState()" in script
    assert "function restoreJobViewState(viewState)" in script
    assert "const jobsChanged = JSON.stringify(state.jobs)" in script
    assert "2 ** state.jobPollFailures" in script
    assert "const sequence = ++state.pathSequence" in script
    assert "window.history.pushState" in script
    assert ":focus-visible" in css
    assert "prefers-reduced-motion" in css
    assert "var(--muted)" not in css
    assert "margin-inline: 0 var(--sidebar-width)" not in css
    assert ".innerHTML" not in script
    assert "eval(" not in script


def test_studio_assets_follow_project_text_rules() -> None:
    content = "\n".join(studio_assets()).casefold()

    assert "\u2014" not in content
    assert "\u2013" not in content
    for blocked in (
        "seam" + "less",
        "uti" + "lize",
        "lever" + "age",
        "ro" + "bust",
        "dive" + " into",
        "in" + " conclusion",
    ):
        assert blocked not in content
