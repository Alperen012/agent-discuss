"""Local settings and drafts."""

import json
import math
import os
import re
import secrets
import tomllib
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Literal

from pydantic import ValidationError

from .guard import check_fields
from .models import SourceCard, compute_outcome, describe, parse_card, parse_verification
from .pool import Pool, new_card_problems, sync, verification_problems

PUBLIC_POOL = "https://github.com/Alperen012/agent-discuss"
PoolName = Literal["public", "team"]
_DRAFT_ID = re.compile(r"(?:verify-|withdraw-)?(?:experiment|dead_end|source)-[0-9]{8}-[0-9a-f]{6}")
_SYSTEM_FIELDS = ("id", "created", "github", "kaggle_team", "outcome", "withdrawn", "card_id")
_SCORES = ("baseline_score", "result_score")


class ConfigError(Exception):
    pass


class NotSetUp(ConfigError):
    pass


class DraftError(Exception):
    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


@dataclass
class Config:
    github: str
    kaggle_team: str
    competitions: list[str]
    public_pool: str
    team_pool: str | None = None
    banned_words: dict[str, list[str]] = field(default_factory=dict)


@dataclass
class Draft:
    id: str
    pool: PoolName
    path: str  # where the file goes inside the pool
    body: dict  # exactly what will be published
    private: dict = field(default_factory=dict)  # stays on this computer
    hold_until: date | None = None


def home() -> Path:
    return Path(os.environ.get("AGENT_DISCUSS_HOME") or Path.home() / ".agent-discuss")


def load_config(home: Path) -> Config:
    try:
        data = tomllib.loads((home / "config.toml").read_text(encoding="utf-8"))
        return Config(**data)
    except FileNotFoundError:
        raise NotSetUp("No settings found. Run: agent-discuss init") from None
    except (TypeError, ValueError) as error:
        raise ConfigError(f"{home / 'config.toml'} is not valid: {error}") from None


def config_for_reading(home: Path) -> Config:
    """Reading the public pool needs no settings and no account."""
    try:
        return load_config(home)
    except NotSetUp:
        return Config(github="", kaggle_team="", competitions=[], public_pool=PUBLIC_POOL)


def write_config(home: Path, config: Config) -> None:
    # JSON strings and string lists are also valid TOML.
    dump = lambda value: json.dumps(value, ensure_ascii=False)
    lines = [f"{key} = {dump(value)}" for key, value in asdict(config).items() if key != "banned_words" and value]
    lines += ["", "# Words that must never appear in a card, such as column names.", "[banned_words]"]
    lines += [f"{dump(slug)} = {dump(words)}" for slug, words in config.banned_words.items()]
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.toml").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def open_pool(home: Path, config: Config, name: PoolName, max_age: int = 600) -> tuple[Pool, dict]:
    url = config.public_pool if name == "public" else config.team_pool
    if not url:
        raise ConfigError(f"No team_pool is set in {home / 'config.toml'}")
    path = home / "pools" / name
    return Pool(path), sync(path, url, max_age)


def draft_card(fields: dict, config: Config, pool: Pool, now: datetime, *, pool_name: PoolName = "public",
               hold_until: date | None = None) -> Draft:
    _refuse_system_fields(fields)
    kind, slug = fields.get("type"), fields.get("competition")
    if kind not in ("experiment", "dead_end", "source"):
        raise DraftError(["type: must be experiment, dead_end or source"])
    if slug not in config.competitions:
        raise DraftError(["competition: not in your allowed list"])
    comp = pool.competitions().get(slug)
    if comp is None:
        raise DraftError(["competition: not in the pool's list"])
    card_id = f"{kind}-{now:%Y%m%d}-{secrets.token_hex(3)}"
    body, private = _signed(fields, config, now) | {"id": card_id}, {}
    if kind != "source":
        body.setdefault("detail_level", "full")
        _add_outcome(body, comp.direction)
        if body["detail_level"] == "summary":
            private = {name: body.pop(name) for name in _SCORES}
    draft = Draft(card_id, pool_name, f"cards/{slug}/{card_id}.json", body, private, hold_until)
    return _checked(draft, config, pool, now)


def draft_verification(card_id: str, fields: dict, config: Config, pool: Pool, now: datetime, *,
                       pool_name: PoolName = "public", hold_until: date | None = None) -> Draft:
    _refuse_system_fields(fields)
    card = pool.get(card_id)
    if card is None:
        raise DraftError(["card_id: no such card in the pool"])
    if isinstance(card, SourceCard):
        raise DraftError(["card_id: source cards have no verifications"])
    body = {"measured_on": card.measured_on, "evidence": card.evidence}
    body |= _signed(fields, config, now) | {"card_id": card.id}
    _add_outcome(body, pool.competitions()[card.competition].direction)
    path = f"verifications/{card.id}/{config.github}.json"
    return _checked(Draft(f"verify-{card.id}", pool_name, path, body, {}, hold_until), config, pool, now)


