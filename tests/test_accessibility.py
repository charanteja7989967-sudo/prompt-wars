"""Static accessibility checks on the dashboard HTML."""
from __future__ import annotations

from html.parser import HTMLParser

from backend.config import FRONTEND_DIR


class _Collector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tags: list[tuple[str, dict]] = []
        self.stack: list[list] = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.tags.append((tag, attrs))
        if tag == "button":
            self.stack.append([attrs, ""])

    def handle_data(self, data):
        for entry in self.stack:
            entry[1] += data

    def handle_endtag(self, tag):
        if tag == "button" and self.stack:
            attrs, text = self.stack.pop()
            attrs["_text"] = text.strip()


def _parse():
    parser = _Collector()
    parser.feed((FRONTEND_DIR / "index.html").read_text(encoding="utf-8"))
    return parser.tags


def test_document_language_and_title():
    tags = _parse()
    html = next(a for t, a in tags if t == "html")
    assert html.get("lang") == "en"
    assert any(t == "title" for t, _ in tags)


def test_every_button_has_an_accessible_name():
    for tag, attrs in _parse():
        if tag == "button":
            assert attrs.get("aria-label") or attrs.get("_text"), attrs


def test_buttons_declare_type():
    for tag, attrs in _parse():
        if tag == "button":
            assert attrs.get("type") in ("button", "submit"), attrs


def test_form_fields_are_labelled():
    tags = _parse()
    label_targets = {a.get("for") for t, a in tags if t == "label"}
    for tag, attrs in tags:
        if tag in ("input", "textarea", "select"):
            assert attrs.get("aria-label") or attrs.get("id") in label_targets, attrs


def test_skip_link_and_landmarks():
    tags = _parse()
    assert any(t == "a" and a.get("href") == "#main" for t, a in tags)
    assert any(t == "main" and a.get("id") == "main" for t, a in tags)
    assert any(t == "header" for t, _ in tags)


def test_live_regions_and_dialog():
    tags = _parse()
    assert any(a.get("aria-live") == "polite" for _, a in tags)
    dialog = next(a for _, a in tags if a.get("role") == "dialog")
    assert dialog.get("aria-modal") == "true" and dialog.get("aria-labelledby")


def test_decorative_svgs_hidden():
    for tag, attrs in _parse():
        if tag == "svg":
            assert attrs.get("aria-hidden") == "true" or attrs.get("role") == "img", attrs
