import json

import pytest
from conftest import card_data, source_data, verification_data
from pydantic import ValidationError

from agent_discuss.models import check_card, compute_outcome, parse_card, parse_verification, render


@pytest.mark.parametrize("base,res,noise,direction,expected", [
    (20.0, 19.0, 0, "minimize", "improved"),
    (20.0, 21.0, 0, "minimize", "worse"),
    (0.80, 0.85, 0.01, "maximize", "improved"),
    (0.85, 0.80, 0.01, "maximize", "worse"),
    (0.80, 0.85, 0.05, "maximize", "no_effect"),  # exactly at the noise limit
    (0.85, 0.80, 0.05, "maximize", "no_effect"),
    (20.0, 20.0, 0, "minimize", "no_effect"),
    (20.0000000002, 20.0000000001, 0, "minimize", "improved"),  # tiny but real
    (20.0, 19.0, None, "minimize", "uncertain"),
])
def test_outcome(base, res, noise, direction, expected):
    assert compute_outcome(base, res, noise, direction) == expected


def test_valid_examples():
    parse_card(card_data())
    parse_card(card_data(type="experiment", retry_if=None))
    parse_card(source_data())
    parse_card(card_data(source_url="https://www.kaggle.com/code/alice/demo"))
    parse_verification(verification_data())


@pytest.mark.parametrize("changes", [
    {"baseline_score": None},  # a full card needs a baseline
    {"baseline_score": float("nan")},
    {"result_score": float("inf")},
    {"result_score": "20"},
    {"noise": 0.1},  # a verifier is exact
    {"noise": None},
    {"evidence": "cv", "noise": -0.1},
    {"retry_if": None},
    {"outcome": "improved", "result_score": 19.0},  # a gain is not a dead end
    {"detail_level": "summary"},  # a summary card must not carry scores
    {"title": "x" * 121},
    {"title": "   "},
    {"tags": ["a", "b", "c", "d", "e", "f"]},
    {"surprise": 1},
    {"id": "../../evil"},
    {"id": "dead_end-20270101-abc123\n"},
    {"id": "experiment-20270101-abc123"},  # prefix must match the type
    {"competition": "../evil"},
    {"github": "../evil"},
    {"created": "2027-01-01T10:00:00"},  # no time zone
    {"source_url": "https://kaggle.com.evil.example/x"},
    {"source_url": "https://www.kaggle.com@evil.example/x"},
    {"source_url": "http://www.kaggle.com/x"},
])
def test_bad_cards_are_rejected(changes):
    with pytest.raises(ValidationError):
        parse_card(card_data(**changes))


@pytest.mark.parametrize("changes", [
    {"url": "http://arxiv.org/abs/1"},
    {"url": "javascript:alert(1)"},
    {"url": "https://user:pw@arxiv.org/abs/1"},
    {"kind": "rumour"},
])
def test_bad_sources_are_rejected(changes):
    with pytest.raises(ValidationError):
        parse_card(source_data(**changes))


def test_summary_card_without_scores_is_valid():
    parse_card(card_data(detail_level="summary", baseline_score=None, result_score=None))


def test_claimed_outcome_must_match(comp_min, comp_max):
    card = parse_card(card_data(type="experiment", outcome="improved", retry_if=None))
    assert check_card(card, comp_min) == ["outcome: should be no_effect"]
    gain = parse_card(card_data(type="experiment", outcome="improved", result_score=19.0, retry_if=None))
    assert check_card(gain, comp_min) == []
    assert check_card(gain, comp_max) == ["outcome: should be worse"]
    assert check_card(parse_verification(verification_data(outcome="worse")), comp_min) == [
        "outcome: should be no_effect"
    ]


def test_render_is_stable_and_keeps_unicode():
    text = render(card_data(kaggle_team="Kağıt Kareler"))
    assert "Kağıt Kareler" in text and text.endswith("}\n")
    assert render(json.loads(text)) == text
