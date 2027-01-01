"""Privacy and safety checks for card text.

These catch leaks by accident. They cannot tell whether a card gives away a
strategy; only the person on the approval screen can.
"""

import re
import unicodedata
from collections.abc import Iterable, Sequence

MAX_NUMBERS = 15
_SKIPPED = {
    "id", "type", "competition", "created", "github", "card_id", "outcome", "evidence", "detail_level", "kind",
}
_URL_FIELDS = {"url", "source_url"}

_CODE = re.compile(r"[`{}]|==|\bdef \w+\(|^\s*import \w+|\bfrom [\w.]+ import \w+|\w\([^()]*\w\s*=[^()]*\)")
_PATH = re.compile(r"\b[A-Za-z]:[\\/](?!/)|\\\w+\\|(?:^|[\s\"'(=])~?/(?:[\w.-]+/)+")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_KEY_PREFIX = re.compile(r"\b(?:(?:ghp|gho|hf|KGAT|github_pat)_|sk-|AKIA)(?=[\w-]*\d)[\w-]{8,}")
_LONG_TOKEN = re.compile(r"[A-Za-z0-9_+=]{20,}")
_NUMBER = re.compile(r"\d+(?:\.\d+)?|\.\d+")
_LINK = re.compile(r"\w+://|\bwww\.|\b[\w-]+\.(?:com|org|io|net|dev|ai)\b", re.IGNORECASE)


def check_fields(data: dict, banned_words: Sequence[str] = ()) -> list[str]:
    """Return "<field>: <code>" for every problem. Never repeats the text it found."""
    problems = []
    for field, value in data.items():
        if field in _SKIPPED:
            continue
        for text in value if isinstance(value, list) else [value]:
            if isinstance(text, str):
                problems += [f"{field}: {code}" for code in _codes(text, field in _URL_FIELDS, banned_words)]
    return list(dict.fromkeys(problems))


def _codes(raw: str, is_url: bool, banned_words: Sequence[str]) -> Iterable[str]:
    if any(unicodedata.category(char).startswith("C") for char in raw):
        yield "control_char"
    text = unicodedata.normalize("NFKC", raw)
    if is_url:
        if _has_secret(text):
            yield "secret"
        return
    if _CODE.search(text):
        yield "code"
    if _PATH.search(text):
        yield "path"
    if _EMAIL.search(text):
        yield "email"
    if _has_secret(text):
        yield "secret"
    if len(_NUMBER.findall(text)) > MAX_NUMBERS:
        yield "numbers"
    if _LINK.search(_EMAIL.sub(" ", text)):
        yield "link"
    lowered = text.casefold()
    if any(re.search(rf"(?<!\w){re.escape(word.casefold())}(?!\w)", lowered) for word in banned_words):
        yield "banned_word"


def _has_secret(text: str) -> bool:
    if _KEY_PREFIX.search(text):
        return True
    return any(
        re.search(r"[A-Za-z]", token) and re.search(r"\d", token) and not re.fullmatch(r"[0-9a-f]{40}", token)
        for token in _LONG_TOKEN.findall(text)
    )
