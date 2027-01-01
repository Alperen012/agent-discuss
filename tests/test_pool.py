import pytest
from conftest import add_card, add_verification, card_data, commit_all, source_data, verification_data

from agent_discuss.models import parse_card, parse_verification
from agent_discuss.pool import Pool, PoolError, judge, sync, tally


def verdict(card_changes, base, res, **verification_changes):
    outcome = "no_effect" if base == res else "improved"
    v = {"baseline_score": base, "result_score": res, "outcome": outcome, **verification_changes}
    return judge(parse_card(card_data(**card_changes)), parse_verification(verification_data(**v)), "minimize")


@pytest.mark.parametrize("base,res,expected", [
    (20.0, 19.0, "refutes"),  # gain from an equal baseline
    (19.5, 19.0, "refutes"),  # gain from a better baseline
    (21.0, 20.5, "different_baseline"),  # gain from a weaker baseline proves nothing
    (20.0, 20.0, "confirms"),
    (21.0, 21.0, "confirms"),  # no gain even from a weaker baseline
    (19.5, 19.5, "different_baseline"),
])
def test_judge_dead_end(base, res, expected):
    assert verdict({}, base, res) == expected


GAIN = {"type": "experiment", "result_score": 19.0, "outcome": "improved"}


@pytest.mark.parametrize("base,res,expected", [
    (20.0, 19.0, "confirms"),
    (20.0, 20.0, "refutes"),
    (21.0, 20.0, "different_baseline"),
])
def test_judge_improved_experiment(base, res, expected):
    assert verdict(GAIN, base, res) == expected


@pytest.mark.parametrize("card_changes,verification_changes", [
    ({"detail_level": "summary", "baseline_score": None, "result_score": None}, {}),
    ({"evidence": "cv", "noise": None, "outcome": "uncertain"}, {"evidence": "cv"}),
    ({"evidence": "cv"}, {"evidence": "cv", "noise": None, "outcome": "uncertain"}),
    ({"kaggle_team": " Team A "}, {"kaggle_team": "team a"}),
    ({}, {"github": "Alice"}),  # the author under another team name
    ({}, {"measured_on": "one fold"}),
])
def test_uncounted(card_changes, verification_changes):
    assert verdict(card_changes, 20.0, 20.0, **verification_changes) == "uncounted"


def test_one_vote_per_team():
    old = verification_data(github="bob", created="2027-01-02T00:00:00Z")
    new = verification_data(github="carol", kaggle_team="TEAM B", created="2027-01-03T00:00:00Z",
                            result_score=19.0, outcome="improved")
    votes = [parse_verification(v) for v in (new, old)]
    assert tally(parse_card(card_data()), votes, "minimize") == {
        "confirms": 0, "refutes": 1, "different_baseline": 0, "uncounted": 0
    }


def test_search(pool_dir):
    add_card(pool_dir, card_data())
    add_card(pool_dir, card_data(id="dead_end-20270102-aaaaaa", title="Batch size, batch size again",
                                 evidence="cv", noise=None, outcome="uncertain"))
    add_card(pool_dir, card_data(id="dead_end-20270103-bbbbbb", withdrawn="Wrong scope"))
    add_card(pool_dir, source_data())
    pool = Pool(pool_dir)
    ids = lambda *a, **k: [c.id for c in pool.search(*a, **k)]
    assert ids("batch size") == ["dead_end-20270101-abc123", "dead_end-20270102-aaaaaa"]  # uncertain last
    assert ids("quaternion") == []
    assert len(ids("")) == 3
    assert ids("", type="source") == ["source-20270101-abc123"]
    assert ids("", competition="other-comp") == []
    assert len(ids("", limit=1)) == 1


def test_search_matches_words_not_fragments(pool_dir):
    add_card(pool_dir, card_data())
    add_card(pool_dir, source_data())  # "training" contains "in", "schedules" contains "schedule"
    found = lambda query: [c.type for c in Pool(pool_dir).search(query)]
    assert found("does raising the batch sizes in a later stage help") == ["dead_end"]
    assert found("schedule") == found("sched") == ["source"]
    assert found("in the") == []


def test_private_pools_use_the_gh_login(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr("agent_discuss.pool.run_git", lambda *args, **_: calls.append(args) or "")
    (tmp_path / "old" / ".git").mkdir(parents=True)
    (tmp_path / "old" / "competitions").mkdir()
    sync(tmp_path / "old", "https://github.com/owner/team", max_age=0)
    try:
        sync(tmp_path / "new", "https://github.com/owner/team")
    except (OSError, PoolError):
        pass  # the fake clone creates no folder to work with
    for command in ("fetch", "clone"):
        assert any(command in args and "credential.helper=!gh auth git-credential" in args for args in calls)


def test_damaged_copy_is_an_error_not_an_empty_pool(tmp_path):
    (tmp_path / "pool" / ".git").mkdir(parents=True)  # what a killed download leaves behind
    with pytest.raises(PoolError, match="delete that folder"):
        sync(tmp_path / "pool", str(tmp_path / "nowhere"))


def test_get_and_verifications(pool_dir):
    add_card(pool_dir, card_data())
    add_verification(pool_dir, verification_data())
    pool = Pool(pool_dir)
    assert pool.get("dead_end-20270101-abc123").github == "alice"
    assert pool.get("../../secret") is None
    assert [v.github for v in pool.verifications("dead_end-20270101-abc123")] == ["bob"]
    assert pool.verifications("../cards/demo-comp") == []


def test_broken_file_is_skipped_with_warning(pool_dir):
    add_card(pool_dir, card_data())
    (pool_dir / "cards/demo-comp/broken.json").write_text("{", encoding="utf-8")
    add_card(pool_dir, card_data(id="dead_end-20270102-aaaaaa", competition="unknown-comp"))
    cards, warnings = Pool(pool_dir).cards()
    assert len(cards) == 1 and len(warnings) == 2


def test_sync_offline_uses_old_copy(pool_dir, tmp_path):
    add_card(pool_dir, card_data())
    commit_all(pool_dir)
    copy = tmp_path / "copy"
    assert sync(copy, str(pool_dir))["offline"] is False
    pool_dir.rename(tmp_path / "gone")
    status = sync(copy, str(pool_dir), max_age=0)
    assert status["offline"] is True and status["updated_at"]
    assert len(Pool(copy).cards()[0]) == 1
    with pytest.raises(PoolError):
        sync(tmp_path / "never", str(pool_dir))
