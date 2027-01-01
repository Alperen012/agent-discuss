import subprocess
from datetime import datetime, timezone

import pytest

from agent_discuss.drafts import Config
from agent_discuss.models import Competition, render


def competition_data(**changes):
    data = {
        "slug": "demo-comp",
        "title": "Demo Competition",
        "metric": "demo metric",
        "direction": "minimize",
        "deadline": "2030-01-01T00:00:00Z",
        "rules_url": "https://www.kaggle.com/competitions/demo-comp/rules",
        "rules_checked_on": "2027-01-01",
    }
    return _apply(data, changes)


def card_data(**changes):
    """A valid dead-end card. A change set to None removes the field."""
    data = {
        "type": "dead_end",
        "competition": "demo-comp",
        "created": "2027-01-01T10:00:00Z",
        "title": "Larger batch size gives no gain",
        "github": "alice",
        "kaggle_team": "Team A",
        "tried": "Raised the batch size in the second stage",
        "scope": "12 settings, one run each",
        "setup": "Every result checked by an exact verifier",
        "measured_on": "total score",
        "detail_level": "full",
        "baseline_score": 20.0,
        "result_score": 20.0,
        "evidence": "verifier",
        "noise": 0,
        "outcome": "no_effect",
        "retry_if": "The model becomes much smaller",
    }
    data["id"] = f"{changes.get('type', data['type'])}-20270101-abc123"
    return _apply(data, changes)


def source_data(**changes):
    data = {
        "id": "source-20270101-abc123",
        "type": "source",
        "competition": "demo-comp",
        "created": "2027-01-01T10:00:00Z",
        "title": "Survey of training schedules",
        "github": "alice",
        "kaggle_team": "Team A",
        "url": "https://arxiv.org/abs/2001.00001",
        "kind": "paper",
        "summary": "Compares three ways to lower the learning rate",
        "useful_for": "Choosing a schedule",
    }
    return _apply(data, changes)


def verification_data(**changes):
    data = {
        "card_id": "dead_end-20270101-abc123",
        "github": "bob",
        "kaggle_team": "Team B",
        "created": "2027-01-02T10:00:00Z",
        "baseline_score": 20.0,
        "result_score": 20.0,
        "evidence": "verifier",
        "noise": 0,
        "scope": "9 settings, one run each",
        "measured_on": "total score",
        "feedback": "Same idea, no gain for us either",
        "outcome": "no_effect",
    }
    return _apply(data, changes)


def _apply(data, changes):
    return {k: v for k, v in {**data, **changes}.items() if v is not None}


@pytest.fixture
def comp_min():
    return Competition.parse(competition_data())


@pytest.fixture
def comp_max():
    return Competition.parse(competition_data(direction="maximize"))


@pytest.fixture
def anyio_backend():
    return "asyncio"


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render(data), encoding="utf-8", newline="\n")


def add_card(pool_dir, data):
    write_json(pool_dir / "cards" / data["competition"] / f"{data['id']}.json", data)


def add_verification(pool_dir, data):
    write_json(pool_dir / "verifications" / data["card_id"] / f"{data['github']}.json", data)


@pytest.fixture
def pool_dir(tmp_path):
    path = tmp_path / "pool"
    write_json(path / "competitions" / "demo-comp.json", competition_data())
    return path


def git(*args, cwd):
    done = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True, encoding="utf-8")
    return done.stdout.strip()


def commit_all(path):
    if not (path / ".git").exists():
        git("init", "-q", "-b", "main", cwd=path)
    git("add", "-A", cwd=path)
    git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "pool", cwd=path)


NOW = datetime(2027, 1, 5, 12, 0, tzinfo=timezone.utc)
FIELDS = {
    "type": "dead_end",
    "competition": "demo-comp",
    "title": "Larger batch size gives no gain",
    "tried": "Raised the batch size in the second stage",
    "scope": "12 settings, one run each",
    "setup": "Every result checked by an exact verifier",
    "measured_on": "total score",
    "baseline_score": 20.0,
    "result_score": 20.0,
    "evidence": "verifier",
    "retry_if": "The model becomes much smaller",
}


def make_config(**changes):
    values = {
        "github": "alice", "kaggle_team": "Team A", "competitions": ["demo-comp"],
        "public_pool": "https://github.com/owner/pool", "team_pool": None,
        "banned_words": {"demo-comp": ["customer_age"]},
    }
    return Config(**{**values, **changes})
