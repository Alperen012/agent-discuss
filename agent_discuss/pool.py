"""Reading the card pool: search, verification counts and git sync."""

import json
import os
import re
import subprocess
import time
from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from .guard import check_fields
from .models import (
    Card, Competition, SourceCard, Verification, check_card, compute_outcome, parse_card, parse_verification,
)

Judgement = Literal["confirms", "refutes", "different_baseline", "uncounted"]
_SEARCHED = ("title", "tags", "tried", "scope", "setup", "measured_on", "retry_if", "summary", "useful_for")
_STOP_WORDS = set(
    "a an and any are as at be but by can do does did for from had has have how if in into is it its no not of on or "
    "our so than that the then there this to try was we what when which why will with you your".split()
)
# Asks gh for a password only when GitHub demands one, so public pools work without an account.
GH_LOGIN = ("-c", "credential.helper=", "-c", "credential.helper=!gh auth git-credential")


class PoolError(Exception):
    pass


def _team(name: str) -> str:
    return name.strip().casefold()


def judge(card: Card, v: Verification, direction: str) -> Judgement:
    """What a verification says about a card.

    Results are relative to each team's own baseline. A gain only counts from an
    equal or better baseline, and a missing gain only from an equal or weaker one.
    """
    if (
        isinstance(card, SourceCard)
        or card.detail_level == "summary"
        or "uncertain" in (card.outcome, v.outcome)
        or (card.measured_on, card.evidence) != (v.measured_on, v.evidence)
        or _team(card.kaggle_team) == _team(v.kaggle_team)
        or card.github.casefold() == v.github.casefold()
    ):
        return "uncounted"
    gain = v.outcome == "improved"
    their_start = compute_outcome(card.baseline_score, v.baseline_score, max(card.noise, v.noise), direction)
    if their_start == ("worse" if gain else "improved"):
        return "different_baseline"
    return "confirms" if gain == (card.outcome == "improved") else "refutes"


def tally(card: Card, verifications: Iterable[Verification], direction: str) -> dict[str, int]:
    """Count judgements, using only the newest verification from each team."""
    newest = {_team(v.kaggle_team): v for v in sorted(verifications, key=lambda v: v.created)}
    counts = {"confirms": 0, "refutes": 0, "different_baseline": 0, "uncounted": 0}
    for v in newest.values():
        counts[judge(card, v, direction)] += 1
    return counts


class Pool:
    # ponytail: every call re-reads all files; add an index past a few thousand cards.
    def __init__(self, path: Path):
        self.path = Path(path)

    def competitions(self) -> dict[str, Competition]:
        found = {}
        for file in sorted(self.path.glob("competitions/*.json")):
            try:
                comp = Competition.parse(_read(file))
            except ValueError:
                continue
            if comp.slug == file.stem:
                found[comp.slug] = comp
        return found

    def cards(self) -> tuple[list[Card], list[str]]:
        """All usable cards, plus a warning for every file that was skipped."""
        comps, cards, warnings = self.competitions(), [], []
        for file in sorted(self.path.glob("cards/*/*.json")):
            try:
                data = _read(file)
                card = parse_card(data)
                if (card.id, card.competition) != (file.stem, file.parent.name):
                    raise ValueError("file name does not match the card")
                if card.competition not in comps:
                    raise ValueError("unknown competition")
                if check_card(card, comps[card.competition]) or check_fields(data):
                    raise ValueError("card does not pass the checks")
                cards.append(card)
            except ValueError:
                warnings.append(f"skipped an invalid card file: {file.stem[:40]!r}")
        return cards, warnings

    def get(self, card_id: str) -> Card | None:
        return next((card for card in self.cards()[0] if card.id == card_id), None)

    def verifications(self, card_id: str) -> list[Verification]:
        if not re.fullmatch(r"[a-z_]+-[0-9]{8}-[0-9a-f]{6}", card_id):
            return []
        found = []
        for file in sorted(self.path.glob(f"verifications/{card_id}/*.json")):
            try:
                data = _read(file)
                v = parse_verification(data)
            except ValueError:
                continue
            if v.card_id == card_id and v.github.casefold() == file.stem.casefold() and not check_fields(data):
                found.append(v)
        return found

    def search(self, query: str, competition: str | None = None, type: str | None = None, limit: int = 10) -> list[Card]:
        words = _words(query)
        hits = []
        for card in self.cards()[0]:
            if card.withdrawn or (competition and card.competition != competition) or (type and card.type != type):
                continue
            text = _words(" ".join(str(getattr(card, name, None) or "") for name in _SEARCHED))
            matches = sum(any(_same_word(word, other) for other in text) for word in words)
            if matches or not query.strip():
                hits.append((getattr(card, "outcome", "") == "uncertain", -matches, -card.created.timestamp(), card))
        hits.sort(key=lambda hit: hit[:3])
        return [hit[3] for hit in hits[:limit]]


