"""Card, verification and competition models, and the outcome calculation."""

import json
import math
from datetime import date
from typing import Annotated, Literal, Union
from urllib.parse import urlsplit

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, model_validator

Outcome = Literal["improved", "no_effect", "worse", "uncertain"]
Direction = Literal["minimize", "maximize"]
Evidence = Literal["cv", "public_lb", "verifier"]


def _https_url(value: str) -> str:
    parts = urlsplit(value)
    if parts.scheme != "https" or not parts.hostname or "@" in parts.netloc or "\\" in value:
        raise ValueError("must be a plain https link")
    return value


def _kaggle_url(value: str) -> str:
    if urlsplit(_https_url(value)).netloc not in ("kaggle.com", "www.kaggle.com"):
        raise ValueError("must be a kaggle.com link")
    return value


def _text(limit: int):
    return Annotated[str, Field(max_length=limit, pattern=r"\S")]


# The regex engine pydantic uses matches "$" only at the very end of the text.
CardId = Annotated[str, Field(pattern=r"^(experiment|dead_end|source)-[0-9]{8}-[0-9a-f]{6}$")]
Slug = Annotated[str, Field(pattern=r"^[a-z0-9-]{1,80}$")]
GithubName = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9-]{0,38}$")]
Score = Annotated[float, Field(allow_inf_nan=False)]
Noise = Annotated[float, Field(allow_inf_nan=False, ge=0)]
HttpsUrl = Annotated[str, Field(max_length=300), AfterValidator(_https_url)]
KaggleUrl = Annotated[str, Field(max_length=300), AfterValidator(_kaggle_url)]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    @classmethod
    def parse(cls, data: dict):
        return cls.model_validate_json(json.dumps(data))


class Competition(_Model):
    slug: Slug
    title: _text(120)
    metric: _text(300)
    direction: Direction
    deadline: AwareDatetime
    rules_url: KaggleUrl
    rules_checked_on: date


class _CardBase(_Model):
    id: CardId
    type: str
    competition: Slug
    created: AwareDatetime
    title: _text(120)
    github: GithubName
    kaggle_team: _text(80)
    tags: list[_text(30)] = Field(default=[], max_length=5)
    source_url: KaggleUrl | None = None
    withdrawn: _text(300) | None = None

    @model_validator(mode="after")
    def _id_matches_type(self):
        if not self.id.startswith(f"{self.type}-"):
            raise ValueError("id must start with the card type")
        return self


class _MeasuredCard(_CardBase):
    tried: _text(500)
    scope: _text(300)
    setup: _text(300)
    measured_on: _text(120)
    detail_level: Literal["full", "summary"]
    baseline_score: Score | None = None
    result_score: Score | None = None
    evidence: Evidence
    noise: Noise | None = None
    outcome: Outcome
    retry_if: _text(300) | None = None

    @model_validator(mode="after")
    def _scores_match_detail_level(self):
        _check_noise(self)
        scores = (self.baseline_score, self.result_score)
        if self.detail_level == "full" and None in scores:
            raise ValueError("a full card needs baseline_score and result_score")
        if self.detail_level == "summary" and scores != (None, None):
            raise ValueError("a summary card must not contain scores")
        return self


class ExperimentCard(_MeasuredCard):
    type: Literal["experiment"]


class DeadEndCard(_MeasuredCard):
    type: Literal["dead_end"]
    retry_if: _text(300)

    @model_validator(mode="after")
    def _is_not_a_gain(self):
        if self.outcome == "improved":
            raise ValueError("a card that improved the score is not a dead end")
        return self


class SourceCard(_CardBase):
    type: Literal["source"]
    url: HttpsUrl
    kind: Literal["paper", "repo", "discussion", "notebook", "dataset"]
    summary: _text(500)
    useful_for: _text(300)


Card = Annotated[Union[ExperimentCard, DeadEndCard, SourceCard], Field(discriminator="type")]
_CARD = TypeAdapter(Card)


class Verification(_Model):
    card_id: CardId
    github: GithubName
    kaggle_team: _text(80)
    created: AwareDatetime
    baseline_score: Score
    result_score: Score
    evidence: Evidence
    noise: Noise | None = None
    scope: _text(300)
    measured_on: _text(120)
    feedback: _text(500)
    outcome: Outcome

    @model_validator(mode="after")
    def _noise_matches_evidence(self):
        _check_noise(self)
        return self


def _check_noise(item) -> None:
    if item.evidence == "verifier" and item.noise != 0:
        raise ValueError("verifier scores are exact, so noise must be 0")


def parse_card(data: dict) -> Card:
    return _CARD.validate_json(json.dumps(data))


def parse_verification(data: dict) -> Verification:
    return Verification.parse(data)


def describe(error: ValidationError) -> list[str]:
    """Readable problems without the rejected text, which may hold a secret."""
    return [
        f"{'.'.join(map(str, e['loc'])) or 'card'}: {e['msg']}"
        for e in error.errors(include_input=False, include_url=False)
    ]


def render(body: dict) -> str:
    """The one JSON form used for drafts on screen and files in the pool."""
    return json.dumps(body, indent=2, ensure_ascii=False, sort_keys=True) + "\n"


def compute_outcome(baseline: float, result: float, noise: float | None, direction: str) -> Outcome:
    if noise is None:
        return "uncertain"
    delta = result - baseline
    if (
        abs(delta) <= noise
        or math.isclose(abs(delta), noise, rel_tol=1e-9)
        or math.isclose(result, baseline, rel_tol=1e-12)
    ):
        return "no_effect"
    return "improved" if (delta < 0) == (direction == "minimize") else "worse"


def check_card(item: Card | Verification, comp: Competition) -> list[str]:
    """Problems that need the competition: the outcome must follow from the scores."""
    if getattr(item, "baseline_score", None) is None:
        return []
    expected = compute_outcome(item.baseline_score, item.result_score, item.noise, comp.direction)
    return [] if item.outcome == expected else [f"outcome: should be {expected}"]
