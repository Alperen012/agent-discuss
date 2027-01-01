import io
import json
import sys
from datetime import date

import pytest
from conftest import FIELDS, NOW, commit_all, git, make_config

from agent_discuss import cli
from agent_discuss.drafts import draft_card, list_drafts, save_draft, write_config
from agent_discuss.models import render
from agent_discuss.pool import Pool
from agent_discuss.publish import PublishError, publish


class FakeGh:
    def __init__(self, fork, login="alice", can_push=False, failures=0):
        self.fork, self.login, self.push_allowed, self.failures = fork, login, can_push, failures
        self.prs, self.forked = {}, False

    def user(self):
        return self.login, 7

    def repo_name(self, url):
        return "owner/pool"

    def can_push(self, repo):
        return self.push_allowed

    def ensure_fork(self, repo):
        self.forked = True
        return str(self.fork)

    def find_pr(self, repo, head):
        return self.prs.get(head)

    def open_pr(self, repo, head, title, body):
        if self.failures:
            self.failures -= 1
            raise PublishError("network down")
        self.prs[head] = f"https://github.com/owner/pool/pull/{len(self.prs) + 1}"
        return self.prs[head]


@pytest.fixture
def setup(tmp_path, pool_dir):
    commit_all(pool_dir)
    upstream, fork = tmp_path / "upstream.git", tmp_path / "fork.git"
    git("clone", "-q", "--bare", str(pool_dir), str(upstream), cwd=tmp_path)
    git("clone", "-q", "--bare", str(upstream), str(fork), cwd=tmp_path)
    home = tmp_path / "home"
    config = make_config(public_pool=str(upstream), kaggle_team="Kağıt Kareler 🟦")
    write_config(home, config)
    draft = draft_card(FIELDS, config, Pool(pool_dir), NOW)
    save_draft(home, draft)
    return home, draft, upstream, fork


def run(setup, gh=None, answer=None, now=NOW):
    home, draft, _, fork = setup
    shown = []
    url = publish(home, draft.id, gh or FakeGh(fork), ask=lambda _: answer or draft.id[-6:], say=shown.append, now=now)
    return url, "\n".join(shown)


def branches(repo):
    return git("branch", "--format=%(refname:short)", cwd=repo).split()


def test_publishes_exactly_what_was_shown(setup):
    home, draft, _, fork = setup
    url, shown = run(setup)
    branch = f"card/{draft.id}"
    assert url.endswith("/pull/1") and render(draft.body) in shown and "cannot be fully undone" in shown
    assert "CC BY 4.0" in shown
    assert git("diff", "--name-only", "main", branch, cwd=fork) == draft.path
    assert git("show", f"{branch}:{draft.path}", cwd=fork) + "\n" == render(draft.body)
    assert list_drafts(home) == [] and (home / "published" / f"{draft.id}.json").exists()


def test_commit_uses_noreply_address(setup, tmp_path, monkeypatch):
    (tmp_path / "gitconfig").write_text("[user]\nname = Real Name\nemail = real@example.com\n", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "real@example.com")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "real@example.com")
    run(setup)
    who = git("log", "-1", "--format=%an %ae %cn %ce", f"card/{setup[1].id}", cwd=setup[3])
    assert who == "alice 7+alice@users.noreply.github.com alice 7+alice@users.noreply.github.com"


def test_wrong_confirmation_pushes_nothing(setup):
    with pytest.raises(PublishError, match="Nothing was published"):
        run(setup, answer="yes")
    assert branches(setup[3]) == ["main"] and len(list_drafts(setup[0])) == 1


def test_hold_until_blocks_before_asking(setup):
    home, draft, _, fork = setup
    draft.hold_until = date(2027, 1, 19)
    save_draft(home, draft)
    with pytest.raises(PublishError, match="2027-01-19"):
        publish(home, draft.id, FakeGh(fork), ask=lambda _: pytest.fail("asked"), say=lambda _: None, now=NOW)
    run(setup, now=NOW.replace(day=19))


def test_draft_is_checked_again(setup):
    home, draft, _, fork = setup
    draft.body["tried"] = "key 0123456789abcdef0123456789abcdef"
    save_draft(home, draft)
    with pytest.raises(PublishError, match="tried: secret"):
        run(setup)
    assert branches(fork) == ["main"]


def test_gh_account_must_match_config(setup):
    with pytest.raises(PublishError, match="signed in"):
        run(setup, FakeGh(setup[3], login="mallory"))


def test_retry_after_failed_pr_creates_one_pr(setup):
    home, draft, _, fork = setup
    gh = FakeGh(fork, failures=1)
    with pytest.raises(PublishError, match="network down"):
        run(setup, gh)
    assert len(list_drafts(home)) == 1
    run(setup, gh)
    assert branches(fork) == [f"card/{draft.id}", "main"] and len(gh.prs) == 1 and list_drafts(home) == []


def test_owner_pushes_to_pool_without_fork(setup):
    gh = FakeGh(setup[3], can_push=True)
    run(setup, gh)
    assert not gh.forked and f"card/{setup[1].id}" in branches(setup[2])


class Terminal(io.StringIO):
    def isatty(self):
        return True


def test_cli_refuses_without_terminal(setup, monkeypatch, capsys):
    monkeypatch.setenv("AGENT_DISCUSS_HOME", str(setup[0]))
    monkeypatch.setattr(sys, "stdin", io.StringIO(setup[1].id[-6:] + "\n"))
    monkeypatch.setattr(cli, "Gh", lambda: FakeGh(setup[3]))
    assert cli.main(["publish", setup[1].id]) == 2
    assert branches(setup[3]) == ["main"] and "terminal" in capsys.readouterr().err


def test_screen_survives_cp1254_console(setup, monkeypatch):
    out = io.TextIOWrapper(io.BytesIO(), encoding="cp1254")
    monkeypatch.setenv("AGENT_DISCUSS_HOME", str(setup[0]))
    monkeypatch.setattr(sys, "stdin", Terminal("no\n"))
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(cli, "Gh", lambda: FakeGh(setup[3]))
    assert cli.main(["publish", setup[1].id]) == 1
    out.flush()
    assert "Kağıt Kareler \\U0001f7e6" in out.buffer.getvalue().decode("cp1254")


def test_cli_init_keeps_existing_settings(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("AGENT_DISCUSS_HOME", str(tmp_path / "h"))
    monkeypatch.setattr(cli, "Gh", lambda: FakeGh(None))
    args = ["init", "--kaggle-team", "Team A", "--competition", "demo-comp"]
    assert cli.main(args) == 0
    assert 'github = "alice"' in (tmp_path / "h" / "config.toml").read_text(encoding="utf-8")
    assert cli.main(args) == 1 and "already" in capsys.readouterr().err
