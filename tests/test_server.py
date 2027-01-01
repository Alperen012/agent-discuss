import pytest
from conftest import (
    FIELDS, add_card, add_verification, card_data, commit_all, make_config, source_data, verification_data,
)
from mcp import Client

from agent_discuss.drafts import list_drafts, write_config
from agent_discuss.server import NOTICE, create_server

pytestmark = pytest.mark.anyio
CARD = "dead_end-20270101-abc123"


@pytest.fixture
def home(tmp_path, pool_dir):
    add_card(pool_dir, card_data())
    add_card(pool_dir, source_data())
    add_verification(pool_dir, verification_data(result_score=19.0, outcome="improved"))
    (pool_dir / "cards/demo-comp/broken.json").write_text("{", encoding="utf-8")
    commit_all(pool_dir)
    write_config(tmp_path / "home", make_config(public_pool=str(pool_dir)))
    return tmp_path / "home"


async def call(home, tool, **arguments):
    async with Client(create_server(home)) as client:
        return await client.call_tool(tool, arguments)


async def test_tool_list_has_no_publish(home):
    async with Client(create_server(home)) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
    assert names == {"search_cards", "get_card", "draft_card", "confirm_or_refute", "list_drafts"}


async def test_search(home):
    result = (await call(home, "search_cards", query="batch size")).structured_content
    assert result["notice"] == NOTICE and result["offline"] is False and result["pool_updated_at"]
    assert len(result["warnings"]) == 1
    assert result["cards"] == [{
        "id": CARD, "type": "dead_end", "competition": "demo-comp", "title": "Larger batch size gives no gain",
        "outcome": "no_effect", "evidence_note": "no gain within this scope", "scope": "12 settings, one run each",
        "confirms": 0, "refutes": 1, "different_baseline": 0, "uncounted": 0,
    }]


async def test_get_card(home):
    result = (await call(home, "get_card", card_id=CARD)).structured_content
    assert result["notice"] == NOTICE and result["card"]["retry_if"] == "The model becomes much smaller"
    assert [(v["github"], v["judgement"]) for v in result["verifications"]] == [("bob", "refutes")]
    assert (await call(home, "get_card", card_id="nope")).is_error


async def test_draft_returns_similar_cards_and_next_step(home):
    result = (await call(home, "draft_card", fields=FIELDS, hold_until="2027-01-19")).structured_content
    saved = list_drafts(home)[0]
    assert result["draft_id"] == saved.id and result["similar_cards"] == [CARD]
    assert f"agent-discuss publish {saved.id}" in result["next_step"]
    assert saved.hold_until.isoformat() == "2027-01-19"
    listed = (await call(home, "list_drafts")).structured_content["drafts"]
    assert listed[0]["id"] == saved.id and listed[0]["hold_until"] == "2027-01-19"


async def test_confirm_or_refute_makes_a_draft(home):
    write_config(home, make_config(github="carol", kaggle_team="Team C",
                                   public_pool=str(home.parent / "pool")))
    fields = {"baseline_score": 20.0, "result_score": 20.0, "scope": "10 values", "feedback": "No gain either"}
    result = (await call(home, "confirm_or_refute", card_id=CARD, fields=fields)).structured_content
    assert result["draft_id"] == f"verify-{CARD}" and result["preview"]["outcome"] == "no_effect"


async def test_bad_draft_is_an_error_without_the_secret(home):
    secret = "0123456789abcdef0123456789abcdef"
    result = await call(home, "draft_card", fields={**FIELDS, "tried": f"key {secret}"})
    assert result.is_error and "tried: secret" in result.content[0].text and secret not in result.content[0].text
    assert list_drafts(home) == []


async def test_reading_needs_no_settings_or_account(home, tmp_path, monkeypatch):
    monkeypatch.setattr("agent_discuss.drafts.PUBLIC_POOL", str(tmp_path / "pool"), raising=False)
    found = (await call(tmp_path / "empty", "search_cards", query="batch size")).structured_content
    assert [card["id"] for card in found["cards"]] == [CARD]
    assert not (await call(tmp_path / "empty", "get_card", card_id=CARD)).is_error


async def test_clear_errors(home, tmp_path):
    missing = await call(tmp_path / "empty", "draft_card", fields=FIELDS)
    assert missing.is_error and "agent-discuss init" in missing.content[0].text
    team = await call(home, "search_cards", query="x", pool="team")
    assert team.is_error and "team_pool" in team.content[0].text
    when = await call(home, "draft_card", fields=FIELDS, hold_until="soon")
    assert when.is_error and "hold_until" in when.content[0].text