def draft_withdrawal(card_id: str, reason: str, config: Config, pool: Pool, *, pool_name: PoolName = "public") -> Draft:
    card = pool.get(card_id)
    if card is None or card.github != config.github:
        raise DraftError(["card_id: you have no card with this id in the pool"])
    path = f"cards/{card.competition}/{card.id}.json"
    body = json.loads((pool.path / path).read_text(encoding="utf-8")) | {"withdrawn": reason}
    return _checked(Draft(f"withdraw-{card.id}", pool_name, path, body), config, pool, datetime.now(timezone.utc))


def validate_draft(draft: Draft, config: Config, pool: Pool, now: datetime) -> list[str]:
    """Every check a draft must pass. Runs when it is written and again before it is published."""
    body, comps = draft.body, pool.competitions()
    try:
        item = parse_verification(body) if draft.id.startswith("verify-") else parse_card(body)
    except ValidationError as error:
        return check_fields(body) + describe(error)
    if draft.id.startswith("verify-"):
        card = pool.get(item.card_id)
        slug, expected_path = card.competition if card else "", f"verifications/{item.card_id}/{item.github}.json"
        problems = verification_problems(item, card, comps.get(slug))
    else:
        slug, expected_path = item.competition, f"cards/{item.competition}/{item.id}.json"
        problems = [] if item.withdrawn else new_card_problems(item, comps.get(slug), now)
    if problems:
        return problems
    if slug not in config.competitions:
        problems.append("competition: not in your allowed list")
    if (item.github, draft.path) != (config.github, expected_path):
        problems.append("github: does not match your settings or the file path")
    return problems + check_fields(body, config.banned_words.get(slug, []))


def save_draft(home: Path, draft: Draft) -> None:
    data = asdict(draft) | {"hold_until": draft.hold_until and draft.hold_until.isoformat()}
    _write(home / "drafts" / f"{draft.id}.json", data)


def load_draft(home: Path, draft_id: str) -> Draft:
    if not _DRAFT_ID.fullmatch(draft_id):
        raise DraftError([f"not a draft id: {draft_id[:60]!r}"])
    try:
        data = json.loads((home / "drafts" / f"{draft_id}.json").read_text(encoding="utf-8"))
        return Draft(**data | {"hold_until": data["hold_until"] and date.fromisoformat(data["hold_until"])})
    except FileNotFoundError:
        raise DraftError([f"no draft called {draft_id}"]) from None
    except (KeyError, TypeError, ValueError):
        raise DraftError([f"the draft file {draft_id} is damaged"]) from None


def list_drafts(home: Path) -> list[Draft]:
    return [load_draft(home, file.stem) for file in sorted((home / "drafts").glob("*.json"))]


def mark_published(home: Path, draft_id: str, pr_url: str) -> None:
    draft = load_draft(home, draft_id)
    _write(home / "published" / f"{draft_id}.json", {"pr": pr_url, "body": draft.body, "private": draft.private})
    (home / "drafts" / f"{draft_id}.json").unlink()


def _write(file: Path, data: dict) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


def _refuse_system_fields(fields: dict) -> None:
    taken = [f"{name}: filled in by the system" for name in _SYSTEM_FIELDS if name in fields]
    if taken:
        raise DraftError(taken)


def _signed(fields: dict, config: Config, now: datetime) -> dict:
    created = now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    body = {name: value for name, value in fields.items() if value is not None}
    return body | {"created": created, "github": config.github, "kaggle_team": config.kaggle_team}


def _add_outcome(body: dict, direction: str) -> None:
    if body.get("evidence") == "verifier":
        body.setdefault("noise", 0)
    names = [*_SCORES, "noise"] if "noise" in body else [*_SCORES]
    bad = [name for name in names if not _is_number(body.get(name))]
    if bad:
        raise DraftError([f"{name}: a number is required" for name in bad])
    body["outcome"] = compute_outcome(body["baseline_score"], body["result_score"], body.get("noise"), direction)


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _checked(draft: Draft, config: Config, pool: Pool, now: datetime) -> Draft:
    problems = validate_draft(draft, config, pool, now)
    if problems:
        raise DraftError(problems)
    return draft
