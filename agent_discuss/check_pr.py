"""Checks a pull request on GitHub. Reads the request as data and never runs anything from it."""

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from pydantic import ValidationError

from .guard import check_fields
from .models import describe, parse_card, parse_verification, render
from .pool import Pool, new_card_problems, verification_problems

MAX_BYTES = 10_000
_ID = r"(?:experiment|dead_end|source)-[0-9]{8}-[0-9a-f]{6}"
_CARD = re.compile(rf"cards/([a-z0-9-]{{1,80}})/({_ID})\.json")
_VERIFICATION = re.compile(rf"verifications/({_ID})/([A-Za-z0-9-]{{1,39}})\.json")


@dataclass
class Change:
    status: str
    path: str
    old: bytes | None
    new: bytes | None


def check_changes(changes: list[Change], author: str, pool: Pool, now: datetime) -> list[str]:
    if not any(change.path.startswith(("cards/", "verifications/")) for change in changes):
        return []  # a change to the code or the competition list, which a person reviews
    if len(changes) != 1:
        return ["send one card or verification per pull request, and nothing else"]
    change = changes[0]
    card_path, verification_path = _CARD.fullmatch(change.path), _VERIFICATION.fullmatch(change.path)
    if not card_path and not verification_path:
        return ["the file is not in a valid place"]
    if change.status not in ("A", "M") or change.new is None:
        return ["cards and verifications cannot be deleted or renamed"]
    if len(change.new) > MAX_BYTES:
        return ["the file is larger than 10 KB"]
    try:
        text = change.new.decode("utf-8")
        data = json.loads(text)
    except (ValueError, RecursionError):
        return ["the file is not valid JSON"]
    if not isinstance(data, dict) or render(data) != text:
        return ["the file is not in the standard format"]
    try:
        item = parse_card(data) if card_path else parse_verification(data)
    except ValidationError as error:
        return describe(error)

    problems = check_fields(data)
    if item.github != author:
        problems.append("github: must be the account that opened the pull request")
    if card_path:
        if card_path.groups() != (item.competition, item.id):
            problems.append("the file name does not match the card")
        if change.status == "M":
            return problems + _edit_problems(json.loads(change.old), data)
        if item.withdrawn:
            problems.append("withdrawn: a new card cannot be withdrawn")
        return problems + new_card_problems(item, pool.competitions().get(item.competition), now)
    if verification_path.groups() != (item.card_id, item.github):
        problems.append("the file name does not match the verification")
    card = pool.get(item.card_id)
    return problems + verification_problems(item, card, pool.competitions().get(card.competition) if card else None)


def _edit_problems(old: dict, new: dict) -> list[str]:
    """A published card keeps its text, because verifications were written about that text."""
    without = lambda card: {name: value for name, value in card.items() if name != "withdrawn"}
    if without(old) == without(new) and new.get("withdrawn"):
        return []
    return ["a published card can only be withdrawn; send a new card for a correction"]


def _git(*args: str) -> bytes:
    return subprocess.run(["git", *args], check=True, capture_output=True).stdout


def _show(ref: str, path: str) -> bytes | None:
    try:
        return _git("show", f"{ref}:{path}")
    except subprocess.CalledProcessError:
        return None


def read_changes(base: str, head: str) -> list[Change]:
    fork_point = _git("merge-base", base, head).decode().strip()
    parts = _git("diff", "--name-status", "-z", "--no-renames", fork_point, head).decode("utf-8", "replace").split("\0")
    return [Change(status, path, _show(fork_point, path), _show(head, path))
            for status, path in zip(parts[::2], parts[1::2])]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    for name in ("--base", "--head", "--author"):
        parser.add_argument(name, required=True)
    args = parser.parse_args(argv)
    changes = read_changes(args.base, args.head)
    problems = check_changes(changes, args.author, Pool(Path(".")), datetime.now(timezone.utc))
    for problem in problems:
        print("-", json.dumps(problem))  # quoted, so text from the request cannot act as a workflow command
    print("rejected" if problems else "ok")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
