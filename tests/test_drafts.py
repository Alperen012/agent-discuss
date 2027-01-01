from datetime import date, datetime, timezone

import pytest
from conftest import FIELDS, NOW, add_card, card_data, make_config, source_data, verification_data

from agent_discuss.drafts import (
    ConfigError, DraftError, draft_card, draft_verification, draft_withdrawal, list_drafts, load_config, load_draft,
    mark_published, save_draft, validate_draft, write_config,
)
from agent_discuss.pool import Pool

CARD = "dead_end-20270101-abc123"
CHECK = {"baseline_score": 20.0, "result_score": 19.0, "scope": "9 settings", "feedback": "It helped us"}


def make(pool_dir, config=None, **changes):
    fields = {k: v for k, v in {**FIELDS, **changes}.items() if v is not None}
    return draft_card(fields, config or make_config(), Pool(pool_dir), NOW)


def test_card_draft(pool_dir):
    d = make(pool_dir)
    assert d.body["outcome"] == "no_effect" and d.body["github"] == "alice" and d.body["noise"] == 0
    assert d.path == f"cards/demo-comp/{d.id}.json" and d.id.startswith("dead_end-20270105-")
    assert validate_draft(d, make_config(), Pool(pool_dir), NOW) == []


@pytest.mark.parametrize("name", ["outcome", "github", "kaggle_team", "id", "created", "withdrawn"])
def test_system_fields_cannot_be_supplied(pool_dir, name):
    with pytest.raises(DraftError) as error:
        make(pool_dir, **{name: "x"})
    assert error.value.problems == [f"{name}: filled in by the system"]


def test_summary_keeps_scores_private(pool_dir):
    d = make(pool_dir, detail_level="summary")
    assert d.body["outcome"] == "no_effect"
    assert "baseline_score" not in d.body and "result_score" not in d.body
    assert d.private == {"baseline_score": 20.0, "result_score": 20.0}


@pytest.mark.parametrize("changes,problem", [
    ({"competition": "other-comp"}, "competition: not in your allowed list"),
    ({"baseline_score": None}, "baseline_score: a number is required"),
    ({"result_score": "19"}, "result_score: a number is required"),
    ({"result_score": float("nan")}, "result_score: a number is required"),
    ({"tried": "Used the Customer_Age column"}, "tried: banned_word"),
    ({"tried": "call fit(depth=6)"}, "tried: code"),
    ({"type": "rumour"}, "type: must be experiment, dead_end or source"),
])
def test_rejects(pool_dir, changes, problem):
    with pytest.raises(DraftError) as error:
        make(pool_dir, **changes)
    assert problem in error.value.problems


def test_a_gain_is_not_a_dead_end(pool_dir):
    with pytest.raises(DraftError):
        make(pool_dir, result_score=19.0)


def test_rejects_competition_missing_from_pool(pool_dir):
    with pytest.raises(DraftError) as error:
        make(pool_dir, make_config(competitions=["new-comp"]), competition="new-comp")
    assert error.value.problems == ["competition: not in the pool's list"]


def test_rejects_ended_competition(pool_dir):
    with pytest.raises(DraftError) as error:
        draft_card(FIELDS, make_config(), Pool(pool_dir), datetime(2031, 1, 1, tzinfo=timezone.utc))
    assert error.value.problems == ["competition: has ended, new cards are closed"]


def test_verification_draft(pool_dir):
    add_card(pool_dir, card_data())
    bob = make_config(github="bob", kaggle_team="Team B")
    d = draft_verification(CARD, CHECK, bob, Pool(pool_dir), NOW)
    assert d.path == f"verifications/{CARD}/bob.json" and d.id == f"verify-{CARD}"
    assert (d.body["outcome"], d.body["measured_on"], d.body["evidence"]) == ("improved", "total score", "verifier")


def test_verification_must_match_card(pool_dir):
    add_card(pool_dir, card_data())
    add_card(pool_dir, source_data())
    add_card(pool_dir, card_data(id="dead_end-20270102-aaaaaa", withdrawn="Wrong scope"))
    for card_id, extra, problem in [
        (CARD, {"measured_on": "one fold"}, "measured_on: must be the same as on the card"),
        (CARD, {"evidence": "cv", "noise": 0.1}, "evidence: must be the same as on the card"),
        ("source-20270101-abc123", {}, "card_id: source cards have no verifications"),
        ("dead_end-20270102-aaaaaa", {}, "card_id: this card was withdrawn"),
        ("dead_end-20270109-ffffff", {}, "card_id: no such card in the pool"),
    ]:
        with pytest.raises(DraftError) as error:
            draft_verification(card_id, {**CHECK, **extra}, make_config(github="bob"), Pool(pool_dir), NOW)
        assert error.value.problems == [problem]


def test_withdrawal_only_changes_withdrawn(pool_dir):
    add_card(pool_dir, card_data())
    d = draft_withdrawal(CARD, "Wrong scope", make_config(), Pool(pool_dir))
    assert d.body == {**card_data(), "withdrawn": "Wrong scope"}
    with pytest.raises(DraftError):
        draft_withdrawal(CARD, "Not mine", make_config(github="bob"), Pool(pool_dir))
    d.path = "../../outside.json"
    assert validate_draft(d, make_config(), Pool(pool_dir), NOW) == ["github: does not match your settings or the file path"]


def test_saved_draft_round_trips_with_unicode_and_hold_date(pool_dir, tmp_path):
    d = draft_card(FIELDS, make_config(kaggle_team="Kağıt Kareler 🟦"), Pool(pool_dir), NOW, hold_until=date(2027, 1, 19))
    save_draft(tmp_path, d)
    assert load_draft(tmp_path, d.id) == d and list_drafts(tmp_path) == [d]
    assert d.body["kaggle_team"] == "Kağıt Kareler 🟦"
    assert "hold_until" not in d.body
    mark_published(tmp_path, d.id, "https://github.com/owner/pool/pull/1")
    assert list_drafts(tmp_path) == []


def test_draft_id_cannot_leave_the_folder(tmp_path):
    for bad in ("../config", "dead_end-20270101-abc123/../../x", ""):
        with pytest.raises(DraftError):
            load_draft(tmp_path, bad)


def test_config_round_trip_and_missing(tmp_path):
    config = make_config(kaggle_team='Kağıt "Kareler" 🟦', team_pool="https://github.com/owner/team")
    with pytest.raises(ConfigError, match="agent-discuss init"):
        load_config(tmp_path)
    write_config(tmp_path, config)
    assert load_config(tmp_path) == config
