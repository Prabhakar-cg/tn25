"""Every word a person reads in our templates goes through translation (FR-021, Tamil later)."""

import re
from pathlib import Path

import pytest

TEMPLATES = Path(__file__).resolve().parent.parent / "tn25" / "templates"

_REMOVE = [
    re.compile(r"{%\s*blocktranslate.*?{%\s*endblocktranslate\s*%}", re.S),
    re.compile(r"{%\s*block body_class\s*%}.*?{%\s*endblock\s*%}", re.S),  # CSS class
    re.compile(r"\bTn25\b"),  # product name, not translated
    re.compile(r"{%\s*comment\s*%}.*?{%\s*endcomment\s*%}", re.S),
    re.compile(r"<(script|style)\b.*?</\1>", re.S | re.I),
    # Keyboard key names (Enter, Esc, F1 to F12), the same in every language. Other text
    # inside <kbd> is still checked.
    re.compile(r"<kbd[^>]*>\s*(?:Enter|Esc|F(?:[1-9]|1[0-2])|{{\s*key\s*}})\s*</kbd>"),
    re.compile(r"{%\s*block counter_class\s*%}.*?{%\s*endblock\s*%}", re.S),  # CSS class
    re.compile(r"{#.*?#}", re.S),
    re.compile(r"{%.*?%}", re.S),
    re.compile(r"{{.*?}}", re.S),
    re.compile(r"<!--.*?-->", re.S),
    re.compile(r"<[^>]*>", re.S),
    re.compile(r"&[a-z]+;|&#\d+;"),
]


def untranslated(text: str) -> list[str]:
    for pattern in _REMOVE:
        text = pattern.sub(" ", text)
    return [line.strip() for line in text.splitlines() if re.search(r"[A-Za-z]", line)]


@pytest.mark.parametrize(
    "path", sorted(TEMPLATES.rglob("*.html")), ids=lambda p: str(p.relative_to(TEMPLATES))
)
def test_template_text_is_marked_for_translation(path):
    assert untranslated(path.read_text(encoding="utf-8")) == []


def test_checker_catches_plain_text():
    assert untranslated("<p>Hello</p>") == ["Hello"]
    assert untranslated('<p>{% translate "Hello" %} {{ name }}</p>') == []
