import pytest

from agent_discuss.guard import check_fields


@pytest.mark.parametrize("text,code", [
    ("line one\nline two", "control_char"),
    ("zero\u200bwidth", "control_char"),
    ("right\u202eleft", "control_char"),
    ("use `fit` here", "code"),
    ("call fit(depth=6) first", "code"),
    ("import numpy as np", "code"),
    ("then from sklearn.model_selection import KFold", "code"),
    (r"saved in C:\Users\me\run", "path"),
    ("read /kaggle/input/data/train.csv", "path"),
    ("ask me@example.com", "email"),
    ("key 0123456789abcdef0123456789abcdef", "secret"),
    ("token ghp_abcdEFGH1234", "secret"),
    (" ".join(str(n) for n in range(16)), "numbers"),
    ("see https://example.com", "link"),
    ("see example.com for more", "link"),
    ("the Customer_Age column helps", "banned_word"),
])
def test_rejected(text, code):
    assert check_fields({"tried": text}, ["customer_age"]) == [f"tried: {code}"]


@pytest.mark.parametrize("text", [
    "Tried rates (f .10-.25) for 12 settings, 34 candidates kept",
    "train/test split by group; AUC went 0.81 -> 0.82",
    "Used scikit-learn and sk-learning style folds, 5 seeds (n=5)",
    "Yapıyı değiştirdik, sonuç aynı",
])
def test_normal_prose_passes(text):
    assert check_fields({"tried": text}) == []


def test_secret_in_url_is_caught_but_commit_hash_is_not():
    assert check_fields({"url": "https://x.org/?k=0123456789abcdef0123456789abcdef"}) == ["url: secret"]
    assert check_fields({"url": "https://github.com/a/b/tree/" + "a1" * 20}) == []


def test_tags_and_team_are_checked_and_value_is_never_repeated():
    problems = check_fields({"tags": ["ok", "me@example.com"], "kaggle_team": "x\u200by"})
    assert problems == ["tags: email", "kaggle_team: control_char"]
