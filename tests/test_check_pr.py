from datetime import datetime, timezone

import pytest
from conftest import NOW, add_card, card_data, commit_all, git, source_data, verification_data, write_json

from agent_discuss.check_pr import Change, check_changes, main
from agent_discuss.models import render
from agent_discuss.pool import Pool

CARD = "dead_end-20270101-abc123"
PATH = f"cards/demo-comp/{CARD}.json"
CHECK_PATH = f"verifications/{CARD}/bob.json"


def added(path, data):
    return Change("A", path, None, render(data).encode())


def edited(path, old, new):
    return Change("M", path, render(old).encode(), render(new).encode())


def problems(pool_dir, *changes, author="alice", now=NOW):
    return check_changes(list(changes), author, Pool(pool_dir), now)


def test_good_changes_pass(pool_dir):
    assert problems(pool_dir, added(PATH, card_data())) == []
    assert problems(pool_dir, added("cards/demo-comp/source-20270101-abc123.json", source_data())) == []
    add_card(pool_dir, card_data())
    assert problems(pool_dir, added(CHECK_PATH, verification_data()), author="bob") == []
    redone = verification_data(result_score=19.0, outcome="improved")
    assert problems(pool_dir, edited(CHECK_PATH, verification_data(), redone), author="bob") == []


def test_code_only_pr_is_left_to_humans(pool_dir):
    assert problems(pool_dir, Change("M", "agent_discuss/pool.py", b"a", b"b")) == []


def test_owner_can_withdraw_even_after_the_deadline(pool_dir):
    change = edited(PATH, card_data(), card_data(withdrawn="Wrong scope"))
    assert problems(pool_dir, change, now=datetime(2031, 1, 1, tzinfo=timezone.utc)) == []


BAD_NEW_CARDS = {
    "author differs": ("mallory", PATH, card_data()),
    "path does not match id": ("alice", "cards/demo-comp/dead_end-20270101-ffffff.json", card_data()),
    "path does not match competition": ("alice", f"cards/other-comp/{CARD}.json", card_data()),
    "unknown competition": ("alice", f"cards/other-comp/{CARD}.json", card_data(competition="other-comp")),
    "path outside the pool": ("alice", f"cards/../cards/demo-comp/{CARD}.json", card_data()),
    "wrong outcome": ("alice", PATH, card_data(outcome="worse")),
    "email in text": ("alice", PATH, card_data(tried="ask me@example.com")),
    "extra field": ("alice", PATH, card_data(surprise=1)),
    "born withdrawn": ("alice", PATH, card_data(withdrawn="x")),
}


@pytest.mark.parametrize("name", BAD_NEW_CARDS)
def test_bad_new_card_is_rejected(pool_dir, name):
    author, path, data = BAD_NEW_CARDS[name]
    assert problems(pool_dir, added(path, data), author=author)


def test_other_bad_changes_are_rejected(pool_dir):
    good = added(PATH, card_data())
    code = Change("M", "agent_discuss/guard.py", b"a", b"b")
    late = datetime(2031, 1, 1, tzinfo=timezone.utc)
    hidden = Change("A", PATH, None, render(card_data()).replace("{", '{\n  "tried": "secret plan",', 1).encode())
    assert problems(pool_dir, good, code) == ["send one card or verification per pull request, and nothing else"]
    assert problems(pool_dir, Change("D", PATH, b"{}", None)) == ["cards and verifications cannot be deleted or renamed"]
    assert problems(pool_dir, good, now=late) == ["competition: has ended, new cards are closed"]
    assert problems(pool_dir, Change("A", PATH, None, b" " * 10_001)) == ["the file is larger than 10 KB"]
    assert problems(pool_dir, Change("A", PATH, None, b"\xff")) == ["the file is not valid JSON"]
    assert problems(pool_dir, hidden) == ["the file is not in the standard format"]  # duplicate key
    assert problems(pool_dir, edited(PATH, card_data(), card_data(title="New title")))
    assert problems(pool_dir, edited(PATH, card_data(), card_data(withdrawn="x")), author="mallory")


def test_bad_verifications_are_rejected(pool_dir):
    assert problems(pool_dir, added(CHECK_PATH, verification_data()), author="bob")  # no such card
    add_card(pool_dir, card_data())
    assert problems(pool_dir, added(CHECK_PATH, verification_data(measured_on="one fold")), author="bob")
    assert problems(pool_dir, added(CHECK_PATH, verification_data()), author="alice")
    other = f"verifications/{CARD}/carol.json"
    assert problems(pool_dir, added(other, verification_data()), author="bob")


def test_main_reads_the_pull_request_from_git(pool_dir, monkeypatch, capsys):
    commit_all(pool_dir)
    base = git("rev-parse", "HEAD", cwd=pool_dir)
    for branch, data, code in [("good", card_data(), 0), ("bad", card_data(tried="ask me@example.com"), 1)]:
        git("checkout", "-q", "-b", branch, base, cwd=pool_dir)
        write_json(pool_dir / PATH, data)
        commit_all(pool_dir)
        git("checkout", "-q", "main", cwd=pool_dir)
        monkeypatch.chdir(pool_dir)
        assert main(["--base", base, "--head", branch, "--author", "alice"]) == code
    out = capsys.readouterr().out
    assert "tried: email" in out and "me@example.com" not in out
