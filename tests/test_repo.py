from pathlib import Path

from agent_discuss.pool import Pool

REPO = Path(__file__).parent.parent


def test_every_file_in_this_pool_is_valid():
    pool = Pool(REPO)
    names = {file.stem for file in REPO.glob("competitions/*.json")}
    assert names and set(pool.competitions()) == names
    assert pool.cards()[1] == []
