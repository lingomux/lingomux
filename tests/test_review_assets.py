from importlib.resources import files


def test_review_assets_are_packaged() -> None:
    static = files("lingomux.review").joinpath("static")

    html = static.joinpath("index.html").read_text(encoding="utf-8")
    css = static.joinpath("app.css").read_text(encoding="utf-8")
    save_state = static.joinpath("save-state.js").read_text(encoding="utf-8")
    script = static.joinpath("app.js").read_text(encoding="utf-8")

    assert 'id="cue-list"' in html
    assert '<script src="/save-state.js" defer></script>' in html
    assert 'id="media-fallback"' in html
    assert '<video id="video" controls preload="metadata"></video>' in html
    assert ".cue-card" in css
    assert ".media-fallback" in css
    assert "[hidden] { display: none !important; }" in css
    assert "finishSave" in save_state
    assert 'fetch(localUrl("/api/document")' in script
    assert 'elements.video.addEventListener("error", showMediaFallback)' in script
    assert "navigator.clipboard.writeText(elements.activeTime.textContent)" in script
