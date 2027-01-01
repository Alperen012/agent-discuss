"""Publishing a draft: show it, ask the person, then commit, push and open a pull request."""

import json
import re
import subprocess
import tempfile
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from .drafts import load_config, load_draft, mark_published, open_pool, validate_draft
from .models import render
from .pool import GH_LOGIN, run_git

WARNING = {
    "public": "This will be public under your GitHub account and linked to your Kaggle team.",
    "team": "Everyone with access to your team pool will see this. Only your registered Kaggle team may have access.",
}
QUESTION = """Cards are shared under the CC BY 4.0 license.
It cannot be fully undone: old versions stay visible in git history.
Check that it does not reveal a strategy you want to keep."""
PROMPT = "Type the last 6 characters of the draft id to publish: "


class PublishError(Exception):
    pass


class Gh:
    """The few GitHub calls we need, through the gh command line tool."""

    def _run(self, *args: str) -> str:
        try:
            done = subprocess.run(["gh", *args], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=120)
        except FileNotFoundError:
            raise PublishError("The GitHub CLI is missing. Install it from https://cli.github.com") from None
        except subprocess.TimeoutExpired:
            raise PublishError("GitHub did not answer in time. Your draft is safe, try again.") from None
        if done.returncode == 4 or "gh auth login" in done.stderr:
            raise PublishError("You are not signed in to GitHub. Run: gh auth login")
        if done.returncode:
            raise PublishError(f"GitHub refused: {done.stderr.strip()[-300:]}. Your draft is safe, try again.")
        return done.stdout.strip()

    def user(self) -> tuple[str, int]:
        data = json.loads(self._run("api", "user"))
        return data["login"], data["id"]

    def repo_name(self, url: str) -> str:
        match = re.fullmatch(r"https://github\.com/([\w.-]+/[\w.-]+?)(?:\.git)?/?", url)
        if not match:
            raise PublishError("The pool address must look like https://github.com/owner/name")
        return match[1]

    def can_push(self, repo: str) -> bool:
        return self._run("api", f"repos/{repo}", "--jq", ".permissions.push") == "true"

    def ensure_fork(self, repo: str) -> str:
        self._run("repo", "fork", repo, "--clone=false")
        fork = f"{self.user()[0]}/{repo.split('/')[1]}"
        if self._run("api", f"repos/{fork}", "--jq", ".parent.full_name") != repo:
            raise PublishError(f"{fork} exists but is not a fork of {repo}. Rename it and try again.")
        return f"https://github.com/{fork}"

    def find_pr(self, repo: str, head: str) -> str | None:
        owner, _, branch = head.rpartition(":")
        found = json.loads(self._run("pr", "list", "--repo", repo, "--head", branch, "--state", "open",
                                     "--json", "url,headRepositoryOwner"))
        owner = owner or repo.split("/")[0]
        return next((pr["url"] for pr in found if pr["headRepositoryOwner"]["login"] == owner), None)

    def open_pr(self, repo: str, head: str, title: str, body: str) -> str:
        return self._run("pr", "create", "--repo", repo, "--base", "main", "--head", head,
                         "--title", title, "--body", body).splitlines()[-1]


def publish(home: Path, draft_id: str, gh: Gh, *, ask: Callable[[str], str] = input,
            say: Callable[[str], None] = print, now: datetime | None = None) -> str:
    """Returns the pull request address. On any error the draft stays where it is."""
    now = now or datetime.now(timezone.utc)
    config, draft = load_config(home), load_draft(home, draft_id)
    if draft.hold_until and now.date() < draft.hold_until:
        raise PublishError(f"This draft is on hold until {draft.hold_until} (UTC).")
    pool, status = open_pool(home, config, draft.pool, max_age=0)
    if status["offline"]:
        raise PublishError("The pool could not be updated. Check your connection and try again.")
    problems = validate_draft(draft, config, pool, now)
    if problems:
        raise PublishError("The draft does not pass the checks:\n- " + "\n- ".join(problems))
    login, user_id = gh.user()
    if login != config.github:
        raise PublishError(f"gh is signed in as {login}, but your settings say {config.github}.")

    text = render(draft.body)
    say(f"File: {draft.path}\n\n{text}\n{WARNING[draft.pool]}\n{QUESTION}")
    if ask(PROMPT).strip() != draft.id[-6:]:
        raise PublishError("Nothing was published. Your draft is unchanged.")

    pool_url = config.public_pool if draft.pool == "public" else config.team_pool
    repo, branch = gh.repo_name(pool_url), f"card/{draft.id}"
    if gh.can_push(repo):
        push_url, head = pool_url, branch
    else:
        push_url, head = gh.ensure_fork(repo), f"{login}:{branch}"
    title = f"{draft.id}: {draft.body['title']}" if "title" in draft.body else draft.id
    _push(pool.path, draft.path, text, title, login, user_id, push_url, branch)
    url = gh.find_pr(repo, head) or gh.open_pr(repo, head, title, "Sent with agent-discuss.")
    mark_published(home, draft.id, url)
    return url


def _push(pool: Path, path: str, text: str, message: str, login: str, user_id: int, url: str, branch: str) -> None:
    email = f"{user_id}+{login}@users.noreply.github.com"
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        tree = Path(folder) / "tree"
        run_git("worktree", "add", "-q", "--detach", str(tree), "HEAD", cwd=pool)
        try:
            file = tree / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(text, encoding="utf-8", newline="\n")
            run_git("add", "--", path, cwd=tree)
            # Unsigned on purpose: a signature can carry the real name and address.
            run_git("-c", f"user.name={login}", "-c", f"user.email={email}", "-c", "commit.gpgsign=false",
                    "commit", "-q", "-m", message, cwd=tree)
            # --force only ever touches this draft's own branch, left over from a failed attempt.
            run_git(*GH_LOGIN, "push", "-q", "--force", url, f"HEAD:refs/heads/{branch}", cwd=tree)
        finally:
            run_git("worktree", "remove", "--force", str(tree), cwd=pool)