def _words(text: str) -> set[str]:
    words = set(re.findall(r"[^\W_]+", text.casefold())) - _STOP_WORDS
    return {word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word for word in words}


def _same_word(asked: str, found: str) -> bool:
    return asked == found or (len(asked) >= 4 and found.startswith(asked))


def _read(file: Path) -> dict:
    data = json.loads(file.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("not a JSON object")
    return data


def _git_env() -> dict[str, str]:
    """Without the variables that could put the user's real address in a commit or point git elsewhere."""
    unwanted = ("GIT_AUTHOR_", "GIT_COMMITTER_", "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")
    return {k: v for k, v in os.environ.items() if not k.startswith(unwanted)} | {"GIT_TERMINAL_PROMPT": "0"}


def run_git(*args: str, cwd: Path | None = None) -> str:
    """Run git without prompts. stdin is closed because the MCP server talks over it."""
    try:
        done = subprocess.run(
            ["git", *args], cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=120, env=_git_env(),
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise PoolError(f"git {args[0]} did not run: {error.__class__.__name__}") from error
    if done.returncode:
        raise PoolError(f"git failed: {done.stderr.strip()[-300:]}")
    return done.stdout.strip()


def sync(path: Path, url: str, max_age: int = 600) -> dict:
    """Bring the local copy up to date. Falls back to the old copy when offline."""
    stamp = path / ".git" / "agent-discuss-sync"
    offline = False
    if not (path / ".git").exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        # Full clone: publishing pushes from this copy, and a shallow one can be refused.
        # No symlinks: a card must never point at another file on this computer.
        run_git(*GH_LOGIN, "clone", "-q", "-c", "core.autocrlf=false", "-c", "core.symlinks=false", "-b", "main", "--",
                url, str(path))
        stamp.touch()
    elif not stamp.exists() or time.time() - stamp.stat().st_mtime >= max_age:
        try:
            run_git("remote", "set-url", "origin", url, cwd=path)
            run_git(*GH_LOGIN, "fetch", "-q", "origin", "main", cwd=path)
            run_git("reset", "-q", "--hard", "FETCH_HEAD", cwd=path)
            stamp.touch()
        except PoolError:
            offline = True
    if not (path / "competitions").is_dir():
        # Never report an empty pool here: an agent would read it as "nobody has tried this".
        raise PoolError(f"{path} is not a complete card pool. Check the pool address, or delete that folder and try again.")
    updated = datetime.fromtimestamp(stamp.stat().st_mtime, timezone.utc) if stamp.exists() else None
    return {"updated_at": updated and updated.isoformat(timespec="seconds"), "offline": offline}


def new_card_problems(card: Card, comp: Competition | None, now: datetime) -> list[str]:
    """Rules for a card that is not in the pool yet. Used locally and on GitHub."""
    if comp is None:
        return ["competition: not in the pool's list"]
    if now > comp.deadline:
        return ["competition: has ended, new cards are closed"]
    return check_card(card, comp)


def verification_problems(v: Verification, card: Card | None, comp: Competition | None) -> list[str]:
    """Rules for a verification. Used locally and on GitHub."""
    if card is None or comp is None:
        return ["card_id: no such card in the pool"]
    if card.withdrawn:
        return ["card_id: this card was withdrawn"]
    if isinstance(card, SourceCard):
        return ["card_id: source cards have no verifications"]
    problems = [f"{name}: must be the same as on the card"
                for name in ("measured_on", "evidence") if getattr(v, name) != getattr(card, name)]
    return problems + check_card(v, comp)
