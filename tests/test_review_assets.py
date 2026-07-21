from importlib.resources import files


def test_review_assets_are_packaged() -> None:
    static = files("lingomux.review").joinpath("static")

    html = static.joinpath("index.html").read_text(encoding="utf-8")
    css = static.joinpath("app.css").read_text(encoding="utf-8")
    script = static.joinpath("app.js").read_text(encoding="utf-8")

    assert 'id="cue-list"' in html
    assert ".cue-card" in css
    assert 'fetch(localUrl("/api/document")' in script
